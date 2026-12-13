"""standard multi-page PDF schedule report (vector, built with matplotlib PdfPages).

A4 portrait pages flow top-down: cover with document control, KPI cards, milestones, critical path, assumptions,
calendars, WBS table and the paginated activity table. Then the Gantt chart on A3 landscape pages (one time scale).
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path

from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from . import gantt as G
from .service import PMError
from .textutil import STATUS_TH, fit_text, fmt_be, split_bilingual, text_width_pt, week_mask_th, wrap_text

log = logging.getLogger("pmsched")

MM = 72 / 25.4
A4 = (210 * MM, 297 * MM)
A3L = (420 * MM, 297 * MM)
ACCENT, DARK, DGRAY, LGRAY, SURFACE, BORDER = "#126D74", "#1A1A1A", "#63666F", "#989AA5", "#F4F5F6", "#DDDDDD"
RED = G.C_CRITICAL
MARGIN = 14 * MM          # header / footer geometry (stamp spec): logo y 24-54 pt, accent rule at 62 pt, footer rule at H-52
Y_MIN = 66.0              # lowest content line — keeps >= 12 pt clear of the footer rule
Y_TOP = 80.0              # first content line below the header
TFS = 10.5                # table font size (project readability floor for tables)
GANTT_COLS = (("ID", "code", 0.0, "left"), ("Activity", "name", 0.075, "left"), ("Dur", "duration", 0.625, "right"),
              ("Start", "start", 0.705, "left"), ("Finish", "finish", 0.835, "left"), ("TF", "total_float", 0.985, "right"))
RUNNING_TITLE = "Project Schedule Report"


def _num(v):
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f.is_integer() else f"{f:g}"




class Cell:
    """Table cell: text (wrapped to the column), optional color/weight, or pre-split lines.
    bilingual=True puts the Thai and the English part on separate lines when the text does not fit on one."""
    __slots__ = ("text", "color", "weight", "lines", "bilingual")

    def __init__(self, text, color=None, weight="normal", lines=None, bilingual=False):
        self.text = "" if text is None else str(text)
        self.color, self.weight, self.lines, self.bilingual = color, weight, lines, bilingual


def _split_lines(v: Cell, max_w: float, fs: float) -> list:
    """Bilingual cell on two lines, keeping the order of the name (English first for 'EN TH', Thai first for 'TH / EN')."""
    lead = v.text[:len(v.text) - len(v.text.lstrip())]          # keep the indentation of nested WBS rows
    inner = max_w - text_width_pt(lead, fs, v.weight)
    en, th = split_bilingual(v.text)
    a, b = v.text.find(en) if en else 10 ** 6, v.text.find(th) if th else 10 ** 6
    parts = [en, th] if a <= b else [th, en]
    return [lead + ln for part in parts if part for ln in wrap_text(part.strip(), inner, fs, v.weight)]


def _lines(v: Cell, max_w: float, fs: float) -> list:
    """Lines of a cell: wrapped at spaces, never split in the middle of a word; anything still too wide gets an ellipsis."""
    if v.lines is not None:
        out = list(v.lines)
    elif v.bilingual and text_width_pt(v.text, fs, v.weight) > max_w:
        out = _split_lines(v, max_w, fs)
    else:
        lead = v.text[:len(v.text) - len(v.text.lstrip())]          # keep the indentation of nested WBS rows
        out = ([lead + ln for ln in wrap_text(v.text.strip(), max_w - text_width_pt(lead, fs, v.weight), fs, v.weight)]
               if lead else wrap_text(v.text, max_w, fs, v.weight))
    out = out or [""]
    return [ln if text_width_pt(ln, fs, v.weight) <= max_w + 0.5 else fit_text(ln, max_w, fs, v.weight) for ln in out]


def _layout(cols, rows, width, fs=TFS, pad=3.0):
    """Measure the header and every row once (lines + heights) so pages can be planned before anything is drawn."""
    line_h = fs * 1.42
    scale = width / sum(c[1] for c in cols)
    head = [_lines(Cell(t, weight="bold", bilingual=True), cw * scale - 2 * pad - 2, fs) for t, cw, _ in cols]
    hh = max(len(h) for h in head) * line_h + 2 * pad + 4
    body, heights = [], []
    for r in rows:
        cells = []
        for i, (_, cw, align) in enumerate(cols):
            v = r[i] if i < len(r) else ""
            v = v if isinstance(v, Cell) else Cell(v)
            cells.append((_lines(v, cw * scale - 2 * pad - 2, fs), align, v.weight, v.color or DARK))
        body.append(cells)
        heights.append(max(len(c[0]) for c in cells) * line_h + 2 * pad)
    return {"head": head, "hh": hh, "body": body, "heights": heights, "scale": scale, "pad": pad, "line_h": line_h}


def _fit(lay, start, avail) -> int:
    """How many rows from `start` fit below the header in `avail` points."""
    n, used, hs = 0, lay["hh"], lay["heights"]
    while start + n < len(hs) and used + hs[start + n] <= avail:
        used += hs[start + n]
        n += 1
    return n


def _table(ax, x0, y_top, width, cols, lay, start, n, fs=TFS):
    """Draw the header and rows[start:start+n] of a measured table. Returns y below the last row."""
    pad, line_h, scale = lay["pad"], lay["line_h"], lay["scale"]
    xs = [x0]
    for c in cols:
        xs.append(xs[-1] + c[1] * scale)
    y = y_top
    hh = lay["hh"]
    ax.add_patch(Rectangle((x0, y - hh), width, hh, facecolor=ACCENT, edgecolor="none", zorder=2))
    for lines, (_, _, align), xl, xr in zip(lay["head"], cols, xs[:-1], xs[1:]):
        tx = xl + pad + 1 if align == "left" else (xr - pad - 1 if align == "right" else (xl + xr) / 2)
        ty = y - hh / 2 + (len(lines) - 1) * line_h / 2      # block of lines centred in the header (y grows upwards)
        for j, ln in enumerate(lines):
            ax.text(tx, ty - j * line_h, ln, fontsize=fs, fontweight="bold", color="white", ha=align, va="center")
    y -= hh
    for k, cells in enumerate(lay["body"][start:start + n]):
        h = lay["heights"][start + k]
        if k % 2 == 1:
            ax.add_patch(Rectangle((x0, y - h), width, h, facecolor=SURFACE, edgecolor="none", zorder=1))
        for (lines, align, weight, color), xl, xr in zip(cells, xs[:-1], xs[1:]):
            tx = xl + pad + 1 if align == "left" else (xr - pad - 1 if align == "right" else (xl + xr) / 2)
            ty = y - pad - line_h / 2
            for j, ln in enumerate(lines):
                ax.text(tx, ty - j * line_h, ln, fontsize=fs, ha=align, va="center", fontweight=weight, color=color)
        y -= h
        ax.plot([x0, x0 + width], [y, y], color=BORDER, lw=0.4)
    for xv in xs[1:-1]:
        ax.plot([xv, xv], [y, y_top], color=BORDER, lw=0.4)
    ax.add_patch(Rectangle((x0, y), width, y_top - y, facecolor="none", edgecolor=DGRAY, lw=0.9))
    return y


def _section_title(ax, x0, y, th, en, width):
    ax.add_patch(Rectangle((x0, y - 16), 3.2, 16, facecolor=ACCENT, edgecolor="none"))
    ax.text(x0 + 10, y - 8, fit_text(f"{th} / {en}", width - 10, 12, "bold"), fontsize=12, fontweight="bold", color=DGRAY, va="center")
    ax.plot([x0, x0 + width], [y - 22, y - 22], color=BORDER, lw=0.7)
    return y - 22


def _bullets(ax, x0, y, width, items, fs=10.5, color=DARK):
    """Boxed list with accent bullet squares. items: list[str] or pre-wrapped list[list[str]]. Returns y below."""
    line_h = fs * 1.5
    blocks = [it if isinstance(it, list) else wrap_text(it, width - 22, fs) for it in items] or [[""]]
    h = sum(len(b) * line_h + 6 for b in blocks) + 6
    ax.add_patch(Rectangle((x0, y - h + 2), width, h - 2, facecolor=SURFACE, edgecolor="none"))
    ax.add_patch(Rectangle((x0, y - h + 2), 3, h - 2, facecolor=ACCENT, edgecolor="none"))
    yy = y - line_h / 2 - 3
    for b in blocks:
        ax.add_patch(Rectangle((x0 + 10, yy - 2.6), 5.2, 5.2, facecolor=ACCENT, edgecolor="none"))
        for j, ln in enumerate(b):
            ax.text(x0 + 22, yy - j * line_h, ln, fontsize=fs, color=color, va="center")
        yy -= len(b) * line_h + 6
    return y - h - 2


def cards_height(cards, width, gap=10.0, per=4) -> float:
    """Height the card grid needs — must match _cards()."""
    cw = (width - gap * (per - 1)) / per
    total = 0.0
    for i in range(0, len(cards), per):
        ch = 0.0
        for label, value, sub, _color in cards[i:i + per]:
            nl = 1 if text_width_pt(label, 9.5) <= cw - 18 else 2
            ns = len(wrap_text(sub, cw - 18, 8.5))
            ch = max(ch, 12 + nl * 12.5 + 4 + 22 + ns * 11.5 + 10)
        total += ch + gap
    return total - gap


def _cards(ax, x0, y, width, cards, gap=10.0, per=4):
    """KPI cards (label / value / sub) with the accent left border of the project card style. Returns y below."""
    cw = (width - gap * (per - 1)) / per
    for i in range(0, len(cards), per):
        lay = []
        for label, value, sub, color in cards[i:i + per]:
            en, th = split_bilingual(label)
            lab = [fit_text(x, cw - 18, 9.5) for x in ([label] if text_width_pt(label, 9.5) <= cw - 18 else ([x for x in (th, en) if x] or [label]))]
            vfs = 15.0
            while vfs > 11 and text_width_pt(value, vfs, "bold") > cw - 18:
                vfs -= 0.5
            lay.append((lab, fit_text(value, cw - 18, vfs, "bold"), [fit_text(x, cw - 18, 8.5) for x in wrap_text(sub, cw - 18, 8.5)], vfs, color))
        ch = 12 + max(len(l[0]) for l in lay) * 12.5 + 4 + 22 + max(1, max(len(l[2]) for l in lay)) * 11.5 + 10
        for c, (lab, val, subl, vfs, color) in enumerate(lay):
            x = x0 + c * (cw + gap)
            ax.add_patch(Rectangle((x, y - ch), cw, ch, facecolor="white", edgecolor=BORDER, lw=0.9))
            ax.add_patch(Rectangle((x, y - ch), 3, ch, facecolor=ACCENT, edgecolor="none"))
            yy = y - 8
            for ln in lab:
                yy -= 12.5
                ax.text(x + 10, yy, ln, fontsize=9.5, color=LGRAY, va="center")
            yy -= 17
            ax.text(x + 10, yy, val, fontsize=vfs, fontweight="bold", color=color or DARK, va="center")
            yy -= 16
            for ln in subl:
                yy -= 11.5
                ax.text(x + 10, yy, ln, fontsize=8.5, color=DGRAY, va="center")
        y -= ch + gap
    return y + gap


def _legend(ax, x, y, items, fs=9.0):
    """items: (kind, color, label) -> returns x after the legend."""
    for kind, color, label in items:
        if kind == "square":
            ax.add_patch(Rectangle((x, y - 4.5), 9, 9, facecolor=color, edgecolor="none"))
        elif kind == "outline":
            ax.add_patch(Rectangle((x, y - 4.5), 9, 9, facecolor="none", edgecolor=color, lw=0.9))
        elif kind == "diamond":
            ax.plot(x + 4.5, y, marker="D", ms=6, color=color)
        elif kind == "line":
            ax.plot([x, x + 10], [y, y], color=color, lw=1.8)
        elif kind == "dd":
            ax.plot([x, x + 10], [y, y], color=color, ls="--", lw=1.2)
        elif kind == "ddl":
            ax.plot([x, x + 10], [y, y], color=color, ls=":", lw=1.5)
        else:
            ax.annotate("", xy=(x + 11, y), xytext=(x, y), arrowprops=dict(arrowstyle="-|>", color=color, lw=0.9, mutation_scale=9))
        ax.text(x + 14, y, label, fontsize=fs, color=DGRAY, va="center")
        x += 14 + text_width_pt(label, fs) + 16
    return x


def _chunks(rows, n_max):
    """Split Gantt rows into pages: prefer a break in front of a top-level WBS row once a page is ~70% full, and repeat the
    ancestor WBS rows on a continuation page so the bars stay readable."""
    out, cur = [], []
    for r in rows:
        top = r["kind"] == "wbs" and (r.get("level") or 0) == 0
        if cur and (len(cur) >= n_max or (top and len(cur) >= n_max * 0.7)):
            out.append(cur)
            cur = []
        cur.append(r)
    if cur:
        out.append(cur)
    by_code = {r["code"]: r for r in rows if r["kind"] == "wbs"}
    res = []
    for i, ch in enumerate(out):
        if i and ch:
            first = ch[0]
            code = first["code"] if first["kind"] == "wbs" else first.get("wbs")
            parts = str(code).split(".") if code else []
            ctx = [by_code[".".join(parts[:k])] for k in range(1, len(parts)) if ".".join(parts[:k]) in by_code]
            res.append(ctx + ch)
        else:
            res.append(ch)
    return res


class _Page:
    def __init__(self, doc, size, title=""):
        self.doc = doc
        self.W, self.H = size
        self.fig = Figure(figsize=(self.W / 72, self.H / 72), dpi=72)
        self.fig.patch.set_facecolor("white")
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_autoscale_on(False)
        self.ax.set_xlim(0, self.W)
        self.ax.set_ylim(0, self.H)
        self.ax.axis("off")
        self.m = MARGIN
        self._header(title)

    def _header(self, title):
        ax, W, H = self.ax, self.W, self.H
        ax.text(self.m, H - 39, fit_text(title or self.doc.name, W - 2*self.m - 125, 12, 'bold'), fontsize=12, fontweight='bold', color=DARK, va='center')
        ax.text(W - self.m, H - 39, 'PROJECT  /  PLAN', fontsize=9, fontweight='bold', color=ACCENT, ha='right', va='center')
        ax.add_patch(Rectangle((self.m, H - 64.5), W - 2 * self.m, 2.8, facecolor=ACCENT, edgecolor="none"))

    def footer(self, no, total, cover=False):
        ax, W, y = self.ax, self.W, 52.0
        ax.plot([self.m, W - self.m], [y, y], color="#CCCCCC", lw=0.8)
        ax.text(self.m, y - 12, fit_text(self.doc.name, W - 2*self.m - 115, 8, 'normal'), fontsize=8, color=DGRAY, va='center')
        ax.text(W - self.m, y - 12, f"Page {no} of {total}", fontsize=8.5, fontweight="bold", color=ACCENT, ha="right", va="center")

    def watermark(self, note):
        """Diagonal DRAFT on its own top-most axes, so the Gantt axes cannot hide it."""
        W, H = self.W, self.H
        top = self.fig.add_axes([0, 0, 1, 1])
        top.set_autoscale_on(False)
        top.set_xlim(0, W)
        top.set_ylim(0, H)
        top.axis("off")
        top.patch.set_alpha(0)
        top.text(W / 2, H / 2, "D   R   A   F   T", fontsize=60, fontweight="bold", color=ACCENT, alpha=0.11,
                 rotation=30, ha="center", va="center")
        top.text(W / 2 + 24, H / 2 - 42, note, fontsize=12, color=ACCENT, alpha=0.16, rotation=30, ha="center", va="center")


class _Doc:
    def __init__(self, project):
        self.p = project
        self.name = project["name"]
        self.pages, self.pg, self.y, self.no_gap, self.last_fresh = [], None, 0.0, True, True

    def new(self, size=A4, title=RUNNING_TITLE):
        self.pg = _Page(self, size, title)
        self.pages.append(self.pg)
        self.y = self.pg.H - Y_TOP
        self.no_gap = True
        return self.pg

    def x0(self, pg=None):
        return (pg or self.pg).m + MM

    def x1(self, pg=None):
        pg = pg or self.pg
        return pg.W - pg.m - MM

    def section(self, th, en, need, force_new=False):
        """Make room for `need` points, start a new page if it does not fit, draw the section title, return (page, y)."""
        fresh = force_new or self.pg is None or self.y - (need + 30) < Y_MIN
        self.last_fresh = fresh
        if fresh:
            self.new()
        pg = self.pg
        y = self.y if (fresh or self.no_gap) else self.y - 18
        self.no_gap = False
        y = _section_title(pg.ax, self.x0(pg), y, th, en, self.x1(pg) - self.x0(pg))
        self.y = y - 6
        return pg, self.y

    def table(self, th, en, cols, rows, est_row_h=22):
        """Paginated table. Space is planned BEFORE the section title is drawn, so a heading is never left alone at the
        bottom of a page. A table that fits on one page moves to the next page as a whole when less than ~35% of a page
        is left; otherwise it breaks between rows (header repeated, >= 5 rows on the first part, >= 3 on continuations)."""
        if not rows:
            return
        lay = _layout(cols, rows, self.x1() - self.x0())
        total = lay["hh"] + sum(lay["heights"])
        full = A4[1] - Y_TOP - 30 - 6 - Y_MIN                 # room below a section title on an empty page
        i, part = 0, 0
        while True:
            part += 1
            title = en if part == 1 else f"{en} (ต่อ {part})"
            gap = 0 if (self.pg is None or self.no_gap) else 18
            avail = (self.y - gap - 28) - Y_MIN               # what would be left under the title on the current page
            if total <= avail or (part == 1 and total <= full and avail < 0.35 * full):
                need = total                                  # keep the table together
            else:
                need = lay["hh"] + (5 if part == 1 else 3) * est_row_h
            pg, y = self.section(th, title, need)
            n = _fit(lay, i, y - Y_MIN)
            if n == 0:
                break
            self.y = _table(pg.ax, self.x0(pg), y, self.x1(pg) - self.x0(pg), cols, lay, i, n)
            i += n
            if i >= len(rows):
                break

    def save(self, out: Path, rev="R1", draft=True):
        G._setup_fonts()
        n = len(self.pages)
        for i, pg in enumerate(self.pages, 1):
            pg.footer(i, n, cover=(i == 1))
            if draft:
                pg.watermark(f"Rev {rev} · ยังไม่ได้ส่งลูกค้า / not yet sent to the customer")
        out.parent.mkdir(parents=True, exist_ok=True)
        meta = {"Title": f"{self.name} — Project Schedule Report", "Author": "pmsched",
                "Subject": "CPM schedule: WBS, activity list, Gantt chart", "Creator": "pmsched", "CreationDate": datetime.now()}
        with PdfPages(str(out), metadata=meta) as pdf:
            for pg in self.pages:
                pdf.savefig(pg.fig)


def export_pdf(svc, project, path=None, *, baseline=None, logic=False, doc_no=None, rev="R1", draft=True, customer=None,
               prepared_by="", notes=None, issued=None) -> dict:
    """Build the standard PDF report of a scheduled project. Returns {format, path, n_pages, n_activities, doc_no}."""
    p = svc._project(project)
    pid = p["id"]
    G._setup_fonts()                       # text is measured before it is drawn — the Thai font must be active first
    try:
        rep = svc.schedule_report(pid)
    except PMError:
        rep = svc.schedule(pid)
    data = svc.gantt_rows(pid, baseline=baseline)
    acts = [r for r in data["rows"] if r["kind"] == "activity"]
    if not acts:
        raise PMError("project has no activities")
    try:
        cp = svc.critical_path(pid)
    except PMError:
        cp = {"n": 0, "activities": []}
    cals = svc.list_calendars(pid)
    try:
        bls = svc.baseline_list(pid)
    except PMError:
        bls = []
    bl_last = bls[-1] if bls else None
    doc = _Doc(p)
    counts = rep.get("counts") or {}
    dd, start, finish = rep.get("data_date"), rep.get("start"), rep.get("finish")
    mfb, fvb = rep.get("must_finish_by"), rep.get("finish_vs_must_finish_by")
    neg = rep.get("negative_float") or []
    method = rep.get("critical_method") or p.get("critical_method") or "longest_path"
    ms = [a for a in acts if (a.get("duration") or 0) == 0]

    # ---- cover -----------------------------------------------------------------------
    pg = doc.new(A4, "")
    ax, x0, x1 = pg.ax, doc.x0(), doc.x1()
    y = doc.y
    ax.text(x0, y, "รายงานแผนงานโครงการ / Project Schedule Report", fontsize=20, fontweight="bold", color=ACCENT, va="top")
    y -= 33
    for ln in wrap_text(doc.name, x1 - x0, 13, "bold"):
        ax.text(x0, y, ln, fontsize=13, fontweight="bold", color=DGRAY, va="top")
        y -= 19
    doc.y, doc.no_gap = y - 10, True

    doc.table("ข้อมูลเอกสาร", "Document Control", [("รายการ / Item", 150, "left"), ("รายละเอียด / Detail", 360, "left")], [
        ["เลขที่เอกสาร / Document No.", Cell(doc_no or "—", weight="bold")],
        ["ฉบับ / Revision", f"{rev} — {'ร่าง (Draft)' if draft else 'ฉบับจริง (Final)'}"],
        ["วันที่ออก / Issued", fmt_be(issued or date.today(), "full")],
        ["โครงการ / Project", doc.name],
        ["ลูกค้า / Customer", customer or "—"],
        ["จัดทำโดย / Prepared by", prepared_by or "—"],
        ["วิธีคำนวณ / Method", "CPM (Critical Path Method) · " + ("เส้นทางยาวที่สุด (longest path)" if method == "longest_path" else "total float ≤ 0")],
        ["เครื่องมือ / Tool", "pmsched — CPM scheduler"],
    ], 22)

    # ---- KPI cards --------------------------------------------------------------------
    bl_name = data["project"].get("baseline") or (bl_last["name"] if bl_last else None)
    bl_finish = data["project"].get("baseline_finish") or (bl_last["finish"] if bl_last else None)
    cards = [
        ("วันเริ่มแผน / Start", fmt_be(start, "long"), f"Data date {fmt_be(dd, 'long')}", None),
        ("วันสิ้นสุดคาดการณ์ / Forecast finish", fmt_be(finish, "long"), f"ระยะเวลา {rep.get('duration_workdays') or 0} วันทำการ",
         RED if (mfb and finish and finish > mfb) else None),
        ("กำหนดส่งมอบ / Must finish by", fmt_be(mfb, "long") or "—",
         (f"เหลือเผื่อ {abs(fvb)} วันทำการ" if (fvb is not None and fvb < 0) else (f"ล่าช้า {fvb} วันทำการ" if fvb else "ยังไม่กำหนด")),
         RED if (fvb is not None and fvb > 0) else None),
        ("ความก้าวหน้า / Progress", f"{rep.get('pct_complete') or 0:.0f}%",
         f"เสร็จ {counts.get('completed', 0)} · กำลังทำ {counts.get('in_progress', 0)} · ยังไม่เริ่ม {counts.get('not_started', 0)}", None),
        ("กิจกรรมทั้งหมด / Activities", str(counts.get("total", len(acts))), f"จุดสำคัญ / milestones {len(ms)}", None),
        ("งานวิกฤต / Critical activities", str(rep.get("critical") or 0),
         "Longest path" if method == "longest_path" else "Total float ≤ 0", None),
        ("งานเสี่ยงล่าช้า / Negative float", str(len(neg)),
         (f"ต่ำสุด {min(x['total_float'] for x in neg):g} วัน" if neg else "ไม่มี"), RED if neg else None),
        ("Baseline", bl_name or "—", f"แผนเดิมจบ {fmt_be(bl_finish, 'dmy')}" if bl_finish else "ยังไม่ได้บันทึก", None),
    ]
    pg, y = doc.section("สรุปสถานะโครงการ", "Project Summary", cards_height(cards, doc.x1() - doc.x0()))
    doc.y = _cards(pg.ax, doc.x0(pg), y, doc.x1(pg) - doc.x0(pg), cards)

    # ---- milestones -------------------------------------------------------------------
    doc.table("จุดสำคัญของโครงการ", "Milestones",
              [("ID", 48, "left"), ("จุดสำคัญ / Milestone", 322, "left"), ("วันที่แผน / Planned", 74, "left"), ("สถานะ / Status", 66, "left")],
              [[m["code"], Cell(m["name"], bilingual=True), Cell(fmt_be(m["start"]), weight="bold"), STATUS_TH.get(m["status"], m["status"])]
               for m in ms] or [["—", "ไม่มีจุดสำคัญในแผน / no milestones", "", ""]], 22)

    # ---- critical path ------------------------------------------------------------------
    chain = " → ".join(a["code"] for a in cp.get("activities") or [])
    cp_note = ("งานบนเส้นทางวิกฤตควบคุมวันสิ้นสุดของโครงการ — ทุกงานมี total float เป็น 0 ถ้างานใดงานหนึ่งล่าช้า วันส่งมอบจะเลื่อนตาม"
               " (เส้นทางยาวที่สุด / longest path)" if chain else "ยังไม่พบงานวิกฤต / no critical activities")
    pg, y = doc.section("เส้นทางวิกฤต", "Critical Path", 90)
    lines = wrap_text(chain or "—", doc.x1(pg) - doc.x0(pg) - 22, 11, "bold")
    doc.y = _bullets(pg.ax, doc.x0(pg), y, doc.x1(pg) - doc.x0(pg), [lines, cp_note])

    # ---- assumptions --------------------------------------------------------------------
    if notes:
        need = sum(len(wrap_text(n, doc.x1() - doc.x0() - 22, 10.5)) * 15.75 + 6 for n in notes) + 12
        pg, y = doc.section("ข้อสมมติและข้อมูลอ้างอิงแผน", "Assumptions & Basis of Schedule", need)
        doc.y = _bullets(pg.ax, doc.x0(pg), y, doc.x1(pg) - doc.x0(pg), list(notes))

    # ---- calendars ----------------------------------------------------------------------
    doc.table("ปฏิทินการทำงาน", "Calendars",
              [("ปฏิทิน / Calendar", 104, "left"), ("วันทำการ / Working week", 150, "left"), ("วันหยุด / Holidays (พ.ศ.)", 256, "left")],
              [[Cell(c["name"] + ("  (ค่าเริ่มต้น / default)" if c.get("is_default") else ""), weight="bold"), week_mask_th(c["week_mask"]),
                ", ".join(fmt_be(h, "dmy") for h in (c.get("holidays") or [])) or "—"]
               for c in cals if c.get("n_activities") or c.get("is_default")] or [["—", "—", "—"]], 22)

    # ---- WBS ----------------------------------------------------------------------------
    tree = svc.wbs_tree(pid)
    wbs_rows = []

    def walk(nodes, level):
        for nd in nodes:
            wbs_rows.append([Cell(nd["code"], weight="bold"), Cell(("       " * level) + str(nd["name"]), weight="bold" if level == 0 else "normal", bilingual=True),
                              str(nd.get("n_activities") or 0), _num(nd.get("duration")), fmt_be(nd.get("start")), fmt_be(nd.get("finish")),
                              f"{(nd.get('pct') or 0):.0f}%", Cell("ใช่", color=RED, weight="bold") if nd.get("critical") else ""])
            walk(nd.get("children") or [], level + 1)

    walk(tree, 0)
    doc.table("โครงสร้างงาน", "Work Breakdown Structure",
              [("Code", 44, "left"), ("งาน / WBS element", 126, "left"), ("กิจกรรม / Acts", 52, "right"), ("ระยะเวลา / Dur", 58, "right"),
               ("เริ่ม / Start", 70, "left"), ("สิ้นสุด / Finish", 70, "left"), ("%", 34, "right"), ("วิกฤต / Crit", 56, "center")],
              wbs_rows, 24)

    # ---- activity list ------------------------------------------------------------------
    act_rows = []
    for a in acts:
        red = RED if a.get("critical") else None
        fw = "bold" if a.get("critical") else "normal"
        act_rows.append([Cell(a["code"], color=red, weight=fw), Cell(a["name"], color=DARK, weight=fw, bilingual=True),
                         Cell(_num(a.get("duration"))), Cell(fmt_be(a["start"])), Cell(fmt_be(a["finish"])),
                         Cell(_num(a.get("total_float")), color=red, weight=fw), Cell(a.get("responsible") or ""), Cell(a.get("predecessors") or "")])
    doc.table("รายการกิจกรรม", "Activity List",
              [("ID", 46, "left"), ("กิจกรรม / Activity", 130, "left"), ("วัน / Dur", 30, "right"), ("เริ่ม / Start", 68, "left"),
               ("สิ้นสุด / Finish", 68, "left"), ("TF", 26, "right"), ("รับผิดชอบ / Resp.", 62, "left"), ("ก่อนหน้า / Preds.", 80, "left")],
              act_rows, 38)

    # ---- Gantt (A3 landscape) -----------------------------------------------------------
    _gantt_pages(doc, data, show_logic=logic, baseline_name=data["project"].get("baseline"))

    out = Path(path or svc._out_path(pid, "schedule", "pdf"))
    doc.save(out, rev=rev, draft=draft)
    return {"format": "pdf", "path": str(out), "n_pages": len(doc.pages), "n_activities": len(acts), "doc_no": doc_no, "draft": bool(draft)}


def _gantt_pages(doc, data, show_logic=False, baseline_name=None):
    W, H = A3L
    rows, proj = data["rows"], data["project"]
    row_h = 17.0
    top, bottom = H - Y_TOP - 40, Y_MIN + 24          # +24 leaves room for the week day numbers under the axis
    n_max = int(((top - bottom) - 1.45 * row_h) / row_h)
    chunks = _chunks(rows, n_max)
    xr = G.gantt_x_range(data)
    n_act = sum(1 for r in rows if r["kind"] == "activity")
    n_crit = sum(1 for r in rows if r["kind"] == "activity" and r["critical"])
    items = [("square", G.C_NORMAL, "Normal"), ("square", G.C_CRITICAL, "Critical"), ("square", G.C_DONE, "Completed"),
             ("square", G.C_LOE, "LOE"), ("diamond", G.C_NORMAL, "Milestone"), ("diamond", G.C_CRITICAL, "Critical milestone"),
             ("line", G.C_WBS, "WBS summary"), ("dd", G.C_DD, "Data date")]
    if baseline_name:
        items.append(("outline", G.C_BASELINE, "Baseline"))
    if proj.get("must_finish_by"):
        items.append(("ddl", RED, "Must finish by"))
    if show_logic:
        items.append(("arrow", G.C_LOGIC, "Logic"))
    for i, ch in enumerate(chunks, 1):
        pg = doc.new(A3L, f"Gantt Chart ({i}/{len(chunks)})")
        ax = pg.ax
        m = pg.m
        x0 = m + MM
        ly = H - Y_TOP - 14
        lx = _legend(ax, x0, ly, items)
        sub = (f"Data date {fmt_be(proj.get('data_date'), 'dmy')}   |   Finish {fmt_be(proj.get('finish'), 'dmy')}"
               f"   |   Progress {proj.get('pct_complete', 0)}%   |   Critical {n_crit}/{n_act} activities")
        if lx + 24 + text_width_pt(sub, 9) <= W - m - MM:
            ax.text(W - m - MM, ly, sub, fontsize=9, color=DGRAY, ha="right", va="center")
        total_w = W - 2 * m - 2 * MM
        table_w = total_w * 0.56
        ax_l = pg.fig.add_axes([x0 / W, bottom / H, table_w / W, (top - bottom) / H])
        ax_r = pg.fig.add_axes([(x0 + table_w + 10) / W, bottom / H, (total_w - table_w - 10) / W, (top - bottom) / H], sharey=ax_l)
        G.draw_gantt(pg.fig, ax_l, ax_r, {"rows": ch, "project": proj}, show_logic=show_logic, fs=TFS, be=True,
                     cols=GANTT_COLS, min_rows=n_max, x_range=xr)
