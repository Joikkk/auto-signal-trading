from __future__ import annotations

import html as html_lib
import logging
import os
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Callable
from zoneinfo import ZoneInfo

import httpx

from engine.evaluation.validity import add_idx_trading_days

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")

# Audited from `fzn0x/idx` (`data/brokers.csv`, `docs/stockbit.md`, `tests/fixtures/ipot/topbroker_*.html`,
# and `tests/fixtures/stockbit/marketdetectors_*.json`).
PRIMARY_FOREIGN_BROKERS: tuple[str, ...] = ("AK", "BK")
CONFIRMED_INSTITUTIONAL_FOREIGN_EXTRA: tuple[tuple[str, str], ...] = (
    ("KZ", "CLSA Sekuritas Indonesia"),
    ("RX", "Macquarie Sekuritas Indonesia"),
    ("ZP", "Maybank Sekuritas Indonesia"),
    ("YU", "CGS International Sekuritas Indonesia"),
    ("DP", "DBS Vickers Sekuritas Indonesia"),
    ("FS", "Yuanta Sekuritas Indonesia"),
    ("AI", "Kay Hian Sekuritas"),
)
STOCKBIT_ONLY_FOREIGN_MANUAL_VERIFY: tuple[str, ...] = (
    "HD", "CP", "DR", "BQ", "AH", "XA", "TP", "DU", "GI", "RB", "GW",
)
DEFAULT_DIGEST_FOREIGN_BROKERS: tuple[str, ...] = ("AK", "BK", "KZ", "RX", "ZP", "YU")


def get_configured_digest_foreign_brokers() -> tuple[str, ...]:
    raw = os.getenv("IDX_DIGEST_FOREIGN_BROKERS", "").strip()
    if not raw:
        return DEFAULT_DIGEST_FOREIGN_BROKERS
    codes = [c.strip().upper() for c in raw.split(",") if c.strip().isalpha() and len(c.strip()) == 2]
    return tuple(dict.fromkeys(codes)) if codes else DEFAULT_DIGEST_FOREIGN_BROKERS


def _fmt_idr_compact(val: float | None) -> str:
    if val is None:
        return "—"
    sign = "-" if val < 0 else ""
    av = abs(float(val))
    if av >= 1e12:
        return f"{sign}Rp {av / 1e12:.2f} T"
    if av >= 1e9:
        return f"{sign}Rp {av / 1e9:.2f} M"
    if av >= 1e6:
        return f"{sign}Rp {av / 1e6:.1f} Jt"
    return f"{sign}Rp {round(av):,}".replace(",", ".")


def _fmt_price_idr(val: float | None) -> str:
    if val is None or val <= 0:
        return "—"
    return f"Rp {round(float(val)):,}".replace(",", ".")


def _fmt_lots(val: float | None) -> str:
    if val is None:
        return "—"
    av = abs(float(val))
    sign = "-" if val < 0 else ""
    if av >= 1e6:
        return f"{sign}{av / 1e6:.2f} Jt"
    if av >= 1e3:
        return f"{sign}{av / 1e3:.1f} Rb"
    return f"{sign}{round(av):,}".replace(",", ".")


def collect_idx_foreign_accumulation_from_snapshots(
    snapshots: list[dict[str, Any]],
    *,
    target_brokers: tuple[str, ...] | None = None,
    primary_brokers: tuple[str, ...] = PRIMARY_FOREIGN_BROKERS,
    max_items: int = 20,
) -> list[dict[str, Any]]:
    """
    Collects IDX stocks showing net accumulation by target foreign brokers (`AK`, `BK`, plus
    configured institutional foreign brokers) from cached `broksum` snapshots.
    1 ticker = 1 row, prioritizing `AK`/`BK` accumulation first, then highest net buy value.
    """
    targets = set(b.upper() for b in (target_brokers or get_configured_digest_foreign_brokers()))
    primaries = set(b.upper() for b in primary_brokers)
    by_ticker: dict[str, dict[str, Any]] = {}

    for rec in snapshots:
        if not isinstance(rec, dict) or rec.get("mode") in ("broker", "brokers"):
            continue
        ticker = str(rec.get("ticker") or "").strip().upper().replace(".JK", "")
        brok = rec.get("broksum")
        if not ticker or len(ticker) != 4 or not isinstance(brok, dict):
            continue

        # Prefer newest snapshot per ticker
        as_of = str(rec.get("as_of") or "")
        prev = by_ticker.get(ticker)
        if prev and str(prev.get("as_of") or "") >= as_of:
            continue

        brokers_net = brok.get("brokers_net") or []
        if not brokers_net:
            # Fallback build net map from raw buyers/sellers lists
            tmp: dict[str, dict[str, float]] = {}
            for b in brok.get("buyers") or []:
                c = str(b.get("code") or "").upper()
                if not c:
                    continue
                slot = tmp.setdefault(c, {"b_val": 0.0, "s_val": 0.0, "b_lot": 0.0, "s_lot": 0.0})
                slot["b_val"] += float(b.get("value") or 0.0)
                slot["b_lot"] += float(b.get("lots") or 0.0)
            for s in brok.get("sellers") or []:
                c = str(s.get("code") or "").upper()
                if not c:
                    continue
                slot = tmp.setdefault(c, {"b_val": 0.0, "s_val": 0.0, "b_lot": 0.0, "s_lot": 0.0})
                slot["s_val"] += float(s.get("value") or 0.0)
                slot["s_lot"] += float(s.get("lots") or 0.0)
            brokers_net = [
                {
                    "code": c,
                    "buy_value": v["b_val"],
                    "sell_value": v["s_val"],
                    "net_value": v["b_val"] - v["s_val"],
                    "net_lots": v["b_lot"] - v["s_lot"],
                }
                for c, v in tmp.items()
            ]

        accum_brokers: list[dict[str, Any]] = []
        primary_net_val = 0.0
        target_net_val = 0.0
        target_net_lots = 0.0
        for row in brokers_net:
            code = str(row.get("code") or "").upper()
            if code not in targets:
                continue
            net_v = float(row.get("net_value") or (float(row.get("buy_value") or 0.0) - float(row.get("sell_value") or 0.0)))
            net_l = float(row.get("net_lots") or (float(row.get("buy_lots") or 0.0) - float(row.get("sell_lots") or 0.0)))
            if net_v <= 0:
                continue
            target_net_val += net_v
            target_net_lots += net_l
            if code in primaries:
                primary_net_val += net_v
            accum_brokers.append(
                {
                    "code": code,
                    "is_primary": code in primaries,
                    "net_value": round(net_v, 2),
                    "net_lots": round(net_l, 2),
                }
            )

        if not accum_brokers or target_net_val <= 0:
            continue

        accum_brokers.sort(key=lambda x: (not x["is_primary"], -float(x["net_value"])))
        quote = rec.get("quote") if isinstance(rec.get("quote"), dict) else {}
        acc = rec.get("accumulation_score") if isinstance(rec.get("accumulation_score"), dict) else {}

        by_ticker[ticker] = {
            "ticker": ticker,
            "name": quote.get("name") or brok.get("name") or ticker,
            "price": quote.get("price") or brok.get("average_price"),
            "change_pct": quote.get("change_pct"),
            "as_of": as_of,
            "session_from": brok.get("from"),
            "session_to": brok.get("to"),
            "source_provider": rec.get("source_provider") or "idx-sidecar",
            "has_primary": primary_net_val > 0,
            "primary_net_value": round(primary_net_val, 2),
            "target_net_value": round(target_net_val, 2),
            "target_net_lots": round(target_net_lots, 2),
            "foreign_net_value": brok.get("foreign_net_value"),
            "bandar_signal": acc.get("signal"),
            "accum_brokers": accum_brokers,
            "ta": None,
        }

    ranked = sorted(
        by_ticker.values(),
        key=lambda x: (not x["has_primary"], -float(x["primary_net_value"]), -float(x["target_net_value"])),
    )
    return ranked[: max(1, int(max_items))]


def enrich_idx_ticker_with_ob_choch(
    ticker: str,
    *,
    htf_df: Any | None = None,
    ltf_df: Any | None = None,
    ohlcv_loader: Callable[[str], tuple[Any | None, Any | None]] | None = None,
) -> dict[str, Any]:
    """
    Read-only TA enrichment reusing `evaluate_ob_radar_group` (`D1` HTF <-> `1H` LTF, valid IDX
    timeframes without 4H). Never mutates DB, never creates Crypto calls, never alters `strategy_version`.
    """
    from engine.strategies.ob_radar import evaluate_ob_radar_group

    sym = ticker.strip().upper().replace(".JK", "")
    if htf_df is None or ltf_df is None:
        if ohlcv_loader is not None:
            htf_df, ltf_df = ohlcv_loader(sym)
        else:
            htf_df, ltf_df = _load_idx_d1_h1_dataframes(sym)

    if htf_df is None or ltf_df is None or len(htf_df) < 30 or len(ltf_df) < 20:
        return {
            "ob_hit": False,
            "ob_status_label": "Data TA belum tersedia",
            "ob_tf": "D1",
            "ob_direction": None,
            "ob_score": 0,
            "ob_low": None,
            "ob_high": None,
            "reaction_state": "NONE",
            "choch_label": "Belum / Menunggu",
            "choch_score": 0,
            "trend_label": "—",
            "adx": None,
        }

    try:
        items = evaluate_ob_radar_group(
            symbol=f"{sym}.JK",
            tf_group="D1",
            htf_df=htf_df,
            ltf_df=ltf_df,
        )
    except Exception as exc:
        logger.warning("Read-only IDX OB/CHoCH enrichment failed for %s: %r", sym, exc)
        items = []

    if not items:
        last_close = float(htf_df["close"].iloc[-1]) if len(htf_df) else None
        return {
            "ob_hit": False,
            "ob_status_label": "Belum Hit OB",
            "ob_tf": "D1",
            "ob_direction": None,
            "ob_score": 0,
            "ob_low": None,
            "ob_high": None,
            "reaction_state": "NONE",
            "choch_label": "Belum / Menunggu",
            "choch_score": 0,
            "trend_label": "—",
            "adx": None,
            "last_price": last_close,
        }

    # Pick highest-priority active OB item (BOUNCE_WITH_CHOCH > BOUNCE > IN_RANGE > BROKEN, then OB score)
    rank_map = {"BOUNCE_WITH_CHOCH": 0, "BOUNCE": 1, "IN_RANGE": 2, "BROKEN": 3}
    best = sorted(
        items,
        key=lambda it: (rank_map.get(it.reaction_state, 9), -int(it.ob_score)),
    )[0]

    choch_score = int(getattr(best, "choch_score", 0) or 0)
    if best.reaction_state == "BOUNCE_WITH_CHOCH":
        choch_label = f"CHoCH {max(1, choch_score)}/2 (BOUNCE_WITH_CHOCH)"
    elif best.reaction_state == "BOUNCE":
        choch_label = "Bounce — Menunggu CHoCH (0/2)"
    elif best.reaction_state == "BROKEN":
        choch_label = "OB Broken / Invalidasi"
    else:
        choch_label = "Belum / Menunggu (0/2)"

    ob_hit = best.reaction_state in ("IN_RANGE", "BOUNCE", "BOUNCE_WITH_CHOCH")
    if ob_hit:
        ob_status_label = f"Hit OB ({best.ob_score}/3 • {best.reaction_state})"
    else:
        ob_status_label = f"OB Broken ({best.ob_score}/3)"

    return {
        "ob_hit": ob_hit,
        "ob_status_label": ob_status_label,
        "ob_tf": best.tf_group,
        "ob_direction": best.direction,
        "ob_score": int(best.ob_score),
        "ob_low": round(float(best.ob_low), 2),
        "ob_high": round(float(best.ob_high), 2),
        "reaction_state": best.reaction_state,
        "choch_label": choch_label,
        "choch_score": choch_score,
        "trend_label": best.trend_label,
        "adx": round(float(best.adx), 1) if best.adx is not None else None,
        "last_price": round(float(best.last_price), 2),
    }


def _load_idx_d1_h1_dataframes(ticker: str) -> tuple[Any | None, Any | None]:
    """Fetches read-only IDX D1 + 1H OHLCV via yfinance for email digest enrichment."""
    try:
        import pandas as pd
        import yfinance as yf

        sym = f"{ticker.strip().upper().replace('.JK', '')}.JK"
        t = yf.Ticker(sym)
        df_1d = t.history(period="1y", interval="1d", auto_adjust=False)
        df_1h = t.history(period="60d", interval="60m", auto_adjust=False)
        for df in (df_1d, df_1h):
            if df is not None and not df.empty:
                df.columns = [str(c).lower() for c in df.columns]
        if df_1d is None or df_1d.empty or df_1h is None or df_1h.empty:
            return None, None
        req_cols = ["open", "high", "low", "close", "volume"]
        if not all(c in df_1d.columns for c in req_cols) or not all(c in df_1h.columns for c in req_cols):
            return None, None
        return df_1d[req_cols].dropna(), df_1h[req_cols].dropna()
    except Exception as exc:
        logger.debug("yfinance IDX D1/1H load failed for %s: %r", ticker, exc)
        return None, None


def build_idx_foreign_ob_digest_html(
    *,
    items: list[dict[str, Any]],
    next_trading_date: str,
    app_base_url: str,
    target_brokers: tuple[str, ...] | None = None,
    ihsg_note: str = "Data Broksum & TA EOD BEI (Read-Only)",
) -> tuple[str, str]:
    """
    Redesigned Daily IDX Email Digest focusing on Foreign Broker Accumulation (`AK`/`BK` +
    institutional foreign brokers) with inline Order Block & CHoCH status next to each stock.
    Returns `(subject, html_body)`.
    """
    brokers_used = target_brokers or get_configured_digest_foreign_brokers()
    primary_hits = sum(1 for it in items if it.get("has_primary"))
    ob_hits = sum(1 for it in items if (it.get("ta") or {}).get("ob_hit"))
    subject = (
        f"[IDX Digest Asing + OB/CHoCH] {len(items)} Saham Akumulasi Asing "
        f"(AK/BK: {primary_hits}, Hit OB: {ob_hits}) — {next_trading_date}"
    )

    broksum_url = f"{app_base_url.rstrip('/')}/idx/broksum?mode=brokers&investor=foreign"
    rows_html: list[str] = []

    if not items:
        rows_html.append(
            "<tr><td colspan='4' style='padding:14px;color:#94a3b8;text-align:center;'>"
            "Belum ada emiten IDX dengan akumulasi bersih broker asing target pada snapshot terbaru."
            "</td></tr>"
        )
    else:
        for it in items:
            ticker = html_lib.escape(str(it.get("ticker") or "IDX"))
            name = html_lib.escape(str(it.get("name") or ""))
            ta = it.get("ta") or {}
            px = it.get("price") or ta.get("last_price")
            chart_url = f"{app_base_url.rstrip('/')}/chart/{ticker}?market=idx"
            brok_link = f"{app_base_url.rstrip('/')}/idx/broksum?mode=ticker&ticker={ticker}"

            # Broker badges (highlight AK & BK)
            broker_badges = []
            for b in (it.get("accum_brokers") or [])[:4]:
                code = html_lib.escape(str(b.get("code") or ""))
                val_txt = _fmt_idr_compact(b.get("net_value"))
                if b.get("is_primary"):
                    broker_badges.append(
                        f"<span style='display:inline-block;margin:0 4px 4px 0;padding:2px 6px;border-radius:4px;"
                        f"background:#064e3b;border:1px solid #10b981;color:#a7f3d0;font-weight:bold;font-size:11px;'>"
                        f"{code} +{val_txt}</span>"
                    )
                else:
                    broker_badges.append(
                        f"<span style='display:inline-block;margin:0 4px 4px 0;padding:2px 6px;border-radius:4px;"
                        f"background:#0c4a6e;border:1px solid #38bdf8;color:#bae6fd;font-size:11px;'>"
                        f"{code} +{val_txt}</span>"
                    )

            ob_hit = bool(ta.get("ob_hit"))
            ob_status = html_lib.escape(str(ta.get("ob_status_label") or "Belum Hit OB"))
            ob_dir = html_lib.escape(str(ta.get("ob_direction") or ""))
            ob_tf = html_lib.escape(str(ta.get("ob_tf") or "D1"))
            ob_low = ta.get("ob_low")
            ob_high = ta.get("ob_high")
            if ob_low is not None and ob_high is not None:
                ob_zone = f"{ob_tf} {ob_dir} • {_fmt_price_idr(ob_low)} – {_fmt_price_idr(ob_high)}"
            else:
                ob_zone = "Belum menyentuh zona OB aktif"

            ob_badge_style = (
                "background:#064e3b;color:#6ee7b7;border:1px solid #10b981;"
                if ob_hit
                else "background:#1e293b;color:#94a3b8;border:1px solid #334155;"
            )

            choch_label = html_lib.escape(str(ta.get("choch_label") or "Belum / Menunggu"))
            choch_score = int(ta.get("choch_score") or 0)
            choch_style = (
                "color:#34d399;font-weight:bold;"
                if choch_score >= 1 or "BOUNCE_WITH_CHOCH" in choch_label
                else "color:#fbbf24;"
                if "Bounce" in choch_label
                else "color:#94a3b8;"
            )
            trend_lbl = html_lib.escape(str(ta.get("trend_label") or "—"))
            adx_val = ta.get("adx")
            adx_txt = f" • ADX {adx_val}" if adx_val is not None else ""

            rows_html.append(
                f"<tr style='border-bottom:1px solid #1e293b;vertical-align:top;'>"
                f"<td style='padding:10px 8px;'>"
                f"<div style='font-weight:bold;font-size:14px;color:#f8fafc;'>{ticker}</div>"
                f"<div style='font-size:11px;color:#94a3b8;'>{name}</div>"
                f"<div style='margin-top:4px;font-family:monospace;font-size:12px;color:#38bdf8;'>{_fmt_price_idr(px)}</div>"
                f"<div style='margin-top:4px;font-size:11px;'>"
                f"<a href='{chart_url}' style='color:#38bdf8;text-decoration:none;'>Chart</a> · "
                f"<a href='{brok_link}' style='color:#34d399;text-decoration:none;'>Broksum</a>"
                f"</div>"
                f"</td>"
                f"<td style='padding:10px 8px;'>"
                f"<div>{''.join(broker_badges)}</div>"
                f"<div style='margin-top:2px;font-family:monospace;font-size:11px;color:#cbd5e1;'>"
                f"Total Target: <strong style='color:#34d399;'>+{_fmt_idr_compact(it.get('target_net_value'))}</strong> "
                f"({_fmt_lots(it.get('target_net_lots'))} lot)"
                f"</div>"
                f"</td>"
                f"<td style='padding:10px 8px;'>"
                f"<span style='display:inline-block;padding:2px 7px;border-radius:4px;font-size:11px;font-weight:bold;{ob_badge_style}'>"
                f"{ob_status}</span>"
                f"<div style='margin-top:4px;font-size:11px;color:#cbd5e1;font-family:monospace;'>{ob_zone}</div>"
                f"</td>"
                f"<td style='padding:10px 8px;'>"
                f"<div style='font-size:12px;{choch_style}'>{choch_label}</div>"
                f"<div style='margin-top:4px;font-size:11px;color:#94a3b8;'>Trend: <strong style='color:#e2e8f0;'>{trend_lbl}</strong>{adx_txt}</div>"
                f"</td>"
                f"</tr>"
            )

    extra_list_str = ", ".join(f"<strong>{c}</strong> ({n})" for c, n in CONFIRMED_INSTITUTIONAL_FOREIGN_EXTRA)
    manual_verify_str = ", ".join(STOCKBIT_ONLY_FOREIGN_MANUAL_VERIFY)

    html = f"""
    <html>
      <body style="margin:0;padding:16px;background:#0b0f17;color:#e2e8f0;font-family:Arial,sans-serif;">
        <div style="max-width:860px;margin:0 auto;background:#121826;border:1px solid #1e293b;border-radius:12px;padding:20px;">
          <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.06em;color:#38bdf8;font-weight:bold;">
            IDX Daily Digest • Akumulasi Asing &amp; Struktur OB/CHoCH
          </div>
          <h2 style="margin:6px 0 6px 0;color:#f8fafc;">Pantauan Akumulasi Asing BEI — {html_lib.escape(next_trading_date)}</h2>
          <p style="margin:0 0 14px 0;font-size:13px;color:#94a3b8;">
            {html_lib.escape(ihsg_note)} • Broker target: <strong style="color:#e2e8f0;">{', '.join(brokers_used)}</strong>
            • Total <strong>{len(items)}</strong> saham (AK/BK: <strong>{primary_hits}</strong>, Hit OB: <strong>{ob_hits}</strong>).
            <a href="{broksum_url}" style="color:#38bdf8;">Buka Leaderboard Broker Asing →</a>
          </p>

          <table style="width:100%;border-collapse:collapse;font-size:12px;text-align:left;">
            <thead>
              <tr style="border-bottom:1px solid #334155;color:#94a3b8;font-size:11px;text-transform:uppercase;">
                <th style="padding:8px;">Emiten</th>
                <th style="padding:8px;">Akumulasi Broker Asing</th>
                <th style="padding:8px;">Status &amp; Zona OB (D1)</th>
                <th style="padding:8px;">Status CHoCH (D1↔1H) &amp; Tren</th>
              </tr>
            </thead>
            <tbody>{''.join(rows_html)}</tbody>
          </table>

          <div style="margin-top:18px;padding:12px;background:#0f172a;border:1px solid #1e293b;border-radius:8px;font-size:11px;color:#94a3b8;line-height:1.5;">
            <div style="color:#cbd5e1;font-weight:bold;margin-bottom:4px;">Referensi Broker Asing (Audit Repo fzn0x/idx):</div>
            <div>• <strong>Prioritas Utama:</strong> <strong>AK</strong> (UBS Sekuritas) &amp; <strong>BK</strong> (J.P. Morgan Sekuritas) — terkonfirmasi Asing di Stockbit &amp; IPOT.</div>
            <div>• <strong>Institusi Asing Tambahan (Terkonfirmasi Stockbit &amp; IPOT):</strong> {extra_list_str}.</div>
            <div>• <strong>Asing di Stockbit saja (perlu verifikasi manual bila ingin dimasukkan):</strong> {manual_verify_str}.</div>
          </div>

          <p style="margin-top:18px;padding-top:12px;border-top:1px solid #1e293b;font-size:11px;color:#64748b;">
            Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan &amp; risiko sepenuhnya milik pengguna.
          </p>
        </div>
      </body>
    </html>
    """
    return subject, html


def build_idx_next_day_email_html(
    *,
    signals: list[dict[str, Any]],
    next_trading_date: str,
    app_base_url: str,
    ihsg_note: str = "Data EOD BEI",
) -> tuple[str, str]:
    """
    Legacy HTML builder kept for backwards compatibility with existing callers/tests.
    Returns `(subject, html_body)`.
    """
    subject = f"[IDX Next-Day Buy Plan] Top {len(signals)} Saham Siap Pantau — {next_trading_date}"

    def _render_rows(items: list[dict[str, Any]]) -> str:
        if not items:
            return "<tr><td colspan='7' style='padding:10px;color:#94a3b8;'>Tidak ada setup lolos filter ketat.</td></tr>"
        out = []
        for s in items:
            asset = s.get("assets") or {}
            code = asset.get("base_code") or s.get("symbol") or "IDX"
            e_min = s.get("entry_min")
            e_max = s.get("entry_max")
            sl = s.get("stop_loss")
            tp1 = s.get("tp1")
            tp2 = s.get("tp2")
            tp3 = s.get("tp3")
            missed = round(float(e_max) + 0.45 * (float(tp1) - float(e_max)), 1)
            checks = (s.get("rule_breakdown") or {}).get("checks") or []
            reason = next((c["label"] for c in checks if c.get("passed")), "Setup teknikal valid")
            link = f"{app_base_url.rstrip('/')}/signal/{s['id']}"
            out.append(
                f"<tr style='border-bottom:1px solid #1e293b;'>"
                f"<td style='padding:8px;font-weight:bold;color:#f8fafc;'>{code}</td>"
                f"<td style='padding:8px;color:#34d399;'>Skor {round(float(s['confidence_score']))}/100<br>"
                f"<span style='font-size:11px;color:#94a3b8;'>T:{round(float(s['tech_score']))} / F:{round(float(s['context_score']))}</span></td>"
                f"<td style='padding:8px;color:#38bdf8;'>{e_min} – {e_max}</td>"
                f"<td style='padding:8px;color:#fb7185;'>{sl}</td>"
                f"<td style='padding:8px;color:#34d399;'>{tp1} / {tp2} / {tp3}</td>"
                f"<td style='padding:8px;color:#fbbf24;font-size:12px;'>&gt;{missed} atau &lt;{sl}</td>"
                f"<td style='padding:8px;font-size:12px;color:#cbd5e1;'>{reason}<br>"
                f"<a href='{link}' style='color:#34d399;text-decoration:none;'>Buka Chart →</a></td>"
                f"</tr>"
            )
        return "".join(out)

    swing_items = [s for s in signals if s.get("strategy_type") == "swing"]
    breakout_items = [s for s in signals if s.get("strategy_type") == "breakout"]
    plan_url = f"{app_base_url.rstrip('/')}/idx-plan"

    html = f"""
    <html>
      <body style="margin:0;padding:16px;background:#0b0f17;color:#e2e8f0;font-family:Arial,sans-serif;">
        <div style="max-width:780px;margin:0 auto;background:#121826;border:1px solid #1e293b;border-radius:12px;padding:20px;">
          <h2 style="margin:0 0 6px 0;color:#f8fafc;">IDX Next-Day Buy Plan — {next_trading_date}</h2>
          <p style="margin:0 0 14px 0;font-size:13px;color:#94a3b8;">
            {ihsg_note} • Total <strong>{len(signals)}</strong> saham lolos filter ketat (1 saham = 1 baris).
            <a href="{plan_url}" style="color:#38bdf8;">Buka daftar lengkap di aplikasi →</a>
          </p>

          <h3 style="margin:18px 0 8px 0;color:#38bdf8;font-size:14px;">Swing / Hold ({len(swing_items)})</h3>
          <table style="width:100%;border-collapse:collapse;font-size:13px;text-align:left;">
            <thead>
              <tr style="border-bottom:1px solid #334155;color:#94a3b8;font-size:11px;">
                <th style="padding:6px 8px;">Emiten</th>
                <th style="padding:6px 8px;">Skor</th>
                <th style="padding:6px 8px;">Entry Besok</th>
                <th style="padding:6px 8px;">SL</th>
                <th style="padding:6px 8px;">TP1 / TP2 / TP3</th>
                <th style="padding:6px 8px;">Batas Batal</th>
                <th style="padding:6px 8px;">Alasan</th>
              </tr>
            </thead>
            <tbody>{_render_rows(swing_items)}</tbody>
          </table>

          <h3 style="margin:22px 0 8px 0;color:#34d399;font-size:14px;">Breakout ({len(breakout_items)})</h3>
          <table style="width:100%;border-collapse:collapse;font-size:13px;text-align:left;">
            <thead>
              <tr style="border-bottom:1px solid #334155;color:#94a3b8;font-size:11px;">
                <th style="padding:6px 8px;">Emiten</th>
                <th style="padding:6px 8px;">Skor</th>
                <th style="padding:6px 8px;">Entry Besok</th>
                <th style="padding:6px 8px;">SL</th>
                <th style="padding:6px 8px;">TP1 / TP2 / TP3</th>
                <th style="padding:6px 8px;">Batas Batal</th>
                <th style="padding:6px 8px;">Alasan</th>
              </tr>
            </thead>
            <tbody>{_render_rows(breakout_items)}</tbody>
          </table>

          <p style="margin-top:24px;padding-top:12px;border-top:1px solid #1e293b;font-size:11px;color:#64748b;">
            Alat bantu analisa pribadi, bukan rekomendasi investasi. Keputusan &amp; risiko sepenuhnya milik pengguna.
          </p>
        </div>
      </body>
    </html>
    """
    return subject, html


def send_email_html(to_email: str, subject: str, html_body: str) -> bool:
    """Sends HTML email via configured Rp 0 provider: `smtp` (Gmail App Password) or `resend`."""
    provider = os.getenv("EMAIL_PROVIDER", "smtp").strip().lower()
    email_from = os.getenv("EMAIL_FROM", os.getenv("SMTP_USER", "")).strip()
    if not to_email or not email_from:
        logger.warning("Email skipped: missing to_email or EMAIL_FROM")
        return False

    if provider == "resend":
        api_key = os.getenv("RESEND_API_KEY", "").strip()
        if not api_key:
            return False
        try:
            resp = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"from": email_from, "to": [to_email], "subject": subject, "html": html_body},
                timeout=12.0,
            )
            return resp.status_code in (200, 201)
        except Exception as exc:
            logger.warning("Resend email failed: %r", exc)
            return False

    # Default: Gmail / Free SMTP
    host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASS", "").strip()
    if not user or not password:
        logger.warning("SMTP email skipped: SMTP_USER or SMTP_PASS not set")
        return False

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = email_from
    msg["To"] = to_email
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls()
            server.login(user, password)
            server.sendmail(email_from, [to_email], msg.as_string())
        return True
    except Exception as exc:
        logger.warning("SMTP email failed: %r", exc)
        return False


def get_next_idx_trading_date_label(
    now_wib: datetime, holiday_dates: set[str] | None = None
) -> str:
    next_dt = add_idx_trading_days(now_wib, 1, holiday_dates=holiday_dates)
    return next_dt.strftime("%A, %d %b %Y")
