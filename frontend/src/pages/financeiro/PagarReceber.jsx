import { useEffect, useState } from "react";
import {
  AlertTriangle, ArrowDownToLine, ArrowUpFromLine, CheckCircle2, ClipboardCheck, ListChecks, PieChart,
} from "lucide-react";
import { toast } from "sonner";
import { useFinance } from "@/context/FinanceContext";
import { apiError, finApi, flowTitle, money } from "@/lib/financeiro";
import { EntriesTable } from "@/components/financeiro/EntriesTable";
import { PeriodHeading, useEntryFilters } from "@/components/financeiro/EntryFilters";
import { ExecutionUpdates, ReceivableQueue, useReceivableQueue } from "@/components/financeiro/ReceivableQueue";
import { EmptyState, KpiCard, Money, PageHeader, Panel, TonePill } from "@/components/financeiro/ui";

// Cards = agregado do servidor com os MESMOS filtros da tabela (todas as páginas).
function useTypeSummary(type) {
  const { version } = useFinance();
  const filters = useEntryFilters({ type, initialStatus: type === "pagar" ? "aberto" : "" });
  const { params } = filters;
  const [data, setData] = useState(null);
  const [selecionados, setSelecionados] = useState([]);
  useEffect(() => {
    let alive = true;
    finApi.resumo(params).then((d) => alive && setData(d)).catch((e) => alive && toast.error(apiError(e)));
    return () => { alive = false; };
  }, [params, version]);
  return { filters, data, selecionados, setSelecionados };
}

const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
const cnt = (x, um = "lançamento", varios = `${um}s`) => plural(x?.count ?? 0, um, varios);

function SelectedCard({ type, rows }) {
  return (
    <KpiCard testid={`fin-${type}-selecionados`} icon={ListChecks} tone="info" label="Selecionados"
      value={money(rows.reduce((s, e) => s + e.open_cents, 0))} sub={plural(rows.length, "lançamento selecionado", "lançamentos selecionados")} />
  );
}

export function Pagar() {
  const { filters, data, selecionados, setSelecionados } = useTypeSummary("pagar");
  return (
    <>
      <PageHeader icon={ArrowUpFromLine} title="Contas a Pagar" subtitle="Despesas, parcelas, recorrências e vencimentos." />
      <PeriodHeading period={filters.period} />
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard testid="fin-pagar-aberto" icon={ArrowUpFromLine} tone="warning" highlight flow="out" label={filters.period.mode === "todos" ? "Total a pagar" : "A pagar no período"} value={money(data?.aberto_periodo?.cents)} sub={cnt(data?.aberto_periodo)} />
        <KpiCard testid="fin-pagar-vencidas" icon={AlertTriangle} tone="danger" flow="out" label="Vencidas" value={money(data?.vencidas?.cents)} sub={cnt(data?.vencidas)} />
        <KpiCard testid="fin-pagar-pagas" icon={CheckCircle2} tone="success" flow="out" label="Pago no período" value={money(data?.realizado_periodo?.cents)}
          sub={`${cnt(data?.realizado_periodo)} · ${data?.parciais?.count ?? 0} parcialmente pago(s)`} />
        <SelectedCard type="pagar" rows={selecionados} />
      </div>
      <Panel className="mt-5" bodyClassName="pt-5"><EntriesTable intervalo={data?.intervalo} filters={filters} pageKey="pagar" onSelectionChange={setSelecionados} /></Panel>
      <CategoryBreakdown data={data} period={filters.period} />
    </>
  );
}

function CategoryBreakdown({ data, period }) {
  const { byId } = useFinance();
  const rows = data?.por_categoria || [];
  const total = rows.reduce((s, r) => s + r.cents, 0);
  return (
    <Panel className="mt-5" icon={PieChart} title="Despesas por categoria" subtitle={`Distribuição do total a pagar (${money(total)}) · ${flowTitle(period)}, conforme os filtros da tabela.`} testid="fin-pagar-categorias">
      {rows.length ? (
        <ul className="grid grid-cols-1 gap-x-8 gap-y-3 md:grid-cols-2">
          {rows.map((r) => {
            const pct = total ? (r.cents / total) * 100 : 0;
            const cor = byId[r.category_id]?.cor || "var(--fin-muted)";
            return (
              <li key={r.category_id || "sem"}>
                <div className="flex items-baseline justify-between gap-3 text-sm">
                  <span className="truncate font-medium" style={{ color: "var(--fin-ink)" }}>{byId[r.category_id]?.nome || r.nome}</span>
                  <span className="shrink-0 text-sm" style={{ color: "var(--fin-ink)" }}><Money cents={r.cents} flow="out" strong /> · {pct.toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%</span>
                </div>
                <div className="mt-1.5 h-2 overflow-hidden rounded-full" style={{ background: "var(--fin-muted-soft)" }}>
                  <div className="h-full rounded-full" style={{ width: `${Math.max(pct, 1.5)}%`, background: cor }} />
                </div>
              </li>
            );
          })}
        </ul>
      ) : <EmptyState icon={PieChart} title="Sem despesas no período" />}
    </Panel>
  );
}

export function Receber() {
  const { filters, data, selecionados, setSelecionados } = useTypeSummary("receber");
  const queue = useReceivableQueue();
  const aguardando = queue.items.reduce((s, r) => s + r.amount_cents, 0);
  return (
    <>
      <PageHeader icon={ArrowDownToLine} title="Contas a Receber" subtitle="Recebíveis oficiais, aprovações da Execução e baixa de recebimentos." />
      <PeriodHeading period={filters.period} />
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard testid="fin-receber-aberto" icon={ArrowDownToLine} tone="success" highlight flow="in" label={filters.period.mode === "todos" ? "Total a receber" : "A receber no período"} value={money(data?.aberto_periodo?.cents)} sub={cnt(data?.aberto_periodo, "recebível", "recebíveis")} />
        <KpiCard testid="fin-receber-atraso" icon={AlertTriangle} tone="danger" flow="in" label="Em atraso" value={money(data?.vencidas?.cents)} sub={cnt(data?.vencidas, "recebível", "recebíveis")} />
        <KpiCard testid="fin-receber-recebido" icon={CheckCircle2} tone="success" flow="in" label="Recebido no período" value={money(data?.realizado_periodo?.cents)}
          sub={`${cnt(data?.realizado_periodo)} · ${data?.parciais?.count ?? 0} parcialmente recebido(s)`} />
        <SelectedCard type="receber" rows={selecionados} />
      </div>
      <div className="mt-5 grid grid-cols-1 gap-5 2xl:grid-cols-[minmax(0,1fr)_380px]">
        <Panel className="2xl:order-2" icon={ClipboardCheck} title="Fila de aprovação" testid="fin-receber-queue"
          subtitle="Solicitações da Execução & Pós-Venda. Ainda não são recebíveis."
          actions={queue.items.length > 0 && <TonePill tone="warning">{queue.items.length} pendente(s) · {money(aguardando)}</TonePill>}>
          <ExecutionUpdates updates={queue.updates} />
          <ReceivableQueue items={queue.items} loading={queue.loading} />
        </Panel>
        <Panel className="2xl:order-1" title="Recebíveis" subtitle="Somente recebíveis oficiais (aprovados ou lançados no Financeiro)." bodyClassName="pt-1">
          <EntriesTable intervalo={data?.intervalo} filters={filters} pageKey="receber" onSelectionChange={setSelecionados} />
        </Panel>
      </div>
    </>
  );
}
