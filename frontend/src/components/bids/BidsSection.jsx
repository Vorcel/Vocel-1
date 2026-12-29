import { useMemo, useState } from "react";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { FilterBar } from "@/components/bids/FilterBar";
import { AdvancedFilterSidebar } from "@/components/bids/AdvancedFilterSidebar";
import { BidsTable } from "@/components/bids/BidsTable";
import { BidFormModal } from "@/components/bids/BidFormModal";
import { usePropostaFlow } from "@/components/bids/PropostaFlow";
import { hasProposta } from "@/components/bids/PropostaIcon";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { useData } from "@/context/DataContext";
import { useAuth } from "@/context/AuthContext";
import { matchesDigits } from "@/lib/search";
import { toast } from "sonner";

const EMPTY_FILTERS = {
  objeto: "", pregao: "", uasg: "", data: { from: "", to: "" },
  portal: "", itens: "", modalidade: "", status: [], proposta: "all", favoritos: false,
};

export const BidsSection = ({ bidId } = {}) => {
  const { bids, deleteBid } = useData();
  const { can } = useAuth();
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [advOpen, setAdvOpen] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [hiddenIds, setHiddenIds] = useState([]);
  const [pendingDelete, setPendingDelete] = useState(null); // licitação aguardando confirmação
  // Proposta: fluxo compartilhado (upload / leitura / substituição) — o mesmo
  // usado pelo hub de documentos da Execução & Pós-Venda.
  const { abrirProposta, propostaModals } = usePropostaFlow();

  const setFilter = (k, v) => setFilters((f) => ({ ...f, [k]: v }));
  const clearFilters = () => setFilters(EMPTY_FILTERS);

  const activeAdvanced = useMemo(() => {
    let n = 0;
    if (filters.portal) n++;
    if (filters.itens) n++;
    if (filters.modalidade) n++;
    n += Array.isArray(filters.status) ? filters.status.length : filters.status ? 1 : 0;
    if (filters.proposta && filters.proposta !== "all") n++;
    if (filters.favoritos) n++;
    return n;
  }, [filters]);

  const filtered = useMemo(() => {
    return bids.filter((b) => {
      if (bidId && b.id !== bidId) return false;
      if (hiddenIds.includes(b.id)) return false;
      if (filters.objeto && !b.objeto?.toLowerCase().includes(filters.objeto.toLowerCase())) return false;
      // Pregão/UASG: só os dígitos dos dois lados (lib/search.js); Descrição segue textual.
      if (filters.pregao && !matchesDigits(b.pregao, filters.pregao)) return false;
      if (filters.uasg && !matchesDigits(b.uasg, filters.uasg)) return false;
      if (filters.data && (filters.data.from || filters.data.to)) {
        const d = b.data_disputa || "";
        if (!d) return false;
        if (filters.data.from && d < filters.data.from) return false;
        if (filters.data.to && d > filters.data.to) return false;
      }
      if (filters.portal && b.portal !== filters.portal) return false;
      if (filters.modalidade && b.modalidade !== filters.modalidade) return false;
      if (Array.isArray(filters.status) ? filters.status.length && !filters.status.includes(b.status) : filters.status && b.status !== filters.status) return false;
      if (filters.favoritos && !b.favorito) return false;
      // O filtro segue o MESMO critério do ícone "P" da tabela: existe documento
      // de proposta? Assim a listagem nunca discorda do que o ícone mostra —
      // inclusive nas licitações marcadas à mão no modelo antigo, antes do upload.
      if (filters.proposta === "sent" && !hasProposta(b)) return false;
      if (filters.proposta === "notsent" && hasProposta(b)) return false;
      if (filters.itens && !(b.itens_list || []).includes(filters.itens.trim())) return false;
      return true;
    });
  }, [bids, filters, hiddenIds, bidId]);

  const openNew = () => { setEditing(null); setModalOpen(true); };
  const openEdit = (bid) => { setEditing(bid); setModalOpen(true); };

  // Exclusão real (soft-delete otimista + undo de 7s). Chamada só após a
  // confirmação no modal — a lógica interna permanece inalterada.
  const performDelete = (bid) => {
    setHiddenIds((prev) => [...prev, bid.id]);
    const timeout = setTimeout(async () => {
      try {
        await deleteBid(bid.id);
      } finally {
        setHiddenIds((prev) => prev.filter((id) => id !== bid.id));
      }
    }, 7000);
    toast("Licitação removida", {
      description: bid.objeto,
      duration: 7000,
      action: {
        label: "Desfazer",
        onClick: () => {
          clearTimeout(timeout);
          setHiddenIds((prev) => prev.filter((id) => id !== bid.id));
          toast.success("Exclusão desfeita");
        },
      },
    });
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        {can("licitacoes.create") && (
          <Button onClick={openNew} data-testid="new-bid-button" className="shrink-0 bg-brand hover:bg-brand-hover">
            <Plus size={18} className="mr-1.5" /> Nova Licitação
          </Button>
        )}
        <div className="flex-1">
          <FilterBar filters={filters} setFilter={setFilter} onOpenAdvanced={() => setAdvOpen(true)} activeAdvanced={activeAdvanced} />
        </div>
      </div>

      <BidsTable bids={filtered} onEdit={openEdit} onDelete={setPendingDelete} onProposta={abrirProposta} />

      <AdvancedFilterSidebar open={advOpen} onOpenChange={setAdvOpen} filters={filters} setFilter={setFilter} onClear={clearFilters} />
      <BidFormModal open={modalOpen} onOpenChange={setModalOpen} editing={editing} />

      {propostaModals}

      <ConfirmDialog
        open={!!pendingDelete}
        onOpenChange={(o) => !o && setPendingDelete(null)}
        title="Excluir esta licitação?"
        description="Tem certeza que deseja excluir esta licitação? Esta ação não poderá ser desfeita."
        testid="bid-delete-dialog"
        onConfirm={() => { if (pendingDelete) performDelete(pendingDelete); setPendingDelete(null); }}
      />
    </div>
  );
};
