import { Header } from "@/components/layout/Header";
import { BidsSection } from "@/components/bids/BidsSection";
import { Link, useSearchParams } from "react-router-dom";

export default function AllBids() {
  const [params] = useSearchParams();
  const bidId = params.get("licitacao");
  return (
    <>
      <Header title="Todas as Licitações" subtitle="Banco de dados completo de processos" />
      <main className="p-6">
        {bidId && <Link to="/licitacoes" data-testid="bids-show-all" className="mb-3 inline-block text-sm font-medium underline">
          Ver todas as licitações
        </Link>}
        <BidsSection bidId={bidId} />
      </main>
    </>
  );
}
