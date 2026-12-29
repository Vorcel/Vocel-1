import { useEffect, useState } from "react";
import { Plus } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";
import { Button } from "@/components/ui/button";
import { errorMessage } from "@/lib/triagem";
import { CheckField, Field } from "./TriagemFields";

const path = "/triagem/classificacoes";

function ClassificationRow({ row, close, update }) {
  const [form, setForm] = useState(row);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const set = (key, value) => setForm((prev) => ({ ...prev, [key]: value }));
  const changed = ["nome", "cor", "ordem", "ativo"].some((key) => String(row[key]) !== String(form[key]));
  async function submit(e) {
    e.preventDefault();
    setSaving(true);
    setError("");
    const { nome, cor, ordem, ativo } = form;
    const payload = { nome: nome.trim(), cor, ordem: Number(ordem), ativo };
    try {
      const { data } = row.id ? await api.put(path + "/" + row.id, payload) : await api.post(path, payload);
      update(data);
      setForm(data);
      toast.success("Classificação salva.");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2 rounded-md border border-border bg-card p-3">
      <Field label="Nome" className="min-w-36 flex-1" testid="triagem-classificacao-nome" required maxLength={240}
        value={form.nome} onChange={(e) => set("nome", e.target.value)} />
      <Field label="Cor" className="w-16" testid="triagem-classificacao-cor" type="color" value={form.cor} onChange={(e) => set("cor", e.target.value)} />
      <Field label="Ordem" className="w-20" testid="triagem-classificacao-ordem" type="number" min={0} max={1000000}
        required value={form.ordem} onChange={(e) => set("ordem", e.target.value)} />
      <div className="flex h-9 items-center px-1"><CheckField testid="triagem-classificacao-ativa" checked={form.ativo}
        onCheckedChange={(checked) => set("ativo", checked === true)}>Ativa</CheckField></div>
      {!row.id && <Button type="button" variant="outline" disabled={saving} data-testid="triagem-classificacao-cancelar" onClick={close}>Cancelar</Button>}
      <Button type="submit" disabled={saving || (row.id && !changed)} data-testid="triagem-classificacao-salvar">
        {saving ? "Salvando…" : "Salvar"}
      </Button>
      {error && <p role="alert" className="w-full text-sm text-destructive">{error}</p>}
    </form>
  );
}

export default function TriagemSettings() {
  const [rows, setRows] = useState(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    api.get(path, { signal: controller.signal })
      .then(({ data }) => { if (!controller.signal.aborted) setRows(data); })
      .catch((err) => { if (!controller.signal.aborted) setError(errorMessage(err)); });
    return () => controller.abort();
  }, [retry]);

  function update(row) {
    setRows((prev) => [...prev.filter((item) => item.id !== row.id), row].sort((a, b) => a.ordem - b.ordem || a.nome.localeCompare(b.nome, "pt-BR")));
    setAdding(false);
  }

  return (
    <section className="grid max-w-3xl gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-heading text-lg font-semibold">Classificações da Triagem</h2>
        {rows && <Button variant="outline" size="sm" disabled={adding} data-testid="triagem-classificacao-adicionar" onClick={() => setAdding(true)}>
          <Plus size={16} /> Nova classificação
        </Button>}
      </div>
      {error && <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-destructive">
        {error} <Button variant="outline" size="sm" data-testid="triagem-classificacao-recarregar" onClick={() => setRetry((n) => n + 1)}>Tentar novamente</Button>
      </div>}
      {!rows && !error && <p role="status" className="text-sm text-muted-foreground">Carregando classificações…</p>}
      {adding && <ClassificationRow row={{ nome: "", cor: "#0C7B93", ordem: Math.min(1000000, Math.max(0, ...rows.map((row) => row.ordem)) + 1), ativo: true }}
        close={() => setAdding(false)} update={update} />}
      {rows?.map((row) => <ClassificationRow key={row.id} row={row} update={update} />)}
    </section>
  );
}
