"""
Strict input validation & sanitization for the isolated IDX Sidecar Engine (`fzn0x/idx`).

All inputs coming from `/api/idx/*` or internal jobs are validated against strict
whitelists before reaching the `idx` CLI subprocess (no shell interpolation, ever).
"""
from __future__ import annotations

import re
from datetime import date

IDX_TICKER_RE = re.compile(r"^[A-Z]{4}$")
IDX_BROKER_CODE_RE = re.compile(r"^[A-Z]{2}$")
DATE_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FILTER_DSL_RE = re.compile(r"^[A-Za-z0-9_.,<>=!:\-\s]+$")

ALLOWED_HISTORY_TFS = frozenset({"5m", "15m", "1h", "1d", "1w"})
ALLOWED_PERIODS = frozenset({"1d", "1w", "1m", "3m"})
ALLOWED_TOPS = frozenset({1, 3, 5, 10})
ALLOWED_INVESTORS = frozenset({"all", "foreign", "domestic"})
ALLOWED_BOARDS = frozenset({"all", "regular", "cash", "negotiated"})
ALLOWED_SOURCES = frozenset({"auto", "ipot", "stockbit"})
ALLOWED_PROVIDERS = frozenset({"auto", "yahoo", "msn", "stockbit"})

ALLOWED_SCREEN_PRESETS = frozenset({
    "top-performers",
    "worst-performers",
    "high-dividend",
    "low-pe",
    "52w-high",
    "52w-low",
    "high-volume",
    "large-cap",
})

ALLOWED_BANDAR_PRESETS = frozenset({
    "big-accumulation",
    "accumulation",
    "distribution",
    "big-distribution",
    "quiet-accumulation",
    "quiet-distribution",
    "foreign-accumulation",
    "below-bandar",
})

ALLOWED_SCREEN_SORTS = frozenset({
    "pe", "pb", "ps", "peg", "div", "roe", "roa", "mcap", "vol", "price",
    "chg", "range", "ret1w", "ret1m", "ret3m", "ret6m", "retytd", "ret1y",
    "rev_g", "eps_g", "de", "opm", "npm",
})

ALLOWED_BANDAR_SORTS = frozenset({
    "acc", "net", "lots", "fnet", "fpct", "gain", "chg", "turnover", "conc", "price",
})


class IdxValidationError(ValueError):
    """Raised when an IDX sidecar query parameter fails strict whitelist validation."""


def validate_idx_ticker(raw: str | None) -> str:
    """Validates a single 4-letter IDX stock ticker (`^[A-Z]{4}$`). Strips optional `.JK`."""
    if raw is None:
        raise IdxValidationError("ticker wajib diisi (4 huruf kapital, mis. BBCA).")
    cleaned = str(raw).strip().upper()
    if cleaned.endswith(".JK"):
        cleaned = cleaned[:-3]
    if not IDX_TICKER_RE.fullmatch(cleaned):
        raise IdxValidationError(
            f"Kode emiten IDX tidak valid: '{raw}'. Harus tepat 4 huruf A-Z (contoh: BBCA, BBRI)."
        )
    return cleaned


def validate_idx_tickers(raw: str | list[str] | None, *, max_count: int = 10) -> list[str]:
    """Validates a comma/space separated list of IDX tickers (1..max_count)."""
    if raw is None:
        raise IdxValidationError("Daftar ticker wajib diisi.")
    parts = (
        [p for p in re.split(r"[\s,]+", raw.strip()) if p]
        if isinstance(raw, str)
        else [str(p).strip() for p in raw if str(p).strip()]
    )
    if not parts:
        raise IdxValidationError("Minimal 1 kode emiten IDX wajib diisi.")
    if len(parts) > max_count:
        raise IdxValidationError(f"Maksimal {max_count} emiten per permintaan.")
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        t = validate_idx_ticker(p)
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def validate_iso_date(raw: str | None, *, field: str = "date") -> str | None:
    """Validates an optional `YYYY-MM-DD` date string."""
    if raw is None or str(raw).strip() == "":
        return None
    s = str(raw).strip()
    if not DATE_ISO_RE.fullmatch(s):
        raise IdxValidationError(f"Format {field} tidak valid: '{s}'. Gunakan YYYY-MM-DD.")
    try:
        date.fromisoformat(s)
    except ValueError as exc:
        raise IdxValidationError(f"Tanggal {field} tidak valid: '{s}'.") from exc
    return s


def validate_date_range(
    from_date: str | None,
    to_date: str | None,
    *,
    max_days: int = 366,
) -> tuple[str | None, str | None]:
    """Validates an optional `[from_date, to_date]` range (`from <= to`, span <= `max_days`)."""
    d_from = validate_iso_date(from_date, field="from")
    d_to = validate_iso_date(to_date, field="to")
    if d_from and d_to:
        dt_from = date.fromisoformat(d_from)
        dt_to = date.fromisoformat(d_to)
        if dt_from > dt_to:
            raise IdxValidationError("Rentang tanggal tidak valid: 'from' harus <= 'to'.")
        if (dt_to - dt_from).days > max_days:
            raise IdxValidationError(f"Rentang tanggal melebihi batas maksimal {max_days} hari.")
    return d_from, d_to


def validate_limit(raw: int | str | None, *, default: int = 25, min_val: int = 1, max_val: int = 100) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise IdxValidationError(f"Parameter limit harus berupa angka ({min_val}..{max_val}).") from exc
    if val < min_val or val > max_val:
        raise IdxValidationError(f"Parameter limit harus di antara {min_val} dan {max_val}.")
    return val


def validate_choice(raw: str | None, allowed: frozenset[str], *, field: str, default: str) -> str:
    if raw is None or str(raw).strip() == "":
        return default
    val = str(raw).strip().lower()
    if val not in allowed:
        raise IdxValidationError(
            f"Nilai {field} tidak valid: '{raw}'. Pilihan: {', '.join(sorted(allowed))}."
        )
    return val


def validate_top(raw: int | str | None, *, default: int = 5) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise IdxValidationError("Parameter top harus 1, 3, 5, atau 10.") from exc
    if val not in ALLOWED_TOPS:
        raise IdxValidationError("Parameter top harus salah satu dari: 1, 3, 5, 10.")
    return val


def validate_filter_dsl(raw: str | None, *, max_len: int = 160) -> str | None:
    """Sanitizes `idx` screener/bandar filter expression (`pe<10,div>5,mcap>5T`)."""
    if raw is None or str(raw).strip() == "":
        return None
    s = str(raw).strip()
    if len(s) > max_len:
        raise IdxValidationError(f"Filter terlalu panjang (maksimal {max_len} karakter).")
    if not FILTER_DSL_RE.fullmatch(s):
        raise IdxValidationError("Filter mengandung karakter yang tidak diizinkan.")
    # Reject flag injection attempts (`--...`)
    if "--" in s or ";" in s or "|" in s or "`" in s or "$" in s:
        raise IdxValidationError("Filter mengandung pola karakter terlarang.")
    return s


def validate_broker_code(raw: str | None) -> str:
    """Validates a 2-letter IDX broker/exchange member code (`^[A-Z]{2}$`, e.g. YP, AK, BK, RX)."""
    if raw is None or str(raw).strip() == "":
        raise IdxValidationError("Kode broker wajib diisi (2 huruf kapital, mis. YP, AK, BK, RX).")
    cleaned = str(raw).strip().upper()
    if not IDX_BROKER_CODE_RE.fullmatch(cleaned):
        raise IdxValidationError(
            f"Kode broker IDX tidak valid: '{raw}'. Harus tepat 2 huruf A-Z (contoh: YP, AK, BK, RX)."
        )
    return cleaned


def validate_history_tf(raw: str | None) -> str:
    """Validates IDX chart timeframe (`5m`, `15m`, `1h`, `1d`, `1w` — no 4h/2h on IDX)."""
    val = str(raw or "1d").strip().lower()
    if val in ("1wk", "w", "w1"):
        val = "1w"
    elif val in ("d", "d1"):
        val = "1d"
    elif val in ("60m", "h1"):
        val = "1h"
    if val not in ALLOWED_HISTORY_TFS:
        raise IdxValidationError(
            f"Timeframe '{raw}' tidak didukung untuk saham IDX. Gunakan: {', '.join(sorted(ALLOWED_HISTORY_TFS))}."
        )
    return val

