"""Alert formatting and Telegram delivery (stdlib only)."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

SETUP_NAMES = {
    "en": {
        "orb": "Opening Range Breakout",
        "hod": "High-of-Day Breakout",
        "vwap_reclaim": "VWAP Reclaim",
    },
    "he": {"orb": "פריצת טווח פתיחה", "hod": "פריצת שיא יומי", "vwap_reclaim": "חזרה מעל VWAP"},
}

LABELS = {
    "en": {
        "entry": "Ref price",
        "stop": "Stop",
        "risk": "Risk/share",
        "targets": "Targets (1R/2R)",
        "rvol": "RVOL",
        "change": "Day change",
        "shares": "Size",
        "footer": "Alert only - not an order. Check the live quote and your plan before acting.",
    },
    "he": {
        "entry": "מחיר ייחוס",
        "stop": "סטופ",
        "risk": "סיכון למניה",
        "targets": "יעדים (1R/2R)",
        "rvol": "נפח יחסי",
        "change": "שינוי יומי",
        "shares": "גודל",
        "footer": "התראה בלבד - לא פקודה. בדוק ציטוט חי ואת התוכנית שלך לפני ביצוע.",
    },
}


def format_alert(s: dict, lang: str = "en") -> str:
    lang = lang if lang in LABELS else "en"
    lb = LABELS[lang]
    name = SETUP_NAMES[lang].get(s["setup"], s["setup"])
    lines = [
        f"🔔 {s['symbol']} — {name}",
        f"{lb['entry']}: {s['entry_ref']:.2f}",
        f"{lb['stop']}: {s['stop']:.2f}   {lb['risk']}: {s['risk_per_share']:.2f}",
        f"{lb['targets']}: " + " / ".join(f"{t:.2f}" for t in s["targets"]),
        f"{lb['rvol']}: {s['rvol']:.1f}x",
    ]
    if s.get("change_pct") is not None:
        lines.append(f"{lb['change']}: {s['change_pct']:+.1f}%")
    if s.get("shares"):
        lines.append(f"{lb['shares']}: {s['shares']} (${s['position_value']:,.0f})")
    if s.get("notes"):
        lines.append("• " + "\n• ".join(s["notes"]))
    lines.append(f"⏱ {s['bar_time'][11:16]} ET")
    lines.append(lb["footer"])
    return "\n".join(lines)


def send_telegram(text: str, token: str, chat_id: str, timeout: float = 10.0) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if not body.get("ok"):
        raise RuntimeError(f"Telegram API error: {body.get('description', 'unknown')}")
