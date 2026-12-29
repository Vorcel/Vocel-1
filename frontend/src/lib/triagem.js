import api, { formatApiError } from "@/lib/api";
import { fmtDate, money, parseMoney } from "@/lib/financeiro";

export const PHASES = [
  { id: "selecao", label: "Seleção inicial", color: "border-t-slate-400" },
  { id: "checklist", label: "Check-list", color: "border-t-sky-500" },
  { id: "analise", label: "Relatório de Análise", color: "border-t-violet-500" },
  { id: "comparativo", label: "Comparativo", color: "border-t-emerald-500" },
  { id: "lancamento", label: "Lançar no Vorcel" },
];

export const CATEGORIES = {
  edital: "Edital e TR",
  checklist: "Check-list",
  analise: "Relatório de Análise",
  comparativo: "Comparativo",
};

export const LINKS = {
  portal_url: "Página da licitação",
  pncp_url: "PNCP",
  drive_url: "Google Drive",
};

export const VALUE_LABELS = {
  informado: "Valor informado",
  nao_informado: "Valor não informado",
  sigiloso: "Orçamento sigiloso",
};

export const opportunityPath = (id = "") => "/triagem/oportunidades" + (id ? "/" + id : "");
export const errorMessage = (error) => formatApiError(error.response?.data?.detail ?? error.message);

export function moneyInput(value) {
  const text = value.trim();
  // Aceita formato brasileiro com agrupamento e centavos ou decimal sem agrupamento.
  if (!/^(?:\d+(?:[.,]\d{1,2})?|\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?)$/.test(text)) return null;
  const grouped = /^\d{1,3}(?:\.\d{3})+$/.test(text);
  const cents = parseMoney(grouped ? text.replace(/\./g, "") : text);
  return Number.isSafeInteger(cents) && cents >= 0 && cents <= 1e12 ? cents : null;
}

export function valueText(record) {
  return record.value_state === "informado" ? money(record.estimated_cents) : VALUE_LABELS[record.value_state];
}

export function summarize(lots) {
  let known_cents = null;
  let unknown_count = 0;
  let confidential_count = 0;
  for (const lot of lots) {
    if (lot.value_state === "informado") known_cents = (known_cents ?? 0) + lot.estimated_cents;
    else {
      unknown_count++;
      if (lot.value_state === "sigiloso") confidential_count++;
    }
  }
  return { count: lots.length, known_cents, unknown_count, confidential_count };
}

export function unitLabel(lots, singular = false) {
  if (lots.every((lot) => lot.tipo === "lote")) return singular ? "lote" : "lotes";
  if (lots.every((lot) => lot.tipo === "item")) return singular ? "item" : "itens";
  return singular ? "registro" : "registros";
}

export function summaryText(summary, lots) {
  if (!summary.count) {
    const unit = unitLabel(lots, true);
    return "Nenhum " + unit + " selecionado";
  }
  if (summary.known_cents == null) {
    return summary.confidential_count === summary.count ? VALUE_LABELS.sigiloso : VALUE_LABELS.nao_informado;
  }
  const amount = money(summary.known_cents);
  if (!summary.unknown_count) return amount;
  return amount + " + " + summary.unknown_count + " " + unitLabel(lots, summary.unknown_count === 1) + " sem valor informado";
}

export function disputeDate(value) {
  if (!value) return "";
  const day = new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Sao_Paulo", weekday: "short" })
    .format(new Date(value + "T15:00:00Z")).replace(".", "");
  return fmtDate(value) + " · " + day;
}

const normalize = (text) => String(text ?? "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const contains = (haystack, needle) => normalize(haystack).includes(normalize(needle.trim()));
const classifyOrder = (map, id) => map.get(id)?.ordem ?? Infinity;
const compareText = (a, b) => a === b ? 0 : a < b ? -1 : 1;
const byDate = (a, b) => compareText(
  (a.data_disputa || "9999-99-99") + (a.hora || "99:99"),
  (b.data_disputa || "9999-99-99") + (b.hora || "99:99")
);

export const EMPTY_FILTERS = {
  search: "", portal: "", classification: "", phase: "", period: { from: "", to: "" },
  order: "date", orgao: "", min: "", max: "", valueState: "",
  docs: {},
};

export function filterOpportunities(rows, filters, classificationMap) {
  const min = moneyInput(filters.min);
  const max = moneyInput(filters.max);
  const query = normalize(filters.search).trim();
  return rows.filter((o) => {
    if (filters.portal && o.portal_id !== filters.portal) return false;
    if (filters.classification === "none" && o.classificacao_id) return false;
    if (filters.classification && filters.classification !== "none" && o.classificacao_id !== filters.classification) return false;
    if (filters.phase && o.phase !== filters.phase) return false;
    if (filters.period.from && (!o.data_disputa || o.data_disputa < filters.period.from)) return false;
    if (filters.period.to && (!o.data_disputa || o.data_disputa > filters.period.to)) return false;
    if (!contains(o.orgao, filters.orgao)) return false;
    if (filters.valueState && o.value_state !== filters.valueState) return false;
    if ((min != null || max != null) && o.estimated_cents == null) return false;
    if (min != null && o.estimated_cents < min) return false;
    if (max != null && o.estimated_cents > max) return false;
    if (Object.entries(filters.docs).some(([category, value]) =>
      value && (value === "yes") !== o.documents.some((doc) => doc.categoria === category)
    )) return false;
    if (!query) return true;
    const text = normalize([o.objeto, o.orgao, o.pregao, o.external_id, o.itens,
      ...o.lots.flatMap((lot) => [lot.tipo, lot.numero, lot.descricao])].join(" "));
    return query.split(/\s+/).every((term) => text.includes(term));
  }).sort((a, b) => {
    let diff = 0;
    if (filters.order === "created") diff = compareText(b.created_at, a.created_at);
    if (filters.order === "value") diff = compareText(b.estimated_cents ?? -1, a.estimated_cents ?? -1);
    if (filters.order === "classification") diff = compareText(
      classifyOrder(classificationMap, a.classificacao_id), classifyOrder(classificationMap, b.classificacao_id)
    );
    return diff || byDate(a, b) || compareText(a.id, b.id);
  });
}

export function applySelection(opportunity, ids, selected) {
  const keys = new Set(ids);
  const lots = opportunity.lots.map((lot) => keys.has(lot.id) ? { ...lot, selected } : lot);
  return { ...opportunity, lots, selected_values: summarize(lots.filter((lot) => lot.selected)) };
}

export async function prepareDocument(draft, uploaded) {
  const base = { categoria: draft.categoria, nome: draft.nome.trim() || null };
  if (draft.kind === "link") return { ...base, url: draft.url.trim() };
  if (!draft.file) throw new Error("Selecione um arquivo para anexar.");
  if (!uploaded.has(draft.file)) {
    const form = new FormData();
    form.append("file", draft.file);
    const { data } = await api.post("/triagem/uploads", form);
    uploaded.set(draft.file, data.id);
  }
  return { ...base, file_id: uploaded.get(draft.file) };
}
