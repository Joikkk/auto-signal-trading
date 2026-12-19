import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Auto-Signal Trading — Saham IDX & Kripto",
  description:
    "Sistem pemindaian pasar dan sinyal trading deterministik untuk Kripto Perpetual dan Saham IDX.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#0b0f17",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="id" className="dark">
      <body className="flex min-h-dvh flex-col antialiased">
        <div className="flex-1">{children}</div>
        <footer className="border-t border-slate-800/80 bg-[#0b0f17] px-4 pt-4 pb-[calc(4.75rem+env(safe-area-inset-bottom,0px))] text-center text-[11px] leading-relaxed text-slate-500 md:py-4 md:text-xs">
          Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan &amp; risiko sepenuhnya milik pengguna.
        </footer>
      </body>
    </html>
  );
}
