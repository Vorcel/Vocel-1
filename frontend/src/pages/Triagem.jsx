import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { DndContext, DragOverlay, PointerSensor, pointerWithin, useDroppable, useSensor, useSensors } from "@dnd-kit/core";
import { Archive, ArrowLeft, ClipboardCheck, FileSearch, Layers, Plus, Scale, Send } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { Header } from "@/components/layout/Header";
import { Button } from "@/components/ui/button";
import { CardOverlay, TriagemCard } from "@/components/triagem/TriagemCard";
import { OpportunityForm } from "@/components/triagem/TriagemForm";
import { TriagemFilters } from "@/components/triagem/TriagemFilters";
import { DetailsDialog, LinkDialog } from "@/components/triagem/TriagemDetails";
import { DocumentsDialog } from "@/components/triagem/TriagemDocuments";
import { BidFormModal } from "@/components/bids/BidFormModal";
import { selectClass } from "@/components/triagem/TriagemFields";
import { useAuth } from "@/context/AuthContext";
import { useData } from "@/context/DataContext";
import api from "@/lib/api";
import { applySelection, EMPTY_FILTERS, errorMessage, filterOpportunities, opportunityPath, PHASES } from "@/lib/triagem";
import { cn } from "@/lib/utils";
import "./Triagem.css";

const PHASE_ICONS = { selecao: Layers, checklist: ClipboardCheck, analise: FileSearch, comparativo: Scale, lancamento: Send };

function Column({ phase, index, count, visibleOnMobile, archived, children }) {
  const { isOver, setNodeRef } = useDroppable({ id: phase.id, disabled: archived });
  const PhaseIcon = PHASE_ICONS[phase.id];
  return (
    <section ref={setNodeRef} data-testid={"triagem-fase-" + phase.id} data-phase={phase.id} aria-labelledby={"triagem-fase-titulo-" + phase.id}
      className={cn("triagem-column min-w-0 flex-col rounded-[10px]", isOver && "ring-2 ring-inset ring-brand/60",
        visibleOnMobile ? "flex" : "hidden sm:flex")}>
      <div className="triagem-phase-header flex min-w-0 items-center gap-2.5 rounded-[10px] px-2.5 py-2.5">
        <span className="triagem-phase-icon" aria-hidden="true"><PhaseIcon size={23} /></span>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-semibold leading-tight">Fase {index + 1}</div>
          <h2 id={"triagem-fase-titulo-" + phase.id} className="triagem-phase-title break-words font-bold leading-tight">{phase.label}</h2>
        </div>
        <span data-testid={"triagem-contagem-" + phase.id} aria-label={count + " oportunidades"}
          className="triagem-phase-count rounded-full px-2 py-0.5 text-sm font-semibold tabular-nums">{count}</span>
      </div>
      <div className="triagem-column-list min-w-0 space-y-2 p-2">
        {count ? children : <p className="px-2 py-3 text-center text-xs text-muted-foreground">Nenhuma oportunidade</p>}
      </div>
    </section>
  );
}

function merge(records, record) {
  if (!records[record.id] || records[record.id].revision <= record.revision) {
    return { ...records, [record.id]: record };
  }
  return records;
}

export default function Triagem() {
  const { can } = useAuth();
  const { refreshBids, refreshExecutions } = useData();
  const navigate = useNavigate();
  const access = useMemo(() => ({
    create: can("triagem.create"), edit: can("triagem.edit"), move: can("triagem.move"),
    docs: can("triagem.docs"), archive: can("triagem.archive"),
    launch: can("triagem.launch") && can("licitacoes.create"),
  }), [can]);
  const [meta, setMeta] = useState(null);
  const [records, setRecords] = useState({});
  const [pending, setPending] = useState([]);
  const operations = useRef(new Map());
  const [archived, setArchived] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [retry, setRetry] = useState(0);
  const [dialog, setDialog] = useState(null);
  const launchRequest = useRef(false);
  const [dragId, setDragId] = useState(null);
  const [expanded, setExpanded] = useState({});
  const [mobilePhase, setMobilePhase] = useState(PHASES[0].id);
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }));

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setLoadError("");
    Promise.all([
      api.get("/triagem/meta", { signal }),
      api.get(opportunityPath(), { signal, params: { archived } }),
    ]).then(([config, list]) => {
      if (signal.aborted) return;
      setMeta(config.data);
      setRecords((prev) => {
        const found = new Set(list.data.map((row) => row.id));
        // Mantém a outra visualização em cache. A revisão evita aplicar respostas antigas sobre edições recentes.
        const retained = Object.fromEntries(Object.entries(prev).filter(([id, row]) =>
          Boolean(row.archived_at) !== archived || found.has(id) || operations.current.has("phase:" + id)
        ));
        for (const record of list.data) {
          if ((retained[record.id]?.revision ?? 0) <= record.revision) retained[record.id] = record;
        }
        return retained;
      });
    }).catch((err) => {
      if (!signal.aborted) setLoadError(errorMessage(err));
    }).finally(() => {
      if (!signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [archived, retry]);

  const commit = useCallback((record) => setRecords((prev) => merge(prev, record)), []);
  const open = useCallback((kind, id, extra) => setDialog({ kind, id, extra }), []);
  const close = useCallback(() => setDialog(null), []);
  const openLaunch = useCallback(async (id) => {
    if (launchRequest.current) return;
    launchRequest.current = true;
    try {
      const { data } = await api.get(opportunityPath(id) + "/lancamento");
      open("launch", id, data);
    } catch (err) {
      const bidId = err.response?.data?.detail?.bid_id;
      toast.error(errorMessage(err), bidId ? {
        action: { label: "Consultar licitação", onClick: () => navigate("/licitacoes?licitacao=" + bidId) },
      } : undefined);
    } finally {
      launchRequest.current = false;
    }
  }, [navigate, open]);
  const toggleLots = useCallback((id) => setExpanded((state) => ({ ...state, [id]: !state[id] })), []);

  const refetch = useCallback(async (id) => {
    const { data } = await api.get(opportunityPath(id));
    commit(data);
    return data;
  }, [commit]);

  const run = useCallback(async (group, id, patch, path, body, labels) => {
    const key = group + ":" + id;
    if (operations.current.has(key)) return;
    operations.current.set(key, { key, id, patch });
    setPending([...operations.current.values()]);
    try {
      const { data } = await api.patch(opportunityPath(id) + path, body);
      commit(data);
      if (labels.success) toast.success(labels.success);
    } catch (err) {
      toast.error(labels.error, { description: errorMessage(err) });
      // A resposta pode ter se perdido depois de o servidor confirmar a gravação.
      if (!err.response) void refetch(id).catch(() => {});
    } finally {
      operations.current.delete(key);
      setPending([...operations.current.values()]);
    }
  }, [commit, refetch]);

  const handlers = useMemo(() => ({
    open, openLaunch, toggleLots,
    move: (row, phase) => {
      if (row.phase === phase || row.archived_at) return;
      run("phase", row.id, (current) => ({ ...current, phase }), "/fase", { phase },
        { success: "Oportunidade movida.", error: "Não foi possível mover a oportunidade." });
    },
    archive: (row) => {
      const archived = !row.archived_at;
      run("phase", row.id, (current) => ({ ...current, archived_at: archived ? new Date().toISOString() : null }),
        "/arquivo", { archived }, {
          success: archived ? "Oportunidade arquivada." : "Oportunidade restaurada.",
          error: archived ? "Não foi possível arquivar." : "Não foi possível restaurar.",
        });
    },
    select: (row, lotIds, selected) => run("selection", row.id, (current) => applySelection(current, lotIds, selected),
      "/selecao", { lot_ids: lotIds, selected }, { error: "Não foi possível salvar a seleção." }),
  }), [open, openLaunch, toggleLots, run]);

  const displayed = useMemo(() => {
    const result = { ...records };
    for (const { id, patch } of pending) if (result[id]) result[id] = patch(result[id]);
    return result;
  }, [records, pending]);
  const sortedClassifications = useMemo(() => new Map((meta?.classificacoes || []).map((item) => [item.id, item])), [meta]);
  const portals = useMemo(() => {
    const available = new Map((meta?.portais || []).map((item) => [item.id, item]));
    for (const row of Object.values(records)) {
      if (!available.has(row.portal_id)) available.set(row.portal_id, { id: row.portal_id, nome: row.portal_nome, ativo: false });
    }
    return available;
  }, [meta, records]);
  const base = useMemo(() => Object.values(displayed).filter((row) => Boolean(row.archived_at) === archived), [displayed, archived]);
  const filtered = useMemo(() => filterOpportunities(base, filters, sortedClassifications), [base, filters, sortedClassifications]);
  const groups = useMemo(() => {
    const byPhase = Object.fromEntries(PHASES.map((phase) => [phase.id, []]));
    for (const row of filtered) byPhase[row.phase].push(row);
    return byPhase;
  }, [filtered]);
  const busyKeys = new Set(pending.map((item) => item.key));
  const drag = displayed[dragId];
  const row = records[dialog?.id];
  const portal = (item) => portals.get(item.portal_id);
  const classification = (item) => sortedClassifications.get(item.classificacao_id);
  const saveDetails = async (changes) => {
    const { data } = await api.patch(opportunityPath(row.id), changes);
    commit(data);
  };
  const submitLaunch = async (bid, confirmEmpty) => {
    const { data } = await api.post(opportunityPath(dialog.id) + "/lancamento", {
      bid, revision: dialog.extra.revision, confirm_empty_selection: confirmEmpty,
    });
    commit(data.opportunity);
    await Promise.allSettled([refreshBids(), refreshExecutions()]);
    return data.bid;
  };

  function toggleArchive() {
    setArchived((prev) => !prev);
    setFilters(EMPTY_FILTERS);
    setMobilePhase(PHASES[0].id);
  }

  async function showDuplicate(id) {
    try {
      await refetch(id);
      open("details", id);
    } catch (err) {
      toast.error(errorMessage(err));
    }
  }

  return (
    <div className="triagem-page" data-archived={archived}>
      <Header title="Triagem" rightContent={
        <>
          <Button type="button" size="sm" variant="ghost" onClick={toggleArchive}
            title={archived ? "Voltar ao quadro" : "Oportunidades arquivadas"}
            aria-label={archived ? "Voltar ao quadro" : "Oportunidades arquivadas"} data-testid="triagem-toggle-arquivadas">
            {archived ? <ArrowLeft size={16} /> : <Archive size={16} />} <span className="hidden sm:inline">{archived ? "Voltar ao quadro" : "Arquivadas"}</span>
          </Button>
          {!archived && access.create && <Button type="button" size="sm" className="bg-brand text-white hover:bg-brand-hover" onClick={() => open("create")} disabled={!meta}
            aria-label="Nova oportunidade" title="Nova oportunidade" data-testid="triagem-nova-oportunidade">
            <Plus size={16} /> <span className="hidden min-[850px]:inline">Nova oportunidade</span>
          </Button>}
        </>
      } />
      <main className="triagem-main mx-auto flex min-w-0 flex-col gap-2.5 p-2 sm:p-3">
        {archived && <h2 className="text-sm font-semibold">Oportunidades arquivadas</h2>}
        {meta && <TriagemFilters filters={filters} setFilters={setFilters} ports={[...portals.values()]} classifications={meta.classificacoes} />}
        {loading ? <p role="status" className="px-2 py-4 text-sm text-muted-foreground">Carregando oportunidades…</p>
          : loadError ? (
            <div role="alert" className="flex flex-wrap items-center gap-2 p-2 text-sm">
              Não foi possível carregar a Triagem. {loadError}
              <Button variant="outline" size="sm" onClick={() => setRetry((count) => count + 1)} data-testid="triagem-tentar-novamente">Tentar novamente</Button>
            </div>
          ) : (
            <>
              {base.length > 0 && filtered.length === 0 && <p role="status" className="px-1 text-sm text-muted-foreground">Nenhum resultado para os filtros atuais.</p>}
              <label className="flex items-center gap-2 text-xs text-muted-foreground sm:hidden">
                Fase
                <select value={filters.phase || mobilePhase} data-testid="triagem-fase-mobile" className={selectClass}
                  onChange={(e) => { setMobilePhase(e.target.value); setFilters((prev) => ({ ...prev, phase: "" })); }}>
                  {PHASES.map((phase, index) => <option key={phase.id} value={phase.id}>{index + 1}. {phase.label} ({groups[phase.id].length})</option>)}
                </select>
              </label>
              <DndContext sensors={sensors} collisionDetection={pointerWithin}
                onDragStart={({ active }) => setDragId(active.id)} onDragCancel={() => setDragId(null)}
                onDragEnd={({ active, over }) => {
                  setDragId(null);
                  if (over && displayed[active.id]) handlers.move(displayed[active.id], over.id);
                }}>
                <div className="triagem-board grid min-w-0 gap-2" data-testid="triagem-quadro">
                  {PHASES.map((phase, index) => (
                    <Column key={phase.id} phase={phase} index={index} count={groups[phase.id].length} archived={archived}
                      visibleOnMobile={(filters.phase || mobilePhase) === phase.id}>
                      {groups[phase.id].map((o) => <TriagemCard key={o.id} o={o} portal={portal(o)} classification={classification(o)}
                        access={access} handlers={handlers} expanded={!!expanded[o.id]}
                        phaseBusy={busyKeys.has("phase:" + o.id)} selectionBusy={busyKeys.has("selection:" + o.id)} />)}
                    </Column>
                  ))}
                </div>
                <DragOverlay dropAnimation={null}>
                  {drag ? <CardOverlay o={drag} portal={portal(drag)} classification={classification(drag)} /> : null}
                </DragOverlay>
              </DndContext>
            </>
          )}
      </main>
      {meta && (dialog?.kind === "create" || (dialog?.kind === "edit" && row)) &&
        <OpportunityForm key={dialog.kind + (row?.id || "")} opportunity={row} meta={meta} canManageDocs={access.docs}
          close={close} onSaved={(record) => { commit(record); if (!row) setMobilePhase(record.phase); }} showDuplicate={showDuplicate} />}
      {dialog?.kind === "details" && row &&
        <DetailsDialog opportunity={row} portal={portal(row)} modality={meta.modalidades.find((item) => item.id === row.modalidade_id)}
          classification={classification(row)} canEdit={access.edit} canReadBid={can("licitacoes.view")} open={open} close={close} />}
      {dialog?.kind === "documents" && row &&
        <DocumentsDialog key={row.id + dialog.extra} opportunity={row} category={dialog.extra} canManage={access.docs} close={close} save={saveDetails} />}
      {dialog?.kind === "link" && row &&
        <LinkDialog key={row.id + dialog.extra} opportunity={row} field={dialog.extra} close={close} save={saveDetails} />}
      {dialog?.kind === "launch" && (
        <BidFormModal open withOrgao onOpenChange={(value) => { if (!value) close(); }}
          launch={dialog.extra} onLaunch={submitLaunch} sourceOpportunityId={dialog.id} />
      )}
    </div>
  );
}
