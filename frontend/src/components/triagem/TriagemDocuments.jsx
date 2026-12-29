import { useEffect, useRef, useState } from "react";
import { Download, ExternalLink, FileText, Pencil, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { CATEGORIES, errorMessage, opportunityPath, prepareDocument } from "@/lib/triagem";
import { Field } from "./TriagemFields";

export const newDocument = (category = "edital") => ({
  categoria: category, kind: "file", nome: "", url: "", file: null,
});

export function DocumentFields({ draft, update, prefix, fixedCategory }) {
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {!fixedCategory && <Field label="Categoria" testid={prefix + "-categoria"} value={draft.categoria}
        options={Object.entries(CATEGORIES).map(([value, label]) => ({ value, label }))}
        onChange={(e) => update({ categoria: e.target.value })} />}
      <Field label="Origem" testid={prefix + "-tipo"} value={draft.kind} options={[
        { value: "file", label: "Arquivo" }, { value: "link", label: "Link" },
      ]} onChange={(e) => update({ kind: e.target.value })} />
      <Field label="Nome de exibição" testid={prefix + "-nome"} value={draft.nome} maxLength={240}
        onChange={(e) => update({ nome: e.target.value })} />
      {draft.kind === "file" ? (
        <div className="sm:col-span-2">
          <Field label="Arquivo (até 10 MB)" testid={prefix + "-arquivo"} type="file"
            onChange={(e) => update({ file: e.target.files[0] || null })} />
          {draft.file && <p className="mt-1 break-all text-xs text-muted-foreground">{draft.file.name}</p>}
        </div>
      ) : (
        <Field className="sm:col-span-2" label="Endereço do documento" testid={prefix + "-url"} type="url" required
          value={draft.url} placeholder="https://" onChange={(e) => update({ url: e.target.value })} />
      )}
    </div>
  );
}

const previewTypes = new Set(["application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp"]);

export function DocumentsDialog({ opportunity, category, canManage, save, close }) {
  const [draft, setDraft] = useState(null);
  const [replace, setReplace] = useState(null);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const staged = useRef(new WeakMap());
  const docs = opportunity.documents.filter((doc) => doc.categoria === category);
  const path = opportunityPath(opportunity.id);

  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview.url); }, [preview]);

  async function openFile(doc, download) {
    setBusy(true);
    setError("");
    try {
      const { data } = await api.get(path + "/documentos/" + doc.id, {
        params: { baixar: download }, responseType: "blob",
      });
      const url = URL.createObjectURL(data);
      if (download) {
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = doc.nome;
        anchor.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      } else {
        setPreview({ url, mime: doc.content_type, name: doc.nome });
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  function start(doc) {
    setError("");
    setReplace(doc?.id || null);
    setDraft({ ...newDocument(category), kind: doc?.url ? "link" : "file", nome: doc?.nome || "", url: doc?.url || "" });
  }

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const document = await prepareDocument(draft, staged.current);
      await save(replace
        ? { replace_documents: [{ id: replace, replacement: document }] }
        : { add_documents: [document] });
      setDraft(null);
      setReplace(null);
      setPreview(null);
      toast.success("Documento salvo.");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove(doc) {
    setBusy(true);
    setError("");
    try {
      await save({ remove_documents: [doc.id] });
      setPreview(null);
      if (replace === doc.id) setDraft(null);
      toast.success("Documento removido da oportunidade.");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !busy) close(); }}>
      <DialogContent className="max-h-[90dvh] w-[calc(100%-1.5rem)] max-w-2xl overflow-y-auto">
        <DialogTitle>{CATEGORIES[category]}</DialogTitle>
        <DialogDescription className="break-words">{opportunity.objeto}</DialogDescription>
        {docs.length === 0 && <p className="text-sm text-muted-foreground">Nenhum documento vinculado.</p>}
        {docs.length > 0 && (
          <ul className="grid gap-1">
            {docs.map((doc) => (
              <li key={doc.id} className="flex min-w-0 flex-wrap items-center gap-1 rounded border border-border px-2 py-1">
                <FileText size={15} className="shrink-0 text-muted-foreground" />
                <span className="min-w-[6rem] flex-1 truncate text-sm" title={doc.nome || doc.url}>{doc.nome || "Documento externo"}</span>
                {doc.url ? (
                  <Button asChild variant="ghost" size="icon" title="Abrir link">
                    <a aria-label="Abrir link" data-testid="triagem-abrir-link-documento" href={doc.url} target="_blank" rel="noopener noreferrer"><ExternalLink size={16} /></a>
                  </Button>
                ) : (
                  <>
                    {previewTypes.has(doc.content_type) && <Button type="button" variant="ghost" size="sm" disabled={busy}
                      data-testid="triagem-visualizar-documento" onClick={() => openFile(doc, false)}>Visualizar</Button>}
                    <Button type="button" variant="ghost" size="icon" title="Baixar" aria-label="Baixar" disabled={busy}
                      data-testid="triagem-baixar-documento" onClick={() => openFile(doc, true)}><Download size={16} /></Button>
                  </>
                )}
                {canManage && <>
                  <Button type="button" variant="ghost" size="icon" title="Substituir" aria-label="Substituir" disabled={busy}
                    data-testid="triagem-substituir-documento" onClick={() => start(doc)}><Pencil size={16} /></Button>
                  <Button type="button" variant="ghost" size="icon" title="Remover vínculo" aria-label="Remover vínculo" disabled={busy}
                    data-testid="triagem-remover-documento" onClick={() => remove(doc)}><Trash2 size={16} /></Button>
                </>}
              </li>
            ))}
          </ul>
        )}
        {preview && (preview.mime === "application/pdf" ? (
          <iframe title={preview.name} src={preview.url} className="h-[50dvh] min-h-48 w-full rounded border border-border" />
        ) : (
          <img src={preview.url} alt={preview.name} className="max-h-[50dvh] max-w-full object-contain" />
        ))}
        {canManage && !draft && (
          <Button type="button" variant="outline" className="justify-self-start" disabled={busy}
            data-testid="triagem-adicionar-documento" onClick={() => start()}><Plus size={16} /> Adicionar documento</Button>
        )}
        {draft && (
          <form onSubmit={submit} className="grid gap-3 rounded border border-border p-3">
            <DocumentFields draft={draft} update={(patch) => setDraft((prev) => ({ ...prev, ...patch }))}
              prefix="triagem-documento" fixedCategory />
            <div className="flex flex-wrap justify-end gap-2">
              <Button type="button" variant="outline" disabled={busy} data-testid="triagem-cancelar-documento"
                onClick={() => setDraft(null)}>Cancelar</Button>
              <Button disabled={busy} data-testid="triagem-salvar-documento">{busy ? "Salvando…" : "Salvar documento"}</Button>
            </div>
          </form>
        )}
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      </DialogContent>
    </Dialog>
  );
}
