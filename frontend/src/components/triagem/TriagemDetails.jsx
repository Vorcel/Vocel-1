import { useState } from "react";
import { Link } from "react-router-dom";
import { ExternalLink, Pencil } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { CATEGORIES, LINKS, PHASES, disputeDate, errorMessage, opportunityPath, summaryText, valueText } from "@/lib/triagem";
import { ClassificationBadge } from "./TriagemCard";
import { Field } from "./TriagemFields";

const timestamp = new Intl.DateTimeFormat("pt-BR", {
  timeZone: "America/Sao_Paulo", dateStyle: "short", timeStyle: "short",
});
const phaseName = (id) => PHASES.find((phase) => phase.id === id)?.label;
const operations = {
  launched: "Lançada no Vorcel",
  created: "Oportunidade cadastrada", edited: "Dados ou links atualizados", moved: "Fase alterada",
  archived: "Oportunidade arquivada", restored: "Oportunidade restaurada",
  lot_selected: "Selecionado", lot_unselected: "Desmarcado", lot_added: "Adicionado",
  lot_edited: "Editado", lot_removed: "Removido",
  document_added: "Documento adicionado", document_removed: "Vínculo removido", document_replaced: "Documento substituído",
};

function eventText(event) {
  const label = operations[event.action] || event.action;
  if (event.action === "moved") return phaseName(event.previous_phase) + " → " + phaseName(event.phase);
  if (event.lot_id) return label + " · " + (event.tipo === "item" ? "Item " : "Lote ") + event.numero;
  if (event.category) return label + " · " + CATEGORIES[event.category];
  return label;
}

function History({ id }) {
  const [events, setEvents] = useState([]);
  const [total, setTotal] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  async function load() {
    setLoading(true);
    setError("");
    try {
      const { data } = await api.get(opportunityPath(id) + "/historico", { params: { offset: events.length } });
      setEvents((prev) => [...prev, ...data.events]);
      setTotal(data.total);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }
  return (
    <details className="rounded border border-border p-3" onToggle={(e) => {
      if (e.currentTarget.open && total == null && !loading) load();
    }}>
      <summary data-testid="triagem-historico" className="cursor-pointer text-sm font-semibold">Histórico</summary>
      {events.length > 0 && <ul className="mt-2 divide-y divide-border">
        {events.map((event) => <li key={event.id} className="grid gap-0.5 py-1.5 text-sm">
          <span>{eventText(event)}</span>
          <span className="text-xs text-muted-foreground">{timestamp.format(new Date(event.at))} · {event.actor_name || "Usuário da conta"}</span>
        </li>)}
      </ul>}
      {error && <p role="alert" className="mt-2 text-sm text-destructive">{error}</p>}
      {(loading || error || (total != null && events.length < total)) &&
        <Button type="button" variant="ghost" size="sm" disabled={loading} data-testid="triagem-historico-carregar" onClick={load}>
          {loading ? "Carregando…" : error ? "Tentar novamente" : "Carregar mais"}
        </Button>}
    </details>
  );
}

function Datum({ label, children }) {
  if (!children) return null;
  return <div className="min-w-0">
    <dt className="text-xs text-muted-foreground">{label}</dt>
    <dd className="whitespace-pre-wrap break-words text-sm">{children}</dd>
  </div>;
}

export function DetailsDialog({ opportunity: o, portal, modality, classification, canEdit, canReadBid, open, close }) {
  const selectedLots = o.lots.filter((lot) => lot.selected);
  return (
    <Dialog open onOpenChange={(value) => { if (!value) close(); }}>
      <DialogContent className="max-h-[92dvh] w-[calc(100%-1.5rem)] max-w-2xl overflow-y-auto">
        <DialogTitle className="break-words pr-5">{o.objeto}</DialogTitle>
        <DialogDescription>{phaseName(o.phase)}{o.archived_at && " · Arquivada em " + timestamp.format(new Date(o.archived_at))}</DialogDescription>
        {o.launch && (
          <p className="text-sm font-medium text-green-700 dark:text-emerald-400">
            Lançada no Vorcel
            {canReadBid && <Link className="ml-2 underline" data-testid="triagem-abrir-licitacao"
              to={`/licitacoes?licitacao=${o.launch.bid_id}`}>Consultar licitação</Link>}
          </p>
        )}
        <ClassificationBadge classification={classification} />
        <dl className="grid gap-3 sm:grid-cols-2">
          <Datum label="Órgão">{o.orgao}</Datum>
          <Datum label="Portal">{portal?.nome || o.portal_nome}</Datum>
          <Datum label="Modalidade">{modality?.nome || o.modalidade_nome}</Datum>
          <Datum label="Pregão ou processo">{o.pregao}</Datum>
          <Datum label="Identificador no portal">{o.external_id}</Datum>
          <Datum label="Disputa (horário de Brasília)">{[disputeDate(o.data_disputa), o.hora].filter(Boolean).join(" · ")}</Datum>
          <Datum label="Valor global">{valueText(o)}</Datum>
          <Datum label="Data de cadastro">{timestamp.format(new Date(o.created_at))}</Datum>
          <div className="sm:col-span-2"><Datum label="Descrição complementar dos itens">{o.itens}</Datum></div>
          <div className="sm:col-span-2"><Datum label="Observações">{o.observacao}</Datum></div>
        </dl>
        {o.lots.length > 0 && <section className="grid min-w-0 gap-1 rounded border border-border p-3">
          <h3 className="text-sm font-semibold">Lotes e itens</h3>
          <p className="text-sm">Cadastrados · {summaryText(o.lot_values, o.lots)}</p>
          <p className="text-sm">Selecionados · {summaryText(o.selected_values, selectedLots.length ? selectedLots : o.lots)}</p>
          <ul className="mt-1 divide-y divide-border">
            {o.lots.map((lot) => <li key={lot.id} className="break-words py-2 text-sm">
              <div className="font-medium">{lot.tipo === "lote" ? "Lote " : "Item "}{lot.numero} · {lot.descricao}</div>
              <div className="text-xs text-muted-foreground">{valueText(lot)} · {lot.selected ? "Selecionado" : "Desmarcado"}</div>
              {lot.observacao && <p className="whitespace-pre-wrap text-xs text-muted-foreground">{lot.observacao}</p>}
            </li>)}
          </ul>
        </section>}
        {Object.keys(LINKS).some((key) => o[key]) && (
          <div className="flex flex-wrap gap-1">
            {Object.entries(LINKS).map(([key, name]) => o[key] && <Button key={key} asChild variant="outline" size="sm">
              <a href={o[key]} target="_blank" rel="noopener noreferrer" data-testid={"triagem-detalhe-" + key.replace("_url", "")}><ExternalLink size={14} /> {name}</a>
            </Button>)}
          </div>
        )}
        <div className="flex flex-wrap gap-1">
          {Object.entries(CATEGORIES).map(([key, label]) => {
            const count = o.documents.filter((doc) => doc.categoria === key).length;
            return <Button key={key} type="button" variant="outline" size="sm" data-testid={"triagem-detalhe-doc-" + key}
              onClick={() => open("documents", o.id, key)}>{label}{count ? " (" + count + ")" : ""}</Button>;
          })}
        </div>
        <History id={o.id} />
        {canEdit && <Button type="button" className="justify-self-end" data-testid="triagem-detalhe-editar" onClick={() => open("edit", o.id)}>
          <Pencil size={15} /> Editar
        </Button>}
      </DialogContent>
    </Dialog>
  );
}

export function LinkDialog({ field, opportunity, close, save }) {
  const [links, setLinks] = useState(() => Object.fromEntries(
    Object.keys(LINKS).filter((key) => !field || field === key).map((key) => [key, opportunity[key] || ""])
  ));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const changed = Object.fromEntries(Object.entries(links)
        .map(([key, value]) => [key, value.trim() || null])
        .filter(([key, value]) => value !== opportunity[key]));
      await save({ links: changed });
      toast.success("Link atualizado.");
      close();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog open onOpenChange={(value) => { if (!value && !busy) close(); }}>
      <DialogContent className="w-[calc(100%-1.5rem)]">
        <DialogTitle>{field ? LINKS[field] : "Links externos"}</DialogTitle>
        <DialogDescription className="break-words">{opportunity.objeto}</DialogDescription>
        <form className="grid gap-3" onSubmit={submit}>
          {Object.entries(links).map(([key, value]) => (
            <Field key={key} label={field ? "Endereço" : LINKS[key]}
              testid={field ? "triagem-link-endereco" : "triagem-link-endereco-" + key.replace("_url", "")}
              type="url" placeholder="https://" value={value}
              onChange={(e) => setLinks((prev) => ({ ...prev, [key]: e.target.value }))} />
          ))}
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <Button disabled={busy} className="justify-self-end" data-testid="triagem-salvar-link">{busy ? "Salvando…" : "Salvar link"}</Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
