import { Suspense } from "react";
import { TopBar } from "@/components/TopBar";
import { IdxBroksumView } from "@/components/idx/IdxBroksumView";

export default function IdxBroksumPage() {
  return (
    <div className="min-h-dvh bg-[#0b0f17] text-slate-100">
      <TopBar />
      <Suspense
        fallback={
          <div className="mx-auto max-w-7xl p-6 text-xs text-slate-400">
            Memuat halaman analisa Broksum IDX...
          </div>
        }
      >
        <IdxBroksumView />
      </Suspense>
    </div>
  );
}
