"use client";

import { TopBar } from "@/components/TopBar";
import { JournalWorkspace } from "@/components/journal/JournalWorkspace";

export default function TradesJournalPage() {
  return (
    <div className="flex min-h-dvh flex-col">
      <TopBar />
      <main className="mx-auto w-full max-w-[1440px] flex-1 px-3 py-4 md:px-5 md:py-6">
        <JournalWorkspace />
      </main>
      <footer className="border-t border-slate-800/80 px-4 py-4 text-center text-[11px] text-slate-500">
        Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan &amp; risiko sepenuhnya milik pengguna.
      </footer>
    </div>
  );
}
