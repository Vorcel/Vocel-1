import { useEffect, useState } from "react";
import { Landmark } from "lucide-react";
import { fileUrl } from "@/lib/api";
import { cn } from "@/lib/utils";

export function PortalLogo({ portal, item, size, color, compact = false }) {
  const [broken, setBroken] = useState(false);
  const src = item?.logo && !broken ? fileUrl(item.logo) : null;
  useEffect(() => setBroken(false), [item?.logo]);
  return (
    <div
      className={cn("flex shrink-0 flex-col items-center justify-center overflow-hidden", compact ? "rounded bg-white/90" : "rounded-xl bg-white shadow-[0_2px_8px_-2px_rgba(15,23,42,0.18)] ring-1 ring-black/5")}
      style={{ width: size, height: size }}
      title={portal}
    >
      {src ? (
        <img src={src} alt={portal || "Portal"} onError={() => setBroken(true)}
          className={cn("h-full w-full object-contain", !compact && "p-1.5")} draggable={false} loading={compact ? "lazy" : undefined} />
      ) : (
        // Sem logo (ou imagem indisponível): ícone genérico + nome curto do portal.
        <>
          <Landmark size={Math.round(size * (compact ? 0.7 : 0.42))} style={{ color }} aria-hidden />
          {size >= 48 && portal && (
            <span className="mt-0.5 w-full truncate px-1 text-center text-[8.5px] font-semibold leading-tight text-slate-500">{portal}</span>
          )}
        </>
      )}
    </div>
  );
}
