"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { formatCallTemplate, type JournalDirection } from "@/lib/journal";

interface CopyCallButtonProps {
  pair: string;
  direction: JournalDirection;
  entry_price: number | null;
  second_entry?: number | null;
  second_entry_filled?: boolean;
  sl_price: number | null;
  full_tp: number | null;
  exchange?: string;
  rawStrings?: {
    entry_price?: string;
    second_entry?: string;
    sl_price?: string;
    full_tp?: string;
  };
  size?: "xs" | "sm";
  label?: string;
  className?: string;
}

export function CopyCallButton({
  pair,
  direction,
  entry_price,
  second_entry,
  second_entry_filled,
  sl_price,
  full_tp,
  exchange = "Bybit",
  rawStrings,
  size = "xs",
  label = "Copy Call",
  className = "",
}: CopyCallButtonProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async (e: React.MouseEvent) => {
    e.stopPropagation();
    const text = formatCallTemplate(
      {
        pair,
        direction,
        entry_price,
        second_entry,
        second_entry_filled,
        sl_price,
        full_tp,
        exchange,
      },
      rawStrings
    );

    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Fallback silent if clipboard blocked
    }
  };

  const sizeCls =
    size === "sm"
      ? "px-2.5 py-1.5 text-xs gap-1.5"
      : "px-2 py-1 text-[11px] gap-1";

  return (
    <button
      type="button"
      onClick={handleCopy}
      title="Salin template call ke clipboard"
      className={`inline-flex shrink-0 items-center rounded-md border font-medium transition-colors ${sizeCls} ${
        copied
          ? "border-emerald-500/50 bg-emerald-500/20 text-emerald-200"
          : "border-slate-700 bg-slate-900/90 text-slate-200 hover:border-emerald-500/40 hover:bg-slate-800 hover:text-white"
      } ${className}`}
    >
      {copied ? (
        <>
          <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
          <span>Copied!</span>
        </>
      ) : (
        <>
          <Copy className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
          <span>{label}</span>
        </>
      )}
    </button>
  );
}
