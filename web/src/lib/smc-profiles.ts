export const SMC_3PROFILE_IDS = [
  "PIVOT_50_BEP",
  "LUX_100_OFF",
  "LUX_50_BEP",
  "LUX_50_BEP_V4L",
  "LUX_50_RR3_OFF_V4L",
  "LUX_100_RR3_ON_V4L",
] as const;

export type Smc3ProfileId = (typeof SMC_3PROFILE_IDS)[number];

export interface SourceBadgeInfo {
  id: string;
  label: string;
  shortLabel: string;
  engineLabel?: string;
  className: string;
  isSmc3Profile: boolean;
  isV4L?: boolean;
}

export interface SmcProfileDescriptor {
  profileId: Smc3ProfileId;
  engine: "V1_Pivot" | "V2_LuxAlgo";
  slLabel: string;
  tpLabel: string;
  cancelLabel: string;
  isV4L: boolean;
}

export const SMC_PROFILE_DESCRIPTORS: Record<Smc3ProfileId, SmcProfileDescriptor> = {
  PIVOT_50_BEP: {
    profileId: "PIVOT_50_BEP",
    engine: "V1_Pivot",
    slLabel: "SL 0.5x ATR • BEP +1.5R",
    tpLabel: "TP 1:5",
    cancelLabel: "TTL 15 bar",
    isV4L: false,
  },
  LUX_100_OFF: {
    profileId: "LUX_100_OFF",
    engine: "V2_LuxAlgo",
    slLabel: "SL 1.0x ATR • BEP OFF",
    tpLabel: "TP 1:5",
    cancelLabel: "TTL 15 bar",
    isV4L: false,
  },
  LUX_50_BEP: {
    profileId: "LUX_50_BEP",
    engine: "V2_LuxAlgo",
    slLabel: "SL 0.5x ATR • BEP +1.5R",
    tpLabel: "TP 1:5",
    cancelLabel: "TTL 15 bar",
    isV4L: false,
  },
  LUX_50_BEP_V4L: {
    profileId: "LUX_50_BEP_V4L",
    engine: "V2_LuxAlgo",
    slLabel: "SL 0.5x ATR • BEP +1.5R",
    tpLabel: "TP 1:5",
    cancelLabel: "V4L Cond + Multi-Layer",
    isV4L: true,
  },
  LUX_50_RR3_OFF_V4L: {
    profileId: "LUX_50_RR3_OFF_V4L",
    engine: "V2_LuxAlgo",
    slLabel: "SL 0.5x ATR • BEP OFF",
    tpLabel: "TP 1:3",
    cancelLabel: "V4L Cond + Multi-Layer",
    isV4L: true,
  },
  LUX_100_RR3_ON_V4L: {
    profileId: "LUX_100_RR3_ON_V4L",
    engine: "V2_LuxAlgo",
    slLabel: "SL 1.0x ATR • BEP +1.5R",
    tpLabel: "TP 1:3",
    cancelLabel: "V4L Cond + Multi-Layer",
    isV4L: true,
  },
};

export function isSmc3ProfileVersion(version: string | null | undefined): version is Smc3ProfileId {
  return (
    version === "PIVOT_50_BEP" ||
    version === "LUX_100_OFF" ||
    version === "LUX_50_BEP" ||
    version === "LUX_50_BEP_V4L" ||
    version === "LUX_50_RR3_OFF_V4L" ||
    version === "LUX_100_RR3_ON_V4L"
  );
}

export function isSmcV4LVersion(version: string | null | undefined): boolean {
  return (
    version === "LUX_50_BEP_V4L" ||
    version === "LUX_50_RR3_OFF_V4L" ||
    version === "LUX_100_RR3_ON_V4L"
  );
}

export function getSourceModeBadge(
  strategyVersion: string | null | undefined,
  strategyType: string | null | undefined
): SourceBadgeInfo {
  const v = strategyVersion ?? "";
  if (v === "PIVOT_50_BEP") {
    return {
      id: "PIVOT_50_BEP",
      label: "PIVOT_50_BEP (V1 Pivot)",
      shortLabel: "PIVOT_50_BEP",
      engineLabel: "V1_Pivot",
      className: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      isSmc3Profile: true,
      isV4L: false,
    };
  }
  if (v === "LUX_100_OFF") {
    return {
      id: "LUX_100_OFF",
      label: "LUX_100_OFF (V2 LuxAlgo)",
      shortLabel: "LUX_100_OFF",
      engineLabel: "V2_LuxAlgo",
      className: "border-violet-500/40 bg-violet-500/15 text-violet-300",
      isSmc3Profile: true,
      isV4L: false,
    };
  }
  if (v === "LUX_50_BEP") {
    return {
      id: "LUX_50_BEP",
      label: "LUX_50_BEP (V2 LuxAlgo)",
      shortLabel: "LUX_50_BEP",
      engineLabel: "V2_LuxAlgo",
      className: "border-cyan-500/40 bg-cyan-500/15 text-cyan-300",
      isSmc3Profile: true,
      isV4L: false,
    };
  }
  if (v === "LUX_50_BEP_V4L") {
    return {
      id: "LUX_50_BEP_V4L",
      label: "LUX_50_BEP_V4L (V2 • V4L)",
      shortLabel: "LUX_50_BEP_V4L",
      engineLabel: "V2_LuxAlgo",
      className: "border-amber-500/50 bg-amber-500/15 text-amber-300",
      isSmc3Profile: true,
      isV4L: true,
    };
  }
  if (v === "LUX_50_RR3_OFF_V4L") {
    return {
      id: "LUX_50_RR3_OFF_V4L",
      label: "LUX_50_RR3_OFF_V4L (V2 • V4L)",
      shortLabel: "LUX_50_RR3_OFF_V4L",
      engineLabel: "V2_LuxAlgo",
      className: "border-fuchsia-500/45 bg-fuchsia-500/15 text-fuchsia-300",
      isSmc3Profile: true,
      isV4L: true,
    };
  }
  if (v === "LUX_100_RR3_ON_V4L") {
    return {
      id: "LUX_100_RR3_ON_V4L",
      label: "LUX_100_RR3_ON_V4L (V2 • V4L)",
      shortLabel: "LUX_100_RR3_ON_V4L",
      engineLabel: "V2_LuxAlgo",
      className: "border-sky-500/50 bg-sky-500/15 text-sky-300",
      isSmc3Profile: true,
      isV4L: true,
    };
  }
  if (v === "trend-0.1" || (strategyType ?? "").startsWith("trend_")) {
    return {
      id: "trend-0.1",
      label: `Trend (${v || "trend-0.1"})`,
      shortLabel: v || "trend-0.1",
      className: "border-indigo-500/40 bg-indigo-500/15 text-indigo-300",
      isSmc3Profile: false,
    };
  }
  if (v === "smc-ob-0.1" || strategyType === "smc_ob") {
    return {
      id: v || "smc-ob-0.1",
      label: `SMC OB (${v || "smc-ob-0.1"})`,
      shortLabel: v || "smc-ob-0.1",
      className: "border-teal-500/40 bg-teal-500/15 text-teal-300",
      isSmc3Profile: false,
    };
  }
  return {
    id: v || "legacy",
    label: v ? `Strategi Lama (${v})` : "Strategi Lama",
    shortLabel: v || "Legacy",
    className: "border-slate-700 bg-slate-800/80 text-slate-300",
    isSmc3Profile: false,
  };
}

export function formatSmcTtlCountdown(
  expiresAtIso: string | null | undefined,
  ltfMinutes: number,
  maxBars = 15
): string {
  if (!expiresAtIso) return "—";
  const expMs = Date.parse(expiresAtIso);
  if (!Number.isFinite(expMs)) return "—";
  const remMs = expMs - Date.now();
  if (remMs <= 0) return "TTL habis (0 bar)";
  const barMs = Math.max(1, ltfMinutes) * 60_000;
  const remBars = Math.min(maxBars, Math.ceil(remMs / barMs));
  const remMin = Math.ceil(remMs / 60_000);
  const h = Math.floor(remMin / 60);
  const m = remMin % 60;
  const dur = h > 0 ? `${h}j ${m}m` : `${m}m`;
  return `${remBars}/${maxBars} bar (${dur})`;
}
