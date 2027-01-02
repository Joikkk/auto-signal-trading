"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ClipboardPaste, ImagePlus, Trash2, Upload } from "lucide-react";

export interface PendingScreenshot {
  id: string;
  file: File;
  previewUrl: string;
  label: string;
}

interface ScreenshotUploaderProps {
  items: PendingScreenshot[];
  onChange: (next: PendingScreenshot[]) => void;
  defaultLabel?: "Before" | "After";
  listenPaste?: boolean;
  compact?: boolean;
}

const LABEL_OPTIONS = ["Before", "After", "Chart", "Execution"];

export function ScreenshotUploader({
  items,
  onChange,
  defaultLabel = "Before",
  listenPaste = true,
  compact = false,
}: ScreenshotUploaderProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const itemsRef = useRef(items);
  itemsRef.current = items;

  const [dragOver, setDragOver] = useState(false);
  const [pasteHint, setPasteHint] = useState<string | null>(null);

  const appendFiles = useCallback(
    (files: File[], source: "paste" | "drop" | "pick") => {
      const imageFiles = files.filter((f) => f.type.startsWith("image/"));
      if (imageFiles.length === 0) return;

      const added: PendingScreenshot[] = imageFiles.map((file, idx) => ({
        id: `${Date.now()}-${idx}-${Math.random().toString(36).slice(2, 8)}`,
        file,
        previewUrl: URL.createObjectURL(file),
        label: defaultLabel,
      }));

      onChange([...itemsRef.current, ...added]);

      if (source === "paste") {
        setPasteHint(`${added.length} screenshot ditempel dari clipboard`);
        window.setTimeout(() => setPasteHint(null), 2200);
      }
    },
    [defaultLabel, onChange]
  );

  useEffect(() => {
    if (!listenPaste) return;

    const handlePaste = (e: ClipboardEvent) => {
      const clip = e.clipboardData;
      if (!clip) return;
      const files: File[] = [];
      for (let i = 0; i < clip.items.length; i += 1) {
        const item = clip.items[i];
        if (item.kind === "file" && item.type.startsWith("image/")) {
          const f = item.getAsFile();
          if (f) files.push(f);
        }
      }
      if (files.length > 0) {
        appendFiles(files, "paste");
      }
    };

    window.addEventListener("paste", handlePaste);
    return () => window.removeEventListener("paste", handlePaste);
  }, [appendFiles, listenPaste]);

  const removeItem = (id: string) => {
    const target = items.find((i) => i.id === id);
    if (target) {
      URL.revokeObjectURL(target.previewUrl);
    }
    onChange(items.filter((i) => i.id !== id));
  };

  const updateLabel = (id: string, label: string) => {
    onChange(items.map((i) => (i.id === id ? { ...i, label } : i)));
  };

  return (
    <div className="space-y-2.5">
      <div
        role="button"
        tabIndex={0}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          appendFiles(Array.from(e.dataTransfer.files), "drop");
        }}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed text-center transition-colors ${
          compact ? "px-3 py-4" : "px-4 py-6"
        } ${
          dragOver
            ? "border-emerald-400 bg-emerald-500/10 text-emerald-200"
            : "border-slate-700 bg-slate-950/60 text-slate-400 hover:border-slate-500 hover:bg-slate-900/70"
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          accept="image/*"
          multiple
          className="hidden"
          onChange={(e) => {
            if (e.target.files) {
              appendFiles(Array.from(e.target.files), "pick");
              e.target.value = "";
            }
          }}
        />
        <div className="flex items-center gap-2 text-slate-200">
          <ClipboardPaste className="h-4 w-4 text-emerald-400" aria-hidden="true" />
          <span className="text-xs font-medium">
            Tekan <kbd className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-emerald-300">Ctrl+V</kbd> /{" "}
            <kbd className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-emerald-300">Cmd+V</kbd> untuk paste screenshot
          </span>
        </div>
        <p className="mt-1 flex items-center gap-1.5 text-[11px] text-slate-400">
          <Upload className="h-3 w-3" aria-hidden="true" />
          atau drag &amp; drop / klik untuk pilih banyak file gambar (PNG, JPG, WebP)
        </p>
        {pasteHint && (
          <span className="mt-2 inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] text-emerald-300">
            <ImagePlus className="h-3 w-3" aria-hidden="true" />
            {pasteHint}
          </span>
        )}
      </div>

      {items.length > 0 && (
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
          {items.map((item) => (
            <div
              key={item.id}
              className="group relative overflow-hidden rounded-lg border border-slate-800 bg-slate-950"
            >
              <div className="aspect-video w-full overflow-hidden bg-slate-900">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={item.previewUrl}
                  alt={item.label}
                  className="h-full w-full object-cover"
                />
              </div>
              <div className="flex items-center justify-between gap-1.5 px-2 py-1.5">
                <select
                  value={item.label}
                  onChange={(e) => updateLabel(item.id, e.target.value)}
                  className="min-w-0 flex-1 rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[11px] text-slate-200 focus:border-emerald-500 focus:outline-none"
                >
                  {LABEL_OPTIONS.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={() => removeItem(item.id)}
                  title="Hapus screenshot"
                  className="rounded p-1 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
