import { memo } from "react";
import { useDraggable } from "@dnd-kit/core";
import {
  Archive, ArchiveRestore, Building2, CalendarDays, ChevronDown, ClipboardCheck, Clock3,
  FileSearch, FileText, Folder, Globe2, GripVertical, Landmark, Layers, MoreHorizontal, Pencil, Scale, Send,
} from "lucide-react";
import { PortalLogo } from "@/components/bids/PortalLogo";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger,
  DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import { CATEGORIES, LINKS, PHASES, disputeDate, summaryText, unitLabel, valueText } from "@/lib/triagem";
import { CheckField } from "./TriagemFields";

const DOC_ICONS = {
  edital: [FileText, "text-red-600 dark:text-red-400"],
  checklist: [ClipboardCheck, "text-blue-600 dark:text-blue-400"],
  analise: [FileSearch, "text-violet-600 dark:text-violet-400"],
  comparativo: [Scale, "text-emerald-600 dark:text-emerald-400"],
};
const LINK_ICONS = { portal_url: Globe2, pncp_url: Landmark, drive_url: Folder };

export function ClassificationBadge({ classification }) {
  if (!classification) return null;
  return (
    <span title={classification.nome} style={{ "--triagem-classification": classification.cor }} className="triagem-classification flex min-w-0 max-w-[48%] items-center gap-1 rounded-full px-2 py-1 text-[11px] font-semibold leading-none">
      <span className="truncate">{classification.nome}</span>
    </span>
  );
}

function CardActions({ o, access, handlers, locked }) {
  const archived = Boolean(o.archived_at);
  const canMove = access.move && !archived;
  if (!canMove && !access.edit && !access.archive && !access.docs) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button type="button" className="triagem-icon" title="Ações da oportunidade" aria-label="Ações da oportunidade"
          data-testid="triagem-card-acoes"><MoreHorizontal size={17} /></button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {access.edit && <DropdownMenuItem data-testid="triagem-card-menu-editar" onSelect={() => handlers.open("edit", o.id)}>
          <Pencil size={15} className="mr-2" /> Editar
        </DropdownMenuItem>}
        {access.docs && <DropdownMenuItem data-testid="triagem-card-menu-links" onSelect={() => handlers.open("link", o.id)}>
          <Globe2 size={15} className="mr-2" /> Gerenciar links
        </DropdownMenuItem>}
        {canMove && (
          <DropdownMenuSub>
            <DropdownMenuSubTrigger disabled={locked} data-testid="triagem-mover-fase">Mover para outra fase</DropdownMenuSubTrigger>
            <DropdownMenuSubContent>
              {PHASES.filter((phase) => phase.id !== o.phase).map((phase) => (
                <DropdownMenuItem key={phase.id} data-testid={"triagem-mover-" + phase.id} onSelect={() => handlers.move(o, phase.id)}>
                  {phase.label}
                </DropdownMenuItem>
              ))}
            </DropdownMenuSubContent>
          </DropdownMenuSub>
        )}
        {access.archive && <>
          {(access.edit || canMove || access.docs) && <DropdownMenuSeparator />}
          <DropdownMenuItem disabled={locked} data-testid={archived ? "triagem-restaurar" : "triagem-arquivar"}
            onSelect={() => handlers.archive(o)}>
            {archived ? <ArchiveRestore size={15} className="mr-2" /> : <Archive size={15} className="mr-2" />}
            {archived ? "Restaurar" : "Arquivar"}
          </DropdownMenuItem>
        </>}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function LotSelector({ o, expanded, toggle, canSelect, selectionBusy, select }) {
  const lots = o.lots;
  const selected = o.selected_values.count;
  return (
    <div className="triagem-lots mt-2">
      <button type="button" data-testid="triagem-expandir-lotes" aria-expanded={expanded} onClick={toggle}
        className="flex w-full min-w-0 items-center gap-1.5 rounded-md px-2 py-2 text-left text-[13px] font-semibold hover:bg-accent">
        <Layers size={14} className="shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1">{selected} de {lots.length} {unitLabel(lots, lots.length === 1)} {lots.length === 1 ? "selecionado" : "selecionados"}</span>
        <ChevronDown size={14} className={cn("shrink-0 text-muted-foreground transition-transform", expanded && "rotate-180")} />
      </button>
      {expanded && (
        <div className="p-2 pt-0">
          <div className="max-h-56 space-y-1 overflow-y-auto">
            {lots.map((lot) => {
              const label = (lot.tipo === "lote" ? "Lote " : "Item ") + lot.numero + " — " + lot.descricao;
              return <div key={lot.id} className={cn("rounded px-0.5 py-0.5", !lot.selected && "text-muted-foreground")}>
                <CheckField checked={lot.selected} disabled={!canSelect || selectionBusy} aria-label={label}
                  testid={"triagem-selecionar-lote-" + lot.id} onCheckedChange={(checked) => select(o, [lot.id], checked === true)}>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px]" title={label}>{label}</span>
                    <span className="mt-0.5 block text-xs text-muted-foreground">{valueText(lot)}</span>
                  </span>
                </CheckField>
              </div>;
            })}
          </div>
          {canSelect && (
            <div className="mt-1 flex flex-wrap gap-1 border-t border-border pt-1">
              <Button type="button" size="sm" variant="ghost" className="h-7 px-1.5 text-xs" data-testid="triagem-selecionar-todos"
                disabled={selectionBusy || selected === lots.length} onClick={() => select(o, lots.map((lot) => lot.id), true)}>Selecionar todos</Button>
              <Button type="button" size="sm" variant="ghost" className="h-7 px-1.5 text-xs" data-testid="triagem-desmarcar-todos"
                disabled={selectionBusy || !selected} onClick={() => select(o, lots.map((lot) => lot.id), false)}>Desmarcar todos</Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function CardLinks({ o, access, handlers }) {
  const canLaunch = access.launch && o.phase === "lancamento" && !o.archived_at && !o.launch;
  return (
    <div className="triagem-card-links mt-2.5 grid items-center gap-y-1 border-t border-border pt-1.5" data-launch={canLaunch}>
      {Object.entries(DOC_ICONS).map(([category, [Icon, color]]) => {
        const count = o.documents.filter((doc) => doc.categoria === category).length;
        const text = CATEGORIES[category] + (count ? " (" + count + ")" : "");
        return (
          <button key={category} type="button" title={text} aria-label={text} data-testid={"triagem-doc-" + category}
            className={cn("triagem-icon relative", count && color)} onClick={() => handlers.open("documents", o.id, category)}>
            <Icon size={17} />
            {count > 1 && <span aria-hidden className="absolute -right-0.5 -top-1 rounded-full bg-card px-px text-[9px] font-bold">{count}</span>}
          </button>
        );
      })}
      {Object.entries(LINK_ICONS).map(([key, Icon]) => {
        const testid = "triagem-link-" + key.replace("_url", "");
        return o[key] ? (
          <a key={key} href={o[key]} target="_blank" rel="noopener noreferrer" className="triagem-icon text-brand"
            data-testid={testid} title={LINKS[key]} aria-label={LINKS[key]}><Icon size={17} /></a>
        ) : (
          <button key={key} type="button" className="triagem-icon" data-testid={testid}
            title={LINKS[key] + " · Sem link"} aria-label={LINKS[key] + " · Sem link"} disabled={!access.docs}
            onClick={() => handlers.open("link", o.id, key)}><Icon size={17} /></button>
        );
      })}
      <button type="button" className={cn("triagem-icon", access.edit && "text-brand")} title="Editar" aria-label="Editar"
        data-testid="triagem-card-editar" disabled={!access.edit} onClick={() => handlers.open("edit", o.id)}><Pencil size={17} /></button>
      {canLaunch && (
        <button type="button" className="triagem-icon text-[#16A34A]" title="Lançar no Vorcel" aria-label="Lançar no Vorcel"
          data-testid="triagem-card-lancar" onClick={() => handlers.openLaunch(o.id)}><Send size={17} /></button>
      )}
    </div>
  );
}

function CardIdentity({ o, portal, classification, actions }) {
  const name = portal?.nome || o.portal_nome;
  return (
    <>
      <div className="flex min-w-0 items-center gap-1.5">
        <PortalLogo portal={name} item={portal} size={21} color={portal?.cor || "#64748B"} compact />
        <span title={name} className="min-w-0 flex-1 truncate text-[13px] font-semibold">{name}</span>
        <ClassificationBadge classification={classification} />
        {actions}
      </div>
      {(o.data_disputa || o.hora) && (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-x-2 text-[13px] font-semibold">
          {o.data_disputa && <span className="inline-flex items-center gap-1"><CalendarDays size={13} className="text-muted-foreground" />{disputeDate(o.data_disputa)}</span>}
          {o.hora && <span className="inline-flex items-center gap-1" title="Horário de Brasília"><Clock3 size={13} className="text-muted-foreground" />{o.hora}</span>}
        </div>
      )}
    </>
  );
}

function CardText({ o }) {
  return (
    <>
      <span className="line-clamp-2 break-words text-[15px] font-semibold leading-snug" title={o.objeto}>{o.objeto}</span>
      <span className="mt-1 flex min-w-0 items-center gap-1 text-xs text-muted-foreground" title={o.orgao}>
        <Building2 size={13} className="shrink-0" /><span className="truncate text-foreground">{o.orgao}</span>
      </span>
      <span className="mt-1 flex min-w-0 flex-wrap justify-between gap-x-2 text-xs text-muted-foreground">
        {o.pregao && <span className="truncate" title={o.pregao}>{o.pregao}</span>}
        {o.external_id && <span className="truncate" title={o.external_id}>ID: {o.external_id}</span>}
      </span>
    </>
  );
}

const cardClass = "triagem-card-surface min-w-0 rounded-[12px] border border-border bg-card p-2.5 text-card-foreground";

export function CardOverlay({ o, portal, classification }) {
  return (
    <div className={cn(cardClass, "rotate-[0.5deg] border-brand shadow-lg")} aria-hidden>
      <CardIdentity o={o} portal={portal} classification={classification} />
      <div className="triagem-lots mt-2"><CardText o={o} /></div>
    </div>
  );
}

export const TriagemCard = memo(function TriagemCard({
  o, portal, classification, access, handlers, expanded, phaseBusy, selectionBusy,
}) {
  const dragEnabled = access.move && !o.archived_at && !phaseBusy;
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, isDragging } = useDraggable({ id: o.id, disabled: !dragEnabled });
  const lots = o.lots;
  const selected = lots.filter((lot) => lot.selected);
  const amount = lots.length ? summaryText(o.selected_values, selected.length ? selected : lots) : valueText(o);
  const [primaryAmount, partialAmount] = amount.split(" + ");
  const hasAmount = lots.length ? o.selected_values.known_cents != null : o.value_state === "informado";
  return (
    <article ref={setNodeRef} className={cn(cardClass, isDragging && "opacity-40")} data-testid="triagem-card" data-opportunity-id={o.id}>
      <CardIdentity o={o} portal={portal} classification={classification} actions={
        <div className="flex shrink-0 items-center">
          {access.move && !o.archived_at && <button ref={setActivatorNodeRef} type="button" className="triagem-icon touch-none cursor-grab active:cursor-grabbing"
            {...attributes} {...listeners} disabled={!dragEnabled} aria-label="Arrastar oportunidade" title="Arrastar oportunidade"
            data-testid="triagem-arrastar"><GripVertical size={15} /></button>}
          <CardActions o={o} access={access} handlers={handlers} locked={phaseBusy} />
        </div>
      } />
      <button type="button" className="mt-2 block w-full min-w-0 rounded text-left hover:text-brand"
        data-testid="triagem-card-detalhes" onClick={() => handlers.open("details", o.id)}><CardText o={o} /></button>
      {lots.length > 0 && (
        <LotSelector o={o} expanded={expanded} toggle={() => handlers.toggleLots(o.id)}
          canSelect={access.edit} selectionBusy={selectionBusy} select={handlers.select} />
      )}
      <p className={cn("mt-2 break-words text-xs font-medium", hasAmount ? "text-base font-bold text-green-700 dark:text-emerald-400" : "text-muted-foreground")}>
        {primaryAmount}{partialAmount && <span className="ml-1 inline-block text-xs font-normal text-muted-foreground">+ {partialAmount}</span>}
      </p>
      {(o.archived_at || o.launch) && (
        <p className={cn("mt-1 text-xs font-medium", o.launch ? "text-green-700 dark:text-emerald-400" : "text-muted-foreground")}>
          {o.launch ? "Lançada no Vorcel" : "Descartada"}
        </p>
      )}
      <CardLinks o={o} access={access} handlers={handlers} />
    </article>
  );
});
