"""Gantt chart rendering with matplotlib (Thai font aware): PNG file, or drawn into caller-supplied axes (PDF report)."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mticker  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import Patch, Rectangle  # noqa: E402

from .calendar import to_date  # noqa: E402
from .textutil import TH_ABBR, fit_text, text_width_pt  # noqa: E402

log = logging.getLogger("pmsched")
C_NORMAL, C_CRITICAL, C_DONE, C_LOE = "#4472C4", "#C00000", "#548235", "#ED7D31"
C_PROGRESS, C_BASELINE, C_WBS, C_LOGIC, C_DD = "#1F2D3D", "#7F7F7F", "#111111", "#404040", "#00B050"
_FONT_READY = False

# (header, row key, x as a fraction of the table width, alignment); the Activity column runs up to the next column
COLS = (("ID", "code", 0.0, "left"), ("Activity", "name", 0.1, "left"), ("Dur", "duration", 0.5, "right"),
        ("Start", "start", 0.535, "left"), ("Finish", "finish", 0.655, "left"), ("TF", "total_float", 0.79, "right"),
        ("Predecessors", "predecessors", 0.83, "left"))


def _setup_fonts() -> None:
    """Register a Thai-capable font when one is installed. Sarabun first (project primary font), then the usual Thai fonts."""
    global _FONT_READY
    if _FONT_READY:
        return
    dirs = [Path.home() / "Library" / "Fonts", Path("/Library/Fonts"), Path("/System/Library/Fonts"),
            Path("/System/Library/Fonts/Supplemental")]
    prefs = ["Sarabun", "IBMPlexSansThai", "NotoSansThai", "Leelawadee", "Thonburi", "Ayuthaya", "Tahoma"]
    family = None
    for name in prefs:
        for d in dirs:
            if not d.exists():
                continue
            for f in sorted(d.glob(f"*{name}*")):
                if f.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                    continue
                try:
                    font_manager.fontManager.addfont(str(f))
                    family = family or font_manager.FontProperties(fname=str(f)).get_name()
                except Exception:  # pragma: no cover - font problems must not break rendering
                    continue
            if family:
                break
        if family:
            break
    if not family:
        available = {font.name for font in font_manager.fontManager.ttflist}
        family = next((n for n in ('Sarabun', 'Noto Sans Thai', 'Leelawadee UI', 'Tahoma') if n in available), None)
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = [family or "DejaVu Sans", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    _FONT_READY = True


def _fmt(v, be=False) -> str:
    d = to_date(v) if v else None
    if not d:
        return ""
    if be:
        return f"{d.day:02d}-{TH_ABBR[d.month - 1]}-{(d.year + 543) % 100:02d}"
    return d.strftime("%d-%b-%y")


def _num(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f.is_integer() else f"{f:g}"


def gantt_handles(include_baseline=True, include_logic=True, include_deadline=False) -> list:
    h = [Patch(facecolor=C_NORMAL, label="Normal"), Patch(facecolor=C_CRITICAL, label="Critical"),
         Patch(facecolor=C_DONE, label="Completed"), Patch(facecolor=C_LOE, label="LOE"),
         Patch(facecolor=C_PROGRESS, alpha=0.6, label="Progress")]
    if include_baseline:
        h.append(Patch(facecolor="none", edgecolor=C_BASELINE, label="Baseline"))
    h += [plt.Line2D([], [], marker="D", color=C_NORMAL, ls="", ms=7, label="Milestone"),
          plt.Line2D([], [], marker="D", color=C_CRITICAL, ls="", ms=7, label="Critical milestone"),
          plt.Line2D([], [], color=C_WBS, lw=1.8, label="WBS summary"),
          plt.Line2D([], [], color=C_DD, ls="--", lw=1.3, label="Data date")]
    if include_logic:
        h.append(plt.Line2D([], [], color=C_LOGIC, lw=0.9, marker=">", ms=4, label="Logic"))
    if include_deadline:
        h.append(plt.Line2D([], [], color=C_CRITICAL, ls=":", lw=1.5, label="Must finish by"))
    return h


def draw_gantt(fig, ax_l, ax_r, data: dict, show_logic=False, fs: float = 8.0, be=False, cols=COLS,
               min_rows=None, x_range=None) -> None:
    """Draw the table (ax_l) and the bars (ax_r) for the rows of Service.gantt_rows().

    Caller owns figure, axes geometry, title and legend. fs = base font size in points (table text).
    be = Buddhist-era dates. min_rows keeps the row height constant when a page shows fewer rows.
    x_range = (date, date) fixes the visible time range (so several pages share one time scale)."""
    _setup_fonts()
    rows, proj = data["rows"], data["project"]
    n = len(rows)
    n_rows = max(n, int(min_rows or 0))
    ys = [n - i for i in range(n)]
    scale = fs / 8.0
    ax_l.set_xlim(0, 1)
    ax_l.set_ylim(n - n_rows + 0.2, n + 1.45)
    ax_l.axis("off")
    ax_w = ax_l.get_position().width * fig.get_figwidth() * 72.0      # table width in points
    keys = [c[1] for c in cols]
    i_name = keys.index("name")
    name_x, next_x = cols[i_name][2], cols[i_name + 1][2]

    # ---- left table ----------------------------------------------------------
    for label, _, x, ha in cols:
        ax_l.text(x, n + 0.8, label, ha=ha, va="center", fontsize=8.5 * scale, fontweight="bold", color="#404040")
    ax_l.plot([0, 1], [n + 0.5, n + 0.5], color="#7F7F7F", lw=0.8)
    ax_l.plot([1, 1], [n - n_rows + 0.2, n + 1.45], color="#7F7F7F", lw=0.8, clip_on=False)
    for i, r in enumerate(rows):
        y = ys[i]
        is_wbs = r["kind"] == "wbs"
        if is_wbs:
            for ax in (ax_l, ax_r):
                ax.axhspan(y - 0.5, y + 0.5, color="#EDEDED", zorder=0)
        indent = "      " * int(r.get("level") or 0)
        name = fit_text(str(r["name"]), (next_x - name_x) * ax_w - text_width_pt(indent, fs) - 6, fs, "bold" if is_wbs else "normal")
        if is_wbs:
            vals = {"code": r["code"], "name": name, "duration": _num(r.get("duration")), "start": _fmt(r.get("start"), be),
                    "finish": _fmt(r.get("finish"), be), "total_float": _num(r.get("total_float")), "predecessors": ""}
        else:
            vals = {"code": r["code"], "name": name, "duration": _num(r.get("duration")),
                    "start": _fmt(r.get("start"), be), "finish": _fmt(r.get("finish"), be),
                    "total_float": _num(r.get("total_float")), "predecessors": r.get("predecessors") or ""}
        for label, key, x, ha in cols:
            v = vals.get(key)
            if v is None or v == "":
                continue
            txt = (indent + str(v)) if key == "name" else str(v)
            fw = "bold" if is_wbs else "normal"
            color = "#111111" if is_wbs else ("#C00000" if (r.get("critical") and key in ("code", "total_float")) else "#222222")
            ax_l.text(x, y, txt, ha=ha, va="center", fontsize=fs, fontweight=fw, color=color)

    # ---- right bars ------------------------------------------------------------
    if x_range:
        x0, x1 = x_range
    else:
        x0, x1 = gantt_x_range(data)
    dd = to_date(proj["data_date"]) if proj.get("data_date") else None
    ax_r.set_xlim(mdates.date2num(x0), mdates.date2num(x1))
    ax_r.set_ylim(n - n_rows + 0.2, n + 1.45)
    ax_r.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
    ax_r.xaxis.set_major_formatter(mdates.DateFormatter("%d"))
    ax_r.xaxis.set_minor_locator(mdates.MonthLocator())
    ax_r.grid(True, which="major", axis="x", color="#E3E3E3", lw=0.5)
    ax_r.grid(True, which="minor", axis="x", color="#9E9E9E", lw=0.9)
    ax_r.tick_params(axis="y", left=False, labelleft=False)
    ax_r.tick_params(axis="x", labelsize=7.5 * scale, length=2)
    for s in ("top", "right", "left"):
        ax_r.spines[s].set_visible(False)
    sec = ax_r.secondary_xaxis("top")
    sec.xaxis.set_major_locator(mdates.MonthLocator())          # label at the 1st so partial edge months are still named

    def _month(x, pos):
        d = mdates.num2date(x).date()
        return f"{TH_ABBR[d.month - 1]} {d.year + 543}" if be else d.strftime("%b %Y")

    sec.xaxis.set_major_formatter(mticker.FuncFormatter(_month))
    sec.tick_params(labelsize=8.5 * scale, length=0, pad=3)
    for lbl in sec.xaxis.get_majorticklabels():
        lbl.set_horizontalalignment("left")
    for s in ("top", "right", "left"):
        sec.spines[s].set_visible(False)
    if dd and x0 <= dd <= x1:
        xd = mdates.date2num(dd) + 1
        ax_r.axvline(xd, color=C_DD, ls="--", lw=1.3, zorder=5)
        near_left = (xd - mdates.date2num(x0)) < 0.22 * (mdates.date2num(x1) - mdates.date2num(x0))   # keep the label off the table
        ax_r.text(xd + (3 if near_left else -3), n + 1.2, f"Data date {_fmt(dd, be)}", color=C_DD, fontsize=7.5 * scale,
                  va="center", ha="left" if near_left else "right", fontweight="bold")
    dl = to_date(proj["must_finish_by"]) if proj.get("must_finish_by") else None
    if dl and x0 <= dl <= x1:
        xs = mdates.date2num(dl) + 1
        dl_left = (xs - mdates.date2num(x0)) < 0.3 * (mdates.date2num(x1) - mdates.date2num(x0))
        ax_r.axvline(xs, color=C_CRITICAL, ls=":", lw=1.5, zorder=5)          # contractual / target finish
        ax_r.text(xs + (3 if dl_left else -3), n + 1.2, f"Must finish by {_fmt(dl, be)}", color=C_CRITICAL, fontsize=7.5 * scale,
                  va="center", ha="left" if dl_left else "right", fontweight="bold")

    row_by_code = {}
    for i, r in enumerate(rows):
        if r["kind"] != "activity":
            continue
        row_by_code[r["code"]] = i
        y = ys[i]
        s, f = to_date(r["start"]), to_date(r["finish"])
        if r.get("baseline"):
            b = r["baseline"]
            bs, bf = to_date(b["start"]), to_date(b["finish"])
            bw = (bf - bs).days + 1
            if bw <= 1:
                ax_r.plot(mdates.date2num(bs) + 0.5, y + 0.36, marker="D", ms=5, mfc="white", mec=C_BASELINE, mew=1.2, zorder=4)
            else:
                ax_r.add_patch(Rectangle((mdates.date2num(bs), y + 0.29), bw, 0.15, facecolor="none", edgecolor=C_BASELINE, lw=1.0, zorder=4))
        if r["type"] in ("start_milestone", "finish_milestone") or (r["duration"] or 0) == 0:
            ax_r.plot(mdates.date2num(s) + 0.5, y, marker="D", ms=7 * scale, color=(C_CRITICAL if r["critical"] else C_NORMAL), zorder=4)
            continue
        w = (f - s).days + 1
        color = C_CRITICAL if r["critical"] else (C_DONE if r["status"] == "completed" else (C_LOE if r["type"] == "loe" else C_NORMAL))
        ax_r.add_patch(Rectangle((mdates.date2num(s), y - 0.28), w, 0.56, facecolor=color, edgecolor="none", alpha=0.95, zorder=3))
        pct = float(r.get("pct") or 0)
        if 0 < pct < 100:
            ax_r.add_patch(Rectangle((mdates.date2num(s), y - 0.28), max(0.5, w * pct / 100), 0.56, facecolor=C_PROGRESS,
                                     edgecolor="none", alpha=0.6, zorder=3.5))
    for i, r in enumerate(rows):
        if r["kind"] == "wbs" and r.get("start") and r.get("finish"):
            s, f = to_date(r["start"]), to_date(r["finish"])
            xx = mdates.date2num(s)
            w = (f - s).days + 1
            y = ys[i]
            ax_r.plot([xx, xx + w], [y, y], color=C_WBS, lw=1.8, zorder=3, solid_capstyle="butt")
            ax_r.plot([xx, xx], [y - 0.28, y + 0.28], color=C_WBS, lw=1.8, zorder=3)
            ax_r.plot([xx + w, xx + w], [y - 0.28, y + 0.28], color=C_WBS, lw=1.8, zorder=3)
    if show_logic:
        for i, r in enumerate(rows):
            if r["kind"] != "activity" or not r.get("start"):
                continue
            for p in r.get("pred_detail") or []:
                j = row_by_code.get(p["code"])
                if j is None or not rows[j].get("start"):
                    continue
                y1, y2 = ys[j], ys[i]
                rt = p["type"]
                if rt == "SS":
                    xa, xb = to_date(rows[j]["start"]), to_date(r["start"])
                elif rt == "FF":
                    xa, xb = to_date(rows[j]["finish"]) + timedelta(days=1), to_date(r["finish"]) + timedelta(days=1)
                elif rt == "SF":
                    xa, xb = to_date(rows[j]["start"]), to_date(r["finish"]) + timedelta(days=1)
                else:
                    xa, xb = to_date(rows[j]["finish"]) + timedelta(days=1), to_date(r["start"])
                if y1 == y2:
                    continue
                ax_r.annotate("", xy=(mdates.date2num(xb), y2 - 0.3 if y2 < y1 else y2 + 0.3), xytext=(mdates.date2num(xa), y1),
                              arrowprops=dict(arrowstyle="-|>", color=C_LOGIC, lw=0.9, shrinkA=0, shrinkB=0, mutation_scale=9,
                                              connectionstyle="angle,angleA=0,angleB=90,rad=0"), zorder=2)


def gantt_x_range(data: dict):
    """Visible time range (x0, x1), shared by every page of a printed Gantt: all bar and baseline dates, the must-finish-by
    date, and 22 days on the right so the last month label and the deadline label stay inside the timeline."""
    dates = []
    for r in data["rows"]:
        for k in ("start", "finish"):
            if r.get(k):
                dates.append(to_date(r[k]))
        if r.get("baseline"):
            dates += [to_date(r["baseline"]["start"]), to_date(r["baseline"]["finish"])]
    if data["project"].get("must_finish_by"):
        dates.append(to_date(data["project"]["must_finish_by"]))
    if not dates:
        dates = [date.today()]
    return min(dates) - timedelta(days=3), max(dates) + timedelta(days=22)


def render_png(data: dict, path, show_logic: bool = False, dpi: int = 150, row_h: float = 0.27,
               width: float = 18.0, title: str | None = None, fs: float = 8.5) -> Path:
    """Render the rows from Service.gantt_rows() to a PNG file. Returns the path."""
    _setup_fonts()
    rows = data["rows"]
    proj = data["project"]
    n = len(rows)
    top_in, bottom_in, header_in = 0.95, 0.5, 0.38
    fig_h = top_in + bottom_in + header_in + max(1, n) * row_h
    fig = plt.figure(figsize=(width, fig_h), dpi=dpi)
    gs = fig.add_gridspec(1, 2, width_ratios=[0.47, 0.53], wspace=0.005, left=0.01, right=0.99,
                          top=1 - top_in / fig_h, bottom=bottom_in / fig_h)
    ax_l = fig.add_subplot(gs[0])
    ax_r = fig.add_subplot(gs[1], sharey=ax_l)
    draw_gantt(fig, ax_l, ax_r, data, show_logic=show_logic, fs=fs)

    n_act = sum(1 for r in rows if r["kind"] == "activity")
    n_crit = sum(1 for r in rows if r["kind"] == "activity" and r["critical"])
    dd = to_date(proj["data_date"]) if proj.get("data_date") else None
    sub = (f"Data date {_fmt(dd) or '-'}   |   Finish {_fmt(proj.get('finish'))}   |   Progress {proj.get('pct_complete', 0)}%"
           f"   |   Critical {n_crit}/{n_act} activities")
    if proj.get("baseline"):
        sub += f"   |   Baseline {proj['baseline']}: finish {_fmt(proj.get('baseline_finish'))}"
    fig.text(0.01, 1 - 0.3 / fig_h, f"{title or proj['name']}  —  Gantt Chart", fontsize=13, fontweight="bold", ha="left", va="center")
    fig.text(0.01, 1 - 0.64 / fig_h, sub, fontsize=9, color="#404040", ha="left", va="center")
    handles = gantt_handles(include_baseline=bool(proj.get("baseline")), include_logic=show_logic,
                           include_deadline=bool(proj.get("must_finish_by")))
    fig.legend(handles=handles, loc="lower left", ncol=11, fontsize=8, frameon=False, bbox_to_anchor=(0.01, 0.0), borderaxespad=0.2)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out), dpi=dpi, facecolor="white", bbox_inches="tight", pad_inches=0.15)
    plt.close(fig)
    return out
