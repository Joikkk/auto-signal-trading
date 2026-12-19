from __future__ import annotations

import logging
import os
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from engine.evaluation.validity import add_idx_trading_days

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")


def build_idx_next_day_email_html(
    *,
    signals: list[dict[str, Any]],
    next_trading_date: str,
    app_base_url: str,
    ihsg_note: str = "Data EOD BEI",
) -> tuple[str, str]:
    """
    Builds responsive HTML email for Daily IDX Next-Day Buy Plan (PRD v1.1 Section 6.3).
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
