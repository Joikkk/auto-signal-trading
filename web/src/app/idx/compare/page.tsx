import { Suspense } from "react";
import { TopBar } from "@/components/TopBar";
import { IdxCompareView } from "@/components/idx/IdxCompareView";

export const metadata = {
  title: "Compare Saham IDX | Auto-Signal",
  description:
    "Perbandingan multi-saham BEI (IDX): harga, volume, valuasi, aliran broker/asing, teknikal, risiko drawdown, aksi korporasi, dan berita.",
};

export default function IdxComparePage() {
  return (
    <div className="min-h-dvh bg-[#090d16] text-slate-100">
      <TopBar />
      <Suspense
        fallback={
          <div className="mx-auto max-w-7xl px-4 py-8 text-xs text-slate-400">
            Memuat perbandingan saham IDX...
          </div>
        }
      >
        <IdxCompareView />
      </Suspense>
    </div>
  );
}
