import { useRef, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { centsToInput } from "@/lib/financeiro";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "@/components/ui/dialog";
import { CATEGORIES, LINKS, errorMessage, moneyInput, opportunityPath, prepareDocument } from "@/lib/triagem";
import { CheckField, Field, ValueFields } from "./TriagemFields";
import { DocumentFields, newDocument } from "./TriagemDocuments";

const EMPTY = {
  portal_id: "", modalidade_id: "", orgao: "", objeto: "", pregao: "", external_id: "",
  data_disputa: "", hora: "", itens: "", observacao: "", classificacao_id: "",
  money: "", value_state: "nao_informado", portal_url: "", pncp_url: "", drive_url: "",
};

const nullable = ["portal_id", "modalidade_id", "pregao", "external_id", "data_disputa", "hora", "classificacao_id"];
const stampMoney = (row) => ({ ...row, money: centsToInput(row.estimated_cents) });
const diff = (fields, original) => Object.fromEntries(Object.entries(fields)
  .filter(([key, value]) => value !== (original[key] ?? null)));

function cost(row) {
  const cents = row.value_state === "informado" ? moneyInput(row.money) : null;
  if (row.value_state === "informado" && cents == null) throw new Error("Confira os valores estimados em reais.");
  return { value_state: row.value_state, estimated_cents: cents };
}

function lotPayload(lot) {
  const { tipo, numero, descricao, selected, observacao, ordem } = lot;
  return { tipo, numero: numero.trim(), descricao: descricao.trim(), selected, observacao: observacao.trim(), ordem: Number(ordem), ...cost(lot) };
}

function options(rows, current, placeholder, previous) {
  const visible = rows.filter((item) => item.ativo || item.id === current);
  if (current && !visible.some((item) => item.id === current)) {
    visible.push({ id: current, nome: previous || "Cadastro anterior", ativo: false });
  }
  return [{ value: "", label: placeholder }, ...visible.map((item) => ({
    value: item.id, label: item.nome + (item.ativo ? "" : " · Inativo"),
  }))];
}

function LotEditor({ lot, update, remove }) {
  const prefix = "triagem-lote-" + lot.key;
  return (
    <details open={!lot.id || undefined} className="rounded-md border border-border bg-card">
      <summary data-testid="triagem-editar-lote" className="cursor-pointer break-words px-3 py-2 text-sm font-medium">
        {lot.numero ? (lot.tipo === "lote" ? "Lote " : "Item ") + lot.numero : "Novo lote ou item"}
        {lot.descricao && " · " + lot.descricao}
      </summary>
      <div className="grid gap-3 p-3 pt-1 sm:grid-cols-2">
        <Field label="Tipo" testid={prefix + "-tipo"} value={lot.tipo}
          options={[{ value: "lote", label: "Lote" }, { value: "item", label: "Item" }]}
          onChange={(e) => update("tipo", e.target.value)} />
        <Field label="Número" testid={prefix + "-numero"} value={lot.numero} maxLength={120} required onChange={(e) => update("numero", e.target.value)} />
        <Field className="sm:col-span-2" label="Descrição" testid={prefix + "-descricao"} value={lot.descricao} required
          maxLength={4000} textarea onChange={(e) => update("descricao", e.target.value)} />
        <ValueFields record={lot} update={update} prefix={prefix} />
        <Field label="Ordem" testid={prefix + "-ordem"} value={lot.ordem} type="number" min={0} max={1000000} required
          onChange={(e) => update("ordem", e.target.value)} />
        <Field className="sm:col-span-2" label="Observações" testid={prefix + "-observacoes"} value={lot.observacao}
          maxLength={8000} textarea onChange={(e) => update("observacao", e.target.value)} />
        <CheckField testid={prefix + "-selected"} checked={lot.selected} onCheckedChange={(checked) => update("selected", checked === true)}>
          Selecionado
        </CheckField>
        <Button type="button" variant="ghost" className="justify-self-end text-destructive" data-testid={prefix + "-remover"} onClick={remove}>
          <Trash2 size={15} /> Remover
        </Button>
      </div>
    </details>
  );
}

export function OpportunityForm({ opportunity, meta, canManageDocs, close, onSaved, showDuplicate }) {
  const [form, setForm] = useState(() => {
    if (!opportunity) return EMPTY;
    const values = stampMoney(opportunity);
    return Object.fromEntries(Object.keys(EMPTY).map((key) => [key, values[key] ?? EMPTY[key]]));
  });
  const [lots, setLots] = useState(() => (opportunity?.lots || []).map((lot) => ({ ...stampMoney(lot), key: lot.id })));
  const [documents, setDocuments] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [duplicate, setDuplicate] = useState(null);
  const uploaded = useRef(new WeakMap());
  const next = useRef(0);
  const update = (key, value) => setForm((prev) => ({ ...prev, [key]: value }));
  const field = (key) => ({
    testid: "triagem-form-" + key.replaceAll("_", "-"), value: form[key], onChange: (e) => update(key, e.target.value),
  });

  function addLot() {
    const key = "novo-" + next.current++;
    setLots((prev) => [...prev, {
      key, tipo: "lote", numero: "", descricao: "", observacao: "", value_state: "nao_informado",
      money: "", selected: false, ordem: Math.min(1000000, Math.max(0, ...prev.map((lot) => Number(lot.ordem) || 0)) + 1),
    }]);
  }

  async function submit(e) {
    e.preventDefault();
    setError("");
    setDuplicate(null);
    setBusy(true);
    try {
      const { orgao, objeto, itens, observacao } = form;
      const fields = { orgao: orgao.trim(), objeto: objeto.trim(), itens: itens.trim(), observacao: observacao.trim(), ...cost(form) };
      for (const key of nullable) fields[key] = form[key].trim() || null;
      if (!fields.pregao && !fields.external_id) throw new Error("Informe o número do processo ou o identificador no portal.");
      const links = canManageDocs ? Object.fromEntries(Object.keys(LINKS).map((key) => [key, form[key].trim() || null])) : {};
      const lotRows = lots.map((row) => ({ id: row.id, values: lotPayload(row) }));
      const originalLots = new Map((opportunity?.lots || []).map((lot) => [lot.id, lot]));
      const newDocs = [];
      for (const document of documents) newDocs.push(await prepareDocument(document, uploaded.current));
      let response;
      if (opportunity) {
        const kept = new Set(lotRows.map((item) => item.id));
        response = await api.patch(opportunityPath(opportunity.id), {
          fields: diff(fields, opportunity), links: diff(links, opportunity),
          edit_lots: lotRows.filter((item) => item.id)
            .map(({ id, values }) => ({ id, changes: diff(values, originalLots.get(id)) }))
            .filter(({ changes }) => Object.keys(changes).length > 0),
          remove_lots: [...originalLots.keys()].filter((id) => !kept.has(id)),
          add_lots: lotRows.filter((item) => !item.id).map((item) => item.values),
          add_documents: newDocs,
        });
      } else {
        response = await api.post(opportunityPath(), {
          ...fields, links: Object.fromEntries(Object.entries(links).filter(([, value]) => value)),
          lots: lotRows.map((item) => item.values), documents: newDocs,
        });
      }
      onSaved(response.data);
      toast.success(opportunity ? "Oportunidade atualizada." : "Oportunidade cadastrada.");
      close();
    } catch (err) {
      setError(errorMessage(err));
      const detail = err.response?.data?.detail;
      if (detail?.code === "duplicate" && detail.id) setDuplicate(detail.id);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !busy) close(); }}>
      <DialogContent className="max-h-[92dvh] w-[calc(100%-1.5rem)] max-w-3xl overflow-hidden">
        <DialogTitle>{opportunity ? "Editar oportunidade" : "Nova oportunidade"}</DialogTitle>
        <DialogDescription className="sr-only">Dados, lotes, links e documentos da oportunidade.</DialogDescription>
        <form onSubmit={submit} className="flex min-h-0 flex-col gap-3 overflow-hidden" onInvalidCapture={(e) => {
          let section = e.target.closest("details");
          while (section) {
            section.open = true;
            section = section.parentElement.closest("details");
          }
        }}>
          <div className="grid min-h-0 gap-3 overflow-y-auto px-1 pb-1">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Data da disputa (Brasília)" {...field("data_disputa")} type="date" />
              <Field label="Horário (Brasília)" {...field("hora")} type="time" />
              <Field label="Portal" {...field("portal_id")} required
                options={options(meta.portais, opportunity?.portal_id, "Selecione o portal", opportunity?.portal_nome)} />
              <Field label="Identificador no portal" {...field("external_id")} maxLength={120} />
              <Field label="Órgão" className="sm:col-span-2" {...field("orgao")} required maxLength={240} />
              <Field label="Modalidade" {...field("modalidade_id")}
                options={options(meta.modalidades, opportunity?.modalidade_id, "Sem modalidade", opportunity?.modalidade_nome)} />
              <Field label="Número do pregão ou processo" {...field("pregao")} maxLength={120} />
              <Field label="Objeto" className="sm:col-span-2" {...field("objeto")} textarea required maxLength={4000} />
              <Field label="Descrição complementar dos itens" className="sm:col-span-2" {...field("itens")} textarea maxLength={8000} />
            </div>
            <details className="rounded-md border border-border px-3 py-2">
              <summary data-testid="triagem-info-complementares" className="cursor-pointer text-sm font-medium">Informações complementares</summary>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <ValueFields record={form} update={update} prefix="triagem-global" />
                <Field label="Classificação" {...field("classificacao_id")}
                  options={options(meta.classificacoes, opportunity?.classificacao_id, "Sem classificação")} />
                <Field label="Observações" className="sm:col-span-2" {...field("observacao")} textarea maxLength={8000} />
              </div>
            </details>
            <details className="rounded-md border border-border px-3 py-2">
              <summary data-testid="triagem-form-lotes" className="cursor-pointer text-sm font-medium">Lotes e itens{lots.length > 0 && " (" + lots.length + ")"}</summary>
              <div className="mt-3 grid gap-2">
                <p className="text-xs text-muted-foreground">Cadastre cada unidade de participação. Informe os itens de um lote na descrição do próprio lote.</p>
                {lots.map((lot) => <LotEditor key={lot.key} lot={lot}
                  update={(key, value) => setLots((prev) => prev.map((item) => item.key === lot.key ? { ...item, [key]: value } : item))}
                  remove={() => setLots((prev) => prev.filter((item) => item.key !== lot.key))} />)}
                <Button type="button" size="sm" variant="outline" className="justify-self-start" disabled={lots.length >= 300}
                  data-testid="triagem-adicionar-lote" onClick={addLot}><Plus size={16} /> Adicionar lote/item</Button>
              </div>
            </details>
            {canManageDocs && <>
              <details className="rounded-md border border-border px-3 py-2">
                <summary data-testid="triagem-form-links" className="cursor-pointer text-sm font-medium">Links externos</summary>
                <div className="mt-3 grid gap-3">
                  {Object.entries(LINKS).map(([key, label]) => <Field key={key} label={label} type="url" {...field(key)} placeholder="https://" />)}
                </div>
              </details>
              <details className="rounded-md border border-border px-3 py-2">
                <summary data-testid="triagem-form-documentos" className="cursor-pointer text-sm font-medium">Documentos</summary>
                <div className="mt-3 grid gap-2">
                  {opportunity?.documents.map((doc) => (
                    <p key={doc.id} className="break-words text-xs text-muted-foreground">{CATEGORIES[doc.categoria]} · {doc.nome || doc.url}</p>
                  ))}
                  {documents.map((draft) => (
                    <div key={draft.key} className="grid gap-2 rounded border border-border p-2">
                      <DocumentFields draft={draft} prefix={"triagem-anexo-" + draft.key}
                        update={(patch) => setDocuments((prev) => prev.map((doc) => doc.key === draft.key ? { ...doc, ...patch } : doc))} />
                      <Button type="button" size="sm" variant="ghost" className="justify-self-end"
                        data-testid="triagem-retirar-anexo" onClick={() => setDocuments((prev) => prev.filter((doc) => doc.key !== draft.key))}>Remover rascunho</Button>
                    </div>
                  ))}
                  <Button type="button" size="sm" variant="outline" className="justify-self-start"
                    disabled={documents.length + (opportunity?.documents.length || 0) >= 100}
                    data-testid="triagem-form-adicionar-documento" onClick={() => {
                      const key = next.current++;
                      setDocuments((prev) => [...prev, { ...newDocument(), key }]);
                    }}><Plus size={16} /> Adicionar documento</Button>
                </div>
              </details>
            </>}
          </div>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          {duplicate && <Button type="button" variant="outline" className="justify-self-start"
            data-testid="triagem-abrir-duplicada" onClick={() => showDuplicate(duplicate)}>Abrir oportunidade existente</Button>}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} data-testid="triagem-cancelar-oportunidade" onClick={close}>Cancelar</Button>
            <Button disabled={busy} data-testid="triagem-salvar-oportunidade">
              {busy ? "Salvando…" : opportunity ? "Salvar alterações" : "Cadastrar oportunidade"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
