import { Search, SlidersHorizontal } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { DateRangePicker } from "@/components/DateRangePicker";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { cn } from "@/lib/utils";
import { CATEGORIES, EMPTY_FILTERS, PHASES, VALUE_LABELS, moneyInput } from "@/lib/triagem";
import { Field, selectClass } from "./TriagemFields";

function QuickSelect({ label, testid, value, onChange, options, className }) {
  return (
    <select title={label} aria-label={label} data-testid={testid}
      className={cn(selectClass, "col-span-3 max-w-full sm:w-auto sm:max-w-44", className)} value={value} onChange={(e) => onChange(e.target.value)}>
      {options.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
    </select>
  );
}

const option = (value, label) => ({ value, label });

export function TriagemFilters({ filters, setFilters, ports, classifications }) {
  const set = (key, value) => setFilters((prev) => ({ ...prev, [key]: value }));
  const props = (key) => ({ value: filters[key], onChange: (e) => set(key, e.target.value) });
  const advanced = [filters.orgao, filters.min, filters.max, filters.valueState, ...Object.values(filters.docs)].filter(Boolean).length;
  const invalidAmount = [filters.min, filters.max].some((value) => value.trim() && moneyInput(value) == null);
  const invalidRange = moneyInput(filters.min) != null && moneyInput(filters.max) != null && moneyInput(filters.min) > moneyInput(filters.max);

  return (
    <div className="grid min-w-0 grid-cols-6 items-center gap-1.5 sm:flex sm:flex-wrap" aria-label="Pesquisar e filtrar oportunidades">
      <div className="relative col-span-4 min-w-0 flex-[1_1_12rem] sm:min-w-40">
        <Search size={16} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
        <Input className="pl-8" type="search" aria-label="Pesquisar oportunidades" data-testid="triagem-busca"
          placeholder="Buscar órgão, objeto, número ou lote…" {...props("search")} />
      </div>
      <QuickSelect label="Filtrar por portal" testid="triagem-filtro-portal" value={filters.portal} onChange={(v) => set("portal", v)}
        options={[option("", "Todos os portais"), ...ports.map((item) => option(item.id, item.nome))]} />
      <QuickSelect label="Filtrar por classificação" testid="triagem-filtro-classificacao" value={filters.classification}
        onChange={(v) => set("classification", v)} options={[
          option("", "Classificação"), option("none", "Sem classificação"),
          ...classifications.map((item) => option(item.id, item.nome)),
        ]} />
      <QuickSelect label="Filtrar por fase" testid="triagem-filtro-fase" value={filters.phase} onChange={(v) => set("phase", v)} className="hidden sm:block"
        options={[option("", "Todas as fases"), ...PHASES.map((phase) => option(phase.id, phase.label))]} />
      <DateRangePicker value={filters.period} onChange={(range) => set("period", range)} testid="triagem-filtro-periodo"
        months={1} className="col-span-3 min-w-0" />
      <QuickSelect label="Ordenação" testid="triagem-ordenacao" value={filters.order} onChange={(v) => set("order", v)}
        options={[option("date", "Data da disputa"), option("created", "Cadastro recente"),
          option("value", "Maior valor global"), option("classification", "Classificação")]} />
      <Sheet>
        <SheetTrigger asChild>
          <Button type="button" variant="outline" size="sm" className="h-9 max-sm:col-span-2 max-sm:col-start-5 max-sm:row-start-1"
            data-testid="triagem-filtros-avancados">
            <SlidersHorizontal size={15} /> Filtros{advanced > 0 ? " (" + advanced + ")" : ""}
          </Button>
        </SheetTrigger>
        <SheetContent className="w-full max-w-[23rem] overflow-y-auto">
          <SheetHeader>
            <SheetTitle>Filtros avançados</SheetTitle>
            <SheetDescription>Os filtros se aplicam às cinco fases.</SheetDescription>
          </SheetHeader>
          <div className="mt-4 grid gap-3">
            <Field label="Órgão" testid="triagem-filtro-orgao" {...props("orgao")} />
            <Field label="Valor global mínimo (R$)" testid="triagem-filtro-valor-minimo" inputMode="decimal" {...props("min")} />
            <Field label="Valor global máximo (R$)" testid="triagem-filtro-valor-maximo" inputMode="decimal" {...props("max")} />
            {(invalidAmount || invalidRange) && <p role="alert" className="text-xs text-destructive">
              {invalidAmount ? "Informe valores válidos em reais." : "O valor máximo deve ser maior ou igual ao mínimo."}
            </p>}
            <Field label="Orçamento global" testid="triagem-filtro-orcamento" {...props("valueState")}
              options={[option("", "Qualquer situação"), ...Object.entries(VALUE_LABELS).map(([key, value]) => option(key, value))]} />
            {Object.entries(CATEGORIES).map(([key, label]) => (
              <Field key={key} label={label} testid={"triagem-filtro-doc-" + key}
                options={[option("", "Indiferente"), option("yes", "Com documento"), option("no", "Sem documento")]}
                value={filters.docs[key] || ""} onChange={(e) => set("docs", { ...filters.docs, [key]: e.target.value })} />
            ))}
            <Button type="button" variant="outline" data-testid="triagem-limpar-filtros" onClick={() => setFilters(EMPTY_FILTERS)}>
              Limpar filtros
            </Button>
          </div>
        </SheetContent>
      </Sheet>
    </div>
  );
}
