"""Font-aware text helpers shared by the renderers: measure, fit, wrap — and Thai (พ.ศ.) date formatting.

Measurement uses the font that is active in matplotlib's rcParams, so call gantt._setup_fonts() first.
"""
from __future__ import annotations

import threading

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.font_manager import FontProperties  # noqa: E402

from .calendar import to_date  # noqa: E402

TH_ABBR = ("ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.")
TH_FULL = ("มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
           "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม")
TH_DAY = ("จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์")      # Monday-first, like week_mask
STATUS_TH = {"not_started": "ยังไม่เริ่ม", "in_progress": "กำลังทำ", "completed": "เสร็จแล้ว"}
_lock = threading.RLock()
_mfig = None


def _fig():
    global _mfig
    with _lock:
        if _mfig is None:
            _mfig = plt.figure(figsize=(2, 2), dpi=72)
    return _mfig


def text_width_pt(s, fs, weight="normal") -> float:
    """Rendered width of ``s`` in points with the active font (independent of figure and dpi)."""
    s = str(s)
    if not s:
        return 0.0
    fig = _fig()
    with _lock:
        w, _h, _d = fig.canvas.get_renderer().get_text_width_height_descent(
            s, FontProperties(size=fs, weight=weight), ismath=False)
        return w * 72 / fig.dpi


def _is_mark(ch: str) -> bool:
    """Thai combining mark (vowel above/below, tone mark) — must stay attached to its base consonant."""
    cp = ord(ch)
    return 0x0E31 <= cp <= 0x0E3A or 0x0E47 <= cp <= 0x0E4E


def has_thai(s: str) -> bool:
    return any("\u0e00" <= ch <= "\u0e7f" for ch in str(s))


def split_bilingual(name) -> tuple:
    """-> (english part, thai part). Handles 'EN TH' ('Set new chiller ตั้งชิลเลอร์'), 'EN / TH' ('Piping / ท่อ'),
    'TH / EN' ('งานวิกฤต / Critical') and single-language names."""
    s = str(name or "").strip()
    if " / " in s:
        a, b = (x.strip() for x in s.split(" / ", 1))
        return (b, a) if has_thai(a) and not has_thai(b) else (a, b)
    i = next((k for k, ch in enumerate(s) if "\u0e00" <= ch <= "\u0e7f"), None)
    if i is None:
        return s, ""
    return s[:i].strip().rstrip("/").strip(), s[i:].strip()


def fit_len(s: str, max_w: float, fs: float, weight="normal") -> int:
    """Length of the longest prefix of s that fits in max_w points (never splits a base consonant from its marks)."""
    if text_width_pt(s, fs, weight) <= max_w:
        return len(s)
    w = text_width_pt(s, fs, weight) or 1.0
    n = max(1, int(len(s) * max_w / w))
    while n > 1 and text_width_pt(s[:n], fs, weight) > max_w:
        n -= 1
    while n < len(s) and text_width_pt(s[:n + 1], fs, weight) <= max_w:
        n += 1
    while n < len(s) and _is_mark(s[n]):
        n += 1
    return n


def fit_text(s, max_w: float, fs: float, weight="normal") -> str:
    """s if it fits in max_w points, else the longest prefix + '…'."""
    s = str(s)
    if text_width_pt(s, fs, weight) <= max_w:
        return s
    k = fit_len(s, max_w - text_width_pt("…", fs, weight), fs, weight)
    return s[:k].rstrip() + "…"


def wrap_text(s, max_w: float, fs: float, weight="normal", hard_split=False) -> list:
    """Wrap s to lines no wider than max_w points: at spaces when possible. A single token that is too wide is kept whole
    (hard_split=False, let the caller fit it) or split at any character that keeps Thai marks attached (hard_split=True)."""
    s = str(s)
    if not s:
        return [""]
    if text_width_pt(s, fs, weight) <= max_w:
        return [s]
    lines, cur = [], ""
    for tok in s.split(" "):
        cand = tok if not cur else f"{cur} {tok}"
        if text_width_pt(cand, fs, weight) <= max_w:
            cur = cand
            continue
        if cur:
            lines.append(cur)
            cur = ""
        while hard_split and text_width_pt(tok, fs, weight) > max_w and len(tok) > 1:
            n = fit_len(tok, max_w, fs, weight)
            lines.append(tok[:n])
            tok = tok[n:]
        cur = tok
    if cur:
        lines.append(cur)
    return lines


def fmt_be(v, style="dmy") -> str:
    """Date in the Thai Buddhist era: 'dmy' 04-ม.ค.-70 · 'long' 04 ม.ค. 2570 · 'full' 4 มกราคม 2570 · 'my' ม.ค. 2570."""
    d = to_date(v) if v else None
    if not d:
        return ""
    y = d.year + 543
    if style == "long":
        return f"{d.day:02d} {TH_ABBR[d.month - 1]} {y}"
    if style == "full":
        return f"{d.day} {TH_FULL[d.month - 1]} {y}"
    if style == "my":
        return f"{TH_ABBR[d.month - 1]} {y}"
    if style == "iso":
        return d.isoformat()
    return f"{d.day:02d}-{TH_ABBR[d.month - 1]}-{y % 100:02d}"


def week_mask_th(mask) -> str:
    """'1111100' -> 'จันทร์–ศุกร์ (Mon–Fri)'; non-contiguous -> 'จ, พ, ศ (Mon, Wed, Fri)'."""
    m = "".join("1" if str(x).strip() in ("1", "true", "True") else "0" for x in (mask or []))
    if len(m) != 7:
        return ""
    en = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    days = [i for i, ch in enumerate(m) if ch == "1"]
    if not days:
        return "ไม่มีวันทำการ"
    if days == list(range(days[0], days[-1] + 1)):
        if len(days) == 1:
            return f"{TH_DAY[days[0]]} ({en[days[0]]})"
        return f"{TH_DAY[days[0]]}–{TH_DAY[days[-1]]} ({en[days[0]]}–{en[days[-1]]})"
    return ", ".join(TH_DAY[i][0] if i != 3 else "พฤ" for i in days) + " (" + ", ".join(en[i] for i in days) + ")"
