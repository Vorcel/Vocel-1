import { applySelection, EMPTY_FILTERS, filterOpportunities, moneyInput, summarize, summaryText } from "@/lib/triagem";

jest.mock("@/lib/api", () => ({ __esModule: true, default: {} }));

const lot = (id, estimated_cents, value_state, selected = false) => ({
  id, tipo: "lote", numero: id, descricao: "Informática", estimated_cents, value_state, selected,
});
const known = (id, cents, selected) => lot(id, cents, "informado", selected);

test("converte reais em centavos preservando zero e rejeitando entradas inválidas", () => {
  expect(moneyInput("46.739,90")).toBe(4673990);
  expect(moneyInput("1.234")).toBe(123400);
  expect(moneyInput("0,00")).toBe(0);
  expect(moneyInput("1.25")).toBe(125);
  expect(moneyInput("")).toBeNull();
  expect(moneyInput("-0,10")).toBeNull();
  expect(moneyInput("1.23,45")).toBeNull();
});

test("a seleção atualiza só os lotes indicados, preservando o valor global e os documentos", () => {
  const rows = [known("1", 1850000, true), known("2", 4673990, true), known("4", 2840000, true)];
  const o = { id: "o", phase: "analise", estimated_cents: 32000000, lots: rows, documents: [{ id: "d" }] };
  expect(summarize(rows).known_cents).toBe(9363990);
  const changed = applySelection(o, ["4"], false);
  expect(changed.selected_values).toEqual({ count: 2, known_cents: 6523990, unknown_count: 0, confidential_count: 0 });
  expect(changed.phase).toBe(o.phase);
  expect(changed.documents).toBe(o.documents);
  expect(changed.estimated_cents).toBe(o.estimated_cents);
  expect(changed.lots[0]).toBe(rows[0]);
  expect(o.lots[2].selected).toBe(true);
});

test("distingue estimativa parcial, valor desconhecido, sigilo e ausência de seleção", () => {
  const secret = lot("2", null, "sigiloso", true);
  const unknown = lot("3", null, "nao_informado", true);
  const partial = [known("1", 0, true), secret];
  expect(summaryText(summarize(partial), partial)).toMatch(/0,00 \+ 1 lote sem valor informado/);
  expect(summaryText(summarize([secret]), [secret])).toBe("Orçamento sigiloso");
  expect(summaryText(summarize([unknown]), [unknown])).toBe("Valor não informado");
  expect(summaryText(summarize([]), [secret])).toBe("Nenhum lote selecionado");
});

test("combina busca, filtros e ordenação em várias fases sem mudar os registros", () => {
  const base = {
    orgao: "Município Fictício", objeto: "Computadores", external_id: "0009", pregao: null, itens: "",
    portal_id: "p", classificacao_id: null, data_disputa: "2027-01-04", hora: "09:30",
    created_at: "2026-12-28", documents: [{ categoria: "edital" }], lots: [lot("01", null, "nao_informado")],
  };
  const board = [
    { ...base, id: "a", phase: "selecao", estimated_cents: null },
    { ...base, id: "b", phase: "checklist", estimated_cents: 0, data_disputa: null },
    { ...base, id: "c", phase: "comparativo", estimated_cents: 100, data_disputa: "2027-01-03" },
  ];
  const filters = { ...EMPTY_FILTERS, search: "MUNICIPIO informática 01", portal: "p", docs: { edital: "yes" } };
  expect(filterOpportunities(board, filters, new Map()).map((o) => o.id)).toEqual(["c", "a", "b"]);
  expect(filterOpportunities(board, { ...filters, min: "0", max: "0" }, new Map())).toEqual([board[1]]);
  expect(filterOpportunities(board, { ...filters, phase: "comparativo" }, new Map())).toEqual([board[2]]);
  expect(board.map((o) => o.phase)).toEqual(["selecao", "checklist", "comparativo"]);
});
