import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { SelectWithAdd } from "@/components/bids/SelectWithAdd";
import { ObservacaoTags } from "@/components/bids/ObservacaoTags";
import { FileUpload } from "@/components/FileUpload";
import { useData } from "@/context/DataContext";
import { useAuth } from "@/context/AuthContext";
import { toast } from "sonner";
import api, { formatApiError, fileUrl } from "@/lib/api";
import { smartTitleCase } from "@/lib/textcase";
import { cn } from "@/lib/utils";
import { parseMoney } from "@/lib/financeiro";
import { X, FileText } from "lucide-react";

const ITENS_REGEX = /^\d+(,\s*\d+)*$/;
const todayStr = () => new Date().toISOString().slice(0, 10);

const Req = () => <span className="text-alert"> *</span>;

const empty = {
  objeto: "", modalidade: "", itens: "", portal: "",
  data_disputa: "", hora: "", pregao: "", uasg: "", orgao: "",
  observacao: "", observacoes: [], proposta_enviada: false,
  termo_referencia: null, anexos: [], status: "Disputar", favorito: false,
};

// `withOrgao`: exibe o campo opcional "Órgão" (usado pela Execução & Pós-Venda).
// O valor já salvo é preservado mesmo quando o campo não é exibido (vem em `editing`).
export const BidFormModal = ({ open, onOpenChange, editing, wonMode = false, onCreated, withOrgao = false, launch, onLaunch, sourceOpportunityId }) => {
  const { createBid, updateBid } = useData();
  // Edital/anexos exigem permissão própria (o backend recusa o PUT/POST com arquivo novo ou removido).
  const { can } = useAuth();
  const canAttach = can("licitacoes.docs.attach");
  const canRemoveDoc = can("licitacoes.docs.delete");
  const [form, setForm] = useState(empty);
  const [saving, setSaving] = useState(false);
  const [touched, setTouched] = useState({});
  const [submitAttempted, setSubmitAttempted] = useState(false);
  const [confirmEmpty, setConfirmEmpty] = useState(false);
  const [launchError, setLaunchError] = useState(null);
  const needsEmpenho = !editing && (wonMode || (launch && form.status === "Adjudicado"));

  useEffect(() => {
    if (open) {
      const base = { ...empty, ...(editing || launch?.initial) };
      // Migra observação antiga (string) para o novo formato de tags.
      if (editing && (!base.observacoes || base.observacoes.length === 0) && editing.observacao) {
        base.observacoes = [{ id: `obs_legacy_${editing.id}`, text: editing.observacao, color: "#64748B" }];
      }
      setForm(base);
      setTouched({});
      setSubmitAttempted(false);
      setConfirmEmpty(false);
      setLaunchError(null);
    }
  }, [open, editing, launch]);

  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));

  const errors = useMemo(() => {
    const e = {};
    if (!form.objeto.trim()) e.objeto = "Obrigatório";
    if (!form.modalidade) e.modalidade = "Obrigatório";
    if (!form.itens.trim()) e.itens = "Obrigatório";
    else if (!ITENS_REGEX.test(form.itens.trim())) e.itens = "Use números separados por vírgula. Ex: 1, 2, 3";
    if (!form.portal) e.portal = "Obrigatório";
    if (!form.data_disputa) e.data_disputa = "Obrigatório";
    // Em wonMode a licitação já foi ganha (pode ser passada), então não bloqueia data retroativa.
    else if (!editing && !wonMode && form.data_disputa < todayStr()) e.data_disputa = "Não é permitida data retroativa";
    if (!form.hora) e.hora = "Obrigatório";
    if (!form.pregao.trim()) e.pregao = "Obrigatório";
    if (!form.uasg.trim()) e.uasg = "Obrigatório";
    if (!form.termo_referencia && canAttach) e.termo = "Anexe o Termo de Referência (PDF)";
    // Licitação ganha já nasce Adjudicada: o valor do empenho é obrigatório (é o
    // valor fixo da execução; o orçamento ainda nem existe).
    if (needsEmpenho && !((parseMoney(form.empenho) || 0) > 0)) e.empenho = "Informe o valor do empenho";
    if (launch?.needs_selection_confirmation && !confirmEmpty) e.confirmEmpty = "Confirme o lançamento sem seleção";
    return e;
  }, [form, editing, wonMode, canAttach, needsEmpenho, launch, confirmEmpty]);

  const valid = Object.keys(errors).length === 0;

  const submit = async () => {
    if (saving) return;
    if (!valid) { setSubmitAttempted(true); return; }
    setSaving(true);
    setLaunchError(null);
    try {
      const obsList = form.observacoes || [];
      const payload = {
        ...form,
        observacoes: obsList,
        observacao: obsList.map((o) => o.text).join("; "),
        status: editing || launch ? form.status : (wonMode ? "Adjudicado" : "Disputar"),
        empenho: needsEmpenho ? (parseMoney(form.empenho) / 100).toFixed(2) : undefined,
      };
      if (editing) {
        await updateBid(editing.id, payload);
      } else if (launch) {
        await onLaunch(payload, confirmEmpty);
      } else {
        const created = await createBid(payload);
        if (wonMode) onCreated?.(created);
      }
      toast.success(launch ? "Licitação lançada. Oportunidade arquivada na Triagem." : editing ? "Licitação atualizada" : (wonMode ? "Licitação ganha cadastrada" : "Licitação cadastrada"));
      onOpenChange(false);
    } catch (e) {
      if (launch) setLaunchError(e.response?.data?.detail || "Não foi possível confirmar o lançamento.");
      else toast.error(formatApiError(e.response?.data?.detail));
    } finally {
      setSaving(false);
    }
  };

  const err = (k) => (touched[k] || submitAttempted) && errors[k];

  async function previewSource(file) {
    const tab = window.open("", "_blank");
    if (!tab) return;
    tab.opener = null;
    try {
      const { data } = await api.get("/triagem/oportunidades/" + sourceOpportunityId + "/documentos/" + file.triagem_document_id, { responseType: "blob" });
      const url = URL.createObjectURL(data);
      tab.location.href = url;
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (e) {
      tab.close();
      toast.error("Não foi possível abrir o documento da Triagem.");
    }
  }

  return (
    <Dialog open={open} onOpenChange={(value) => { if (!launch || !saving) onOpenChange(value); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl" data-testid="bid-modal">
        <DialogHeader>
          <DialogTitle className="font-heading">{editing ? "Editar Licitação" : wonMode ? "Adicionar Licitação Ganha" : "Nova Licitação"}</DialogTitle>
          <DialogDescription>{wonMode ? "Cadastre uma licitação já ganha. Ela será marcada como Adjudicada e entrará automaticamente no fluxo de execução/pós-venda." : "Preencha os campos obrigatórios (*) para cadastrar a disputa."}</DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-2">
          <div className="space-y-1.5">
            <Label>Nome do Objeto<Req /></Label>
            <Input
              data-testid="bid-objeto"
              value={form.objeto}
              onChange={(e) => set("objeto", e.target.value)}
              onBlur={() => { setTouched((t) => ({ ...t, objeto: true })); set("objeto", smartTitleCase(form.objeto)); }}
              placeholder="Ex: Aquisição de equipamentos de informática"
              aria-invalid={!!err("objeto") || undefined}
              aria-describedby={err("objeto") ? "err-objeto" : undefined}
              className={cn(err("objeto") && "border-alert focus-visible:ring-alert")}
            />
            {err("objeto") && <p id="err-objeto" className="text-xs text-alert">{errors.objeto}</p>}
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Modalidade<Req /></Label>
              <SelectWithAdd listType="modalidades" value={form.modalidade} onChange={(v) => set("modalidade", v)} placeholder="Selecione" testid="bid-modalidade" invalid={!!err("modalidade")} />
              {err("modalidade") && <p className="text-xs text-alert">{errors.modalidade}</p>}
            </div>
            <div className="space-y-1.5">
              <Label>Portal *</Label>
              <SelectWithAdd listType="portais" value={form.portal} onChange={(v) => set("portal", v)} placeholder="Selecione" testid="bid-portal" invalid={!!err("portal")} />
              {err("portal") && <p className="text-xs text-alert">{errors.portal}</p>}
            </div>
          </div>

          <div className="space-y-1.5">
            <Label>Números dos Itens<Req /></Label>
            <Input
              data-testid="bid-itens"
              value={form.itens}
              onChange={(e) => set("itens", e.target.value)}
              onBlur={() => setTouched((t) => ({ ...t, itens: true }))}
              placeholder="Ex: 1, 2, 5, 8"
              aria-invalid={!!err("itens") || undefined}
              aria-describedby={err("itens") ? "err-itens" : undefined}
              className={cn(err("itens") && "border-alert focus-visible:ring-alert")}
            />
            {err("itens") && <p id="err-itens" className="text-xs text-alert">{errors.itens}</p>}
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Data da Disputa<Req /></Label>
              <Input
                type="date"
                data-testid="bid-data"
                min={editing || wonMode ? undefined : todayStr()}
                value={form.data_disputa}
                onChange={(e) => set("data_disputa", e.target.value)}
                onBlur={() => setTouched((t) => ({ ...t, data_disputa: true }))}
                aria-invalid={!!err("data_disputa") || undefined}
                aria-describedby={err("data_disputa") ? "err-data" : undefined}
                className={cn(err("data_disputa") && "border-alert focus-visible:ring-alert")}
              />
              {err("data_disputa") && <p id="err-data" className="text-xs text-alert">{errors.data_disputa}</p>}
            </div>
            <div className="space-y-1.5">
              <Label>Hora<Req /></Label>
              <Input
                type="time"
                data-testid="bid-hora"
                value={form.hora}
                onChange={(e) => set("hora", e.target.value)}
                onBlur={() => setTouched((t) => ({ ...t, hora: true }))}
                aria-invalid={!!err("hora") || undefined}
                aria-describedby={err("hora") ? "err-hora" : undefined}
                className={cn(err("hora") && "border-alert focus-visible:ring-alert")}
              />
              {err("hora") && <p id="err-hora" className="text-xs text-alert">{errors.hora}</p>}
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Pregão<Req /></Label>
              <Input data-testid="bid-pregao" value={form.pregao} onChange={(e) => set("pregao", e.target.value)} onBlur={() => setTouched((t) => ({ ...t, pregao: true }))} placeholder="Ex: 90012/2026"
                aria-invalid={!!err("pregao") || undefined} aria-describedby={err("pregao") ? "err-pregao" : undefined}
                className={cn(err("pregao") && "border-alert focus-visible:ring-alert")} />
              {err("pregao") && <p id="err-pregao" className="text-xs text-alert">{errors.pregao}</p>}
            </div>
            <div className="space-y-1.5">
              <Label>UASG<Req /></Label>
              <Input data-testid="bid-uasg" value={form.uasg} onChange={(e) => set("uasg", e.target.value)} onBlur={() => setTouched((t) => ({ ...t, uasg: true }))} placeholder="Ex: 160088"
                aria-invalid={!!err("uasg") || undefined} aria-describedby={err("uasg") ? "err-uasg" : undefined}
                className={cn(err("uasg") && "border-alert focus-visible:ring-alert")} />
              {err("uasg") && <p id="err-uasg" className="text-xs text-alert">{errors.uasg}</p>}
            </div>
          </div>

          {launch && (
            <div className="space-y-1.5">
              <Label htmlFor="bid-launch-status">Status inicial</Label>
              <select id="bid-launch-status" data-testid="bid-launch-status" value={form.status}
                onChange={(e) => set("status", e.target.value)}
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm">
                {launch.statuses.map((status) => <option key={status}>{status}</option>)}
              </select>
            </div>
          )}

          {needsEmpenho && (
            <div className="space-y-1.5">
              <Label>Valor do empenho<Req /></Label>
              <div className="relative">
                <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm text-muted-foreground">R$</span>
                <Input data-testid="bid-empenho" inputMode="decimal" value={form.empenho || ""} placeholder="0,00"
                  onChange={(e) => set("empenho", e.target.value)} onBlur={() => setTouched((t) => ({ ...t, empenho: true }))}
                  aria-invalid={!!err("empenho") || undefined}
                  className={cn("pl-9 font-mono-num", err("empenho") && "border-alert focus-visible:ring-alert")} />
              </div>
              {err("empenho") ? <p className="text-xs text-alert">{errors.empenho}</p>
                : <p className="text-xs text-muted-foreground">Valor oficial do empenho. Alterar o orçamento depois não muda este valor.</p>}
            </div>
          )}

          {withOrgao && (
            <div className="space-y-1.5">
              <Label>Órgão</Label>
              <Input data-testid="bid-orgao" value={form.orgao || ""} onChange={(e) => set("orgao", e.target.value)}
                onBlur={() => set("orgao", (form.orgao || "").trim())}
                placeholder="Ex: Prefeitura Municipal de Belo Horizonte" />
              <p className="text-xs text-muted-foreground">Órgão contratante (opcional). Aparece na tabela da Execução & Pós-Venda.</p>
            </div>
          )}

          <div className="space-y-1.5">
            <Label>Observações</Label>
            <div className="rounded-lg border border-border bg-muted/30 p-3" data-testid="bid-obs">
              <ObservacaoTags value={form.observacoes} onChange={(arr) => set("observacoes", arr)} testid="bid-modal-obs" />
            </div>
            <p className="text-xs text-muted-foreground">Adicione anotações como tags coloridas (clique no “+”).</p>
          </div>

          <div className="space-y-1.5">
            <Label>Termo de Referência (PDF){canAttach && <Req />}</Label>
            {canAttach || form.termo_referencia ? (
              <FileUpload
                testid="bid-termo"
                accept=".pdf"
                value={form.termo_referencia}
                onPreview={form.termo_referencia?.triagem_document_id ? previewSource : undefined}
                onUploaded={(f) => set("termo_referencia", f)}
                onRemove={canRemoveDoc || (launch && canAttach) ? () => set("termo_referencia", null) : undefined}
                invalid={!!err("termo")}
              />
            ) : (
              <p className="text-xs text-muted-foreground" data-testid="bid-termo-no-perm">Seu usuário não tem permissão para anexar documentos.</p>
            )}
            {err("termo") && <p id="err-termo" className="text-xs text-alert">{errors.termo}</p>}
            {form.termo_referencia?.triagem_document_id && (
              <p className="text-xs text-muted-foreground">Confira se o PDF vindo da Triagem é o Termo de Referência.</p>
            )}
          </div>

          <div className="space-y-1.5">
            <Label>Anexos adicionais (opcional)</Label>
            {(form.anexos || []).length > 0 && (
              <div className="space-y-1.5" data-testid="bid-anexos-list">
                {form.anexos.map((a, i) => (
                  <div key={a.id || i} className="flex items-center justify-between rounded-md border border-border bg-accent/40 px-3 py-2 text-sm">
                    {a.triagem_document_id ? (
                      <button type="button" data-testid={`bid-anexo-preview-${i}`} onClick={() => previewSource(a)}
                        className="flex min-w-0 items-center gap-2 truncate hover:underline">
                        <FileText size={15} className="shrink-0 text-brand" />
                        <span className="truncate">{a.filename}</span>
                      </button>
                    ) : <a href={fileUrl(a.id)} target="_blank" rel="noreferrer" className="flex min-w-0 items-center gap-2 truncate hover:underline">
                      <FileText size={15} className="shrink-0 text-brand" />
                      <span className="truncate">{a.filename}</span>
                    </a>}
                    {(canRemoveDoc || (launch && canAttach)) && (
                      <button type="button" data-testid={`bid-anexo-remove-${i}`} onClick={() => set("anexos", form.anexos.filter((_, j) => j !== i))} className="text-muted-foreground hover:text-alert">
                        <X size={15} />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
            {canAttach && (
              <FileUpload
                testid="bid-anexo"
                accept=".pdf,.png,.jpg,.jpeg"
                value={null}
                onUploaded={(f) => set("anexos", [...(form.anexos || []), f])}
              />
            )}
          </div>
        </div>

        {launch?.needs_selection_confirmation && (
          <div className="flex items-start gap-2 rounded-md border border-amber-500/40 p-3">
            <Checkbox id="bid-launch-empty" data-testid="bid-launch-empty" checked={confirmEmpty} onCheckedChange={(value) => setConfirmEmpty(value === true)} />
            <Label htmlFor="bid-launch-empty">Nenhum lote ou item está selecionado na Triagem. Confirmo o lançamento sem seleção.</Label>
          </div>
        )}
        {launchError && (
          <p role="alert" className="text-sm text-alert" data-testid="bid-launch-error">
            {formatApiError(launchError)}
            {launchError.bid_id && (
              <Link className="ml-2 font-semibold underline" data-testid="bid-launch-conflict-link" to={`/licitacoes?licitacao=${launchError.bid_id}`}>Consultar licitação</Link>
            )}
          </p>
        )}
        <DialogFooter className="items-center gap-2 sm:justify-between">
          {submitAttempted && !valid ? (
            <p role="alert" data-testid="bid-required-msg" className="text-sm font-medium text-alert">Preencha os campos obrigatórios</p>
          ) : <span className="hidden sm:block" />}
          <div className="flex items-center gap-2">
            <Button variant="outline" disabled={Boolean(launch && saving)} onClick={() => onOpenChange(false)} data-testid="bid-cancel">Cancelar</Button>
            {/* Botão sempre habilitado: a validação ocorre no clique (submit). */}
            <Button onClick={submit} disabled={saving} data-testid="bid-save" className="bg-brand hover:bg-brand-hover">
              {saving ? "Salvando..." : "Salvar"}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
