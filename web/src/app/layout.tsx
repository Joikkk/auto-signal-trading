import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Auto-Signal Trading — Saham IDX & Kripto",
  description:
    "Sistem pemindaian pasar dan sinyal trading deterministik untuk Kripto Perpetual dan Saham IDX.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="id" className="dark">
      <body className="flex min-h-screen flex-col antialiased">
        <div className="flex-1">{children}</div>
        <footer className="border-t border-slate-800/80 bg-[#0b0f17] px-4 py-4 text-center text-xs text-slate-500">
          Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan &amp; risiko sepenuhnya milik pengguna.
        </footer>
      </body>
    </html>
  );
}
