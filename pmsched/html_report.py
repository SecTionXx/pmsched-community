"""Self-contained HTML Gantt report (no external assets, opens in any browser)."""
from __future__ import annotations

import html
from datetime import date, timedelta
from pathlib import Path

from .calendar import to_date

PX = 4  # pixels per day
COLS = [("ID", 70), ("Activity", 330), ("Dur", 46), ("Start", 86), ("Finish", 86), ("TF", 44)]
LEFT_W = sum(w for _, w in COLS)


def _esc(v) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def _d(v):
    return to_date(v) if v else None


def _fmt(v, f="%d-%b-%y") -> str:
    d = _d(v)
    return d.strftime(f) if d else ""


def _num(v):
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f.is_integer() else f"{f:g}"


def _scurve_svg(compare: dict) -> str:
    """Planned cumulative % (from the baseline) by week + the current actual point."""
    acts = [a for a in compare["activities"] if a["baseline_start"] and a["baseline_finish"]]
    tot = sum(float(a.get("duration") or 0) for a in acts)
    if tot <= 0:
        return ""
    t0 = min(_d(a["baseline_start"]) for a in acts)
    t1 = max(_d(a["baseline_finish"]) for a in acts)
    t0 -= timedelta(days=t0.weekday())

    def planned_at(d: date) -> float:
        s = 0.0
        for a in acts:
            bs, bf = _d(a["baseline_start"]), _d(a["baseline_finish"])
            span = (bf - bs).days + 1
            frac = 1.0 if d >= bf else (0.0 if d < bs else ((d - bs).days + 1) / span)
            s += float(a.get("duration") or 0) * frac
        return round(s / tot * 100, 1)

    weeks = []
    w = t0
    while w <= t1 + timedelta(days=6):
        weeks.append(w)
        w += timedelta(days=7)
    W, H, pad = 680, 260, 40
    n = len(weeks)

    def X(i):
        return pad + i * (W - 2 * pad) / max(1, n - 1)

    def Y(p):
        return H - pad - p / 100 * (H - 2 * pad)

    pts = " ".join(f"{X(i):.1f},{Y(planned_at(w + timedelta(days=6))):.1f}" for i, w in enumerate(weeks))
    dd = _d(compare["data_date"])
    parts = [f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px" xmlns="http://www.w3.org/2000/svg">',
             '<rect x="0" y="0" width="100%" height="100%" fill="#fff"/>']
    for p in (0, 25, 50, 75, 100):
        parts.append(f'<line x1="{pad}" x2="{W - pad}" y1="{Y(p):.1f}" y2="{Y(p):.1f}" stroke="#e5e7eb"/>'
                     f'<text x="{pad - 6}" y="{Y(p) + 4:.1f}" font-size="11" text-anchor="end" fill="#6b7280">{p}%</text>')
    for i, w in enumerate(weeks):
        if i % 2 == 0:
            parts.append(f'<text x="{X(i):.1f}" y="{H - pad + 16}" font-size="10" text-anchor="middle" fill="#6b7280">{w.strftime("%d/%m")}</text>')
    parts.append(f'<polyline fill="none" stroke="#4472C4" stroke-width="2" points="{pts}"/>')
    parts.append('<rect x="0" y="0" width="100%" height="100%" fill="none"/>')
    if dd:
        if t0 <= dd <= t1 + timedelta(days=6):
            frac = (dd - t0).days / 7
            xd = pad + frac * (W - 2 * pad) / max(1, n - 1)
        else:
            xd = pad
        act = compare.get("earned_pct")
        if act is not None:
            parts.append(f'<circle cx="{xd:.1f}" cy="{Y(act):.1f}" r="5" fill="#c00000"/>'
                         f'<text x="{xd + 8:.1f}" y="{Y(act) - 8:.1f}" font-size="11" fill="#c00000">Actual {act}% ({dd.strftime("%d-%b-%y")})</text>')
    parts.append(f'<text x="{W - pad}" y="{pad - 10}" font-size="11" text-anchor="end" fill="#4472C4">■ Planned (baseline {compare["baseline"]})</text>')
    parts.append("</svg>")
    return "".join(parts)


def render_html(data: dict, path, show_logic: bool = False, compare: dict | None = None, title: str | None = None) -> Path:
    rows = data["rows"]
    proj = data["project"]
    dates = [_d(r[k]) for r in rows for k in ("start", "finish") if r.get(k)]
    dates += [_d(r["baseline"][k]) for r in rows if r.get("baseline") for k in ("start", "finish") if r["baseline"].get(k)]
    t1 = max(dates) if dates else date.today()
    t0 = (min(dates) if dates else date.today()) - timedelta(days=2)
    t0 -= timedelta(days=t0.weekday())  # Monday
    ndays = (t1 - t0).days + 1 + 4
    dd = _d(proj.get("data_date"))
    n_act = sum(1 for r in rows if r["kind"] == "activity")
    n_crit = sum(1 for r in rows if r["kind"] == "activity" and r["critical"])

    # month header cells
    months, w = [], t0
    end = t0 + timedelta(days=ndays)
    while w < end:
        m_start = w.replace(day=1)
        m_end = (m_start + timedelta(days=32)).replace(day=1)
        seg_end = min(m_end, end)
        months.append((m_start, (seg_end - w).days))
        w = seg_end
    weeks = []
    w = t0
    while w < t0 + timedelta(days=ndays):
        seg = min(7, ndays - (w - t0).days)
        weeks.append((w, seg))
        w += timedelta(days=7)

    def pos(d):
        return (d - t0).days / ndays * 100

    def width(s, f):
        return ((f - s).days + 1) / ndays * 100

    def px(v):
        return f"{v:.3f}%"

    out = []
    out.append('<!doctype html><html lang="th"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">')
    out.append(f"<title>{_esc(proj['name'])} – Gantt</title>")
    out.append(f"""<style>
body{{font-family:-apple-system,"Sarabun","IBM Plex Sans Thai","Thonburi","Leelawadee UI",sans-serif;margin:0;background:#f6f7f9;color:#1f2937}}
.head{{padding:14px 20px 12px;background:#fff;border-bottom:1px solid #e5e7eb}}
.head h1{{margin:0;font-size:20px}} .head .sub{{color:#6b7280;font-size:13px;margin-top:4px}}
.cards{{display:flex;gap:10px;flex-wrap:wrap;margin-top:10px}}
.card{{background:#f3f4f6;border-radius:8px;padding:6px 12px;min-width:110px}} .card b{{display:block;font-size:17px}} .card span{{font-size:11px;color:#6b7280}}
.legend{{display:flex;gap:14px;flex-wrap:wrap;margin-top:10px;font-size:12px;color:#374151}} .legend i{{display:inline-block;width:14px;height:10px;border-radius:2px;margin-right:5px;vertical-align:middle}}
.wrap{{overflow:auto;margin:12px;border:1px solid #e5e7eb;background:#fff;border-radius:6px;max-height:calc(100vh - 260px)}}
.inner{{position:relative;display:inline-block;min-width:100%}}
*{{box-sizing:border-box}}
table{{border-collapse:separate;border-spacing:0;font-size:12px}}
th,td{{white-space:nowrap;padding:0 8px;height:27px;border-bottom:1px solid #f1f1f1;background:#fff}}
thead th{{position:sticky;top:0;background:#f9fafb;z-index:4;border-bottom:1px solid #d1d5db;font-weight:600;text-align:left}}
thead tr:nth-child(2) th{{top:27px}}
th.l,td.l{{position:sticky;z-index:3}} th.l{{z-index:5}}
td.l{{border-right:1px solid #f3f4f6}}
""")
    for i, (_, wpx) in enumerate(COLS, start=1):
        out.append(f".gantt th:nth-child({i}),.gantt td:nth-child({i}){{left:{sum(w for _, w in COLS[:i-1])}px;width:{wpx}px;min-width:{wpx}px;max-width:{wpx}px;overflow:hidden;text-overflow:ellipsis}}")
    out.append(f"""
.gantt{{width:100%}}
.gantt td.tl{{position:relative;padding:0;width:auto;min-width:{ndays * PX}px;background-image:linear-gradient(to right,#f3f4f6 0,#f3f4f6 calc(100% - 1px),#e5e7eb calc(100% - 1px));background-repeat:repeat-x;background-size:{100 * 7 / ndays:.4f}% 100%}}
.gantt th.tlh{{position:sticky;padding:0;width:auto;min-width:{ndays * PX}px;overflow:hidden}}
.hdr{{position:relative;height:25px}} .mon{{position:absolute;top:2px;font-weight:600;font-size:12px;padding-left:4px;border-left:1px solid #d1d5db;white-space:nowrap}}
.wk{{position:absolute;bottom:2px;font-size:10px;color:#6b7280;text-align:center;border-left:1px solid #e5e7eb;font-weight:400;white-space:nowrap;overflow:hidden}}.bar{{position:absolute;top:6px;height:14px;border-radius:2px;background:#4472C4;z-index:2;min-width:3px}} .bar.crit{{background:#c00000}} .bar.done{{background:#548235}} .bar.loe{{background:#ed7d31}}
.prog{{position:absolute;left:0;top:0;bottom:0;background:#1f2937;opacity:.55;border-radius:2px 0 0 2px}}
.base{{position:absolute;top:2px;height:5px;border:1px solid #595959;z-index:2;min-width:3px}} .msb{{position:absolute;top:3px;width:7px;height:7px;border:1px solid #595959;transform:rotate(45deg);z-index:2}}
.ms{{position:absolute;top:8px;width:10px;height:10px;transform:rotate(45deg);background:#4472C4;z-index:3;margin-left:-5px}} .ms.crit{{background:#c00000}}
.sum{{position:absolute;top:12px;height:3px;background:#111;z-index:2}} .sum::before,.sum::after{{content:"";position:absolute;top:-4px;width:2px;height:11px;background:#111}} .sum::before{{left:0}} .sum::after{{right:0}}
tr.wbs td{{background:#ededed;font-weight:700}} tr.wbs td.tl{{background-color:#ededed}}
.dd{{position:absolute;top:0;bottom:0;border-left:2px dashed #00b050;z-index:3}}
.ddl{{position:absolute;top:2px;font-size:11px;color:#00804a;font-weight:700;white-space:nowrap;background:#f9fafb;padding:0 4px;border-radius:3px}}
h2{{font-size:15px;margin:18px 20px 6px}} .tbl{{margin:0 20px 20px;border:1px solid #e5e7eb;border-radius:6px;background:#fff;overflow:auto}}
.tbl table{{font-size:12px}} .tbl th{{background:#f9fafb;text-align:left;padding:6px 10px;border-bottom:1px solid #d1d5db;position:static}} .tbl td{{padding:5px 10px}}
.late{{color:#c00000;font-weight:600}} .early{{color:#548235;font-weight:600}}
.sc{{margin:0 20px 24px;border:1px solid #e5e7eb;border-radius:6px;background:#fff;padding:12px;max-width:{680 + 24}px}}
footer{{color:#9ca3af;font-size:11px;margin:0 20px 20px}}
</style></head><body>""")
    # header
    out.append('<div class="head">')
    out.append(f"<h1>{_esc(title or proj['name'])} — Gantt Chart</h1>")
    out.append(f'<div class="sub">{_esc(proj.get("description") or "")}{" · " if proj.get("description") else ""}Status: {_esc(proj.get("status"))} · Critical path method: {_esc(proj.get("critical_method") or "").replace("_", " ")}</div>')
    out.append('<div class="cards">')
    for label, val in [("Data date", _fmt(dd)), ("Start", _fmt(proj.get("start"))), ("Finish", _fmt(proj.get("finish"))),
                       ("Duration (workdays)", _num(proj.get("duration_workdays"))), ("Progress", f"{proj.get('pct_complete', 0)}%"),
                       ("Critical", f"{n_crit} / {n_act}"), ("Activities", str(n_act)),
                       ("Baseline finish", _fmt(proj.get("baseline_finish")) if proj.get("baseline") else "—")]:
        out.append(f'<div class="card"><b>{_esc(val if val not in (None, "") else "—")}</b><span>{_esc(label)}</span></div>')
    out.append("</div>")
    out.append('<div class="legend">'
               '<span><i style="background:#4472C4"></i>Normal</span><span><i style="background:#c00000"></i>Critical</span>'
               '<span><i style="background:#548235"></i>Completed</span><span><i style="background:#ed7d31"></i>LOE</span>'
               '<span><i style="background:#1f2937;opacity:.6"></i>Progress</span><span><i style="border:1px solid #8c8c8c;height:5px"></i>Baseline</span>'
               '<span><i style="background:#111;height:3px"></i>WBS summary</span><span><i style="border-left:2px dashed #00b050;width:2px;height:14px"></i>Data date</span>'
               '<span>Scroll ตารางเพื่อดูเดือนถัดไป · TF = Total Float (วันทำการ)</span></div></div>')
    # gantt table
    out.append('<div class="wrap"><div class="inner"><table class="gantt"><thead>')
    out.append("<tr>" + "".join(f'<th class="l">{_esc(c)}</th>' for c, _ in COLS))
    out.append(f'<th class="tlh"><div class="hdr">' + "".join(
        f'<div class="mon" style="left:{px(pos(m_start))}">{_esc(m_start.strftime("%B %Y"))}</div>' for m_start, _ in months) + "</div></th></tr>")
    out.append("<tr>" + "".join('<th class="l"></th>' for _ in COLS))
    out.append('<th class="tlh"><div class="hdr">' + "".join(
        f'<div class="wk" style="left:{px(pos(w))};width:{px(seg / ndays * 100)}">{w.strftime("%d/%m")}</div>' for w, seg in weeks)
        + (f'<div class="ddl" style="left:calc({px(pos(dd))} + (100% / {ndays}))">Data date {_fmt(dd)} ▾</div>' if (dd and t0 <= dd <= t0 + timedelta(days=ndays)) else "")
        + "</div></th></tr>")
    out.append("</tr></thead><tbody>")
    for r in rows:
        if r["kind"] == "wbs":
            s, f = _d(r.get("start")), _d(r.get("finish"))
            bar = f'<div class="sum" style="left:{px(pos(s))};width:{px(width(s, f))}"></div>' if s and f else ""
            lvl = int(r.get("level") or 0)
            out.append(f'<tr class="wbs"><td class="l">{_esc(r["code"])}</td><td class="l">{_esc("　" * lvl + r["name"])}</td>'
                       f'<td class="l" style="text-align:right">{_num(r.get("duration"))}</td><td class="l">{_fmt(r.get("start"))}</td><td class="l">{_fmt(r.get("finish"))}</td>'
                       f'<td class="l" style="text-align:right">{_num(r.get("total_float"))}</td><td class="tl">{bar}</td></tr>')
            continue
        s, f = _d(r["start"]), _d(r["finish"])
        lvl = int(r.get("level") or 0)
        cls = "crit" if r["critical"] else ("done" if r["status"] == "completed" else ("loe" if r["type"] == "loe" else ""))
        parts = []
        day_px = f"calc(100% / {ndays})"
        if r.get("baseline"):
            bs, bf = _d(r["baseline"]["start"]), _d(r["baseline"]["finish"])
            if (bf - bs).days >= 1:
                parts.append(f'<div class="base" style="left:{px(pos(bs))};width:{px(width(bs, bf))}" title="Baseline {_fmt(bs)} → {_fmt(bf)}"></div>')
            else:
                parts.append(f'<div class="msb" style="left:calc({px(pos(bs))} + {day_px} / 2)" title="Baseline milestone {_fmt(bs)}"></div>')
        if r["type"] in ("start_milestone", "finish_milestone") or (r["duration"] or 0) == 0:
            parts.append(f'<div class="ms {"crit" if r["critical"] else ""}" style="left:calc({px(pos(s))} + {day_px} / 2)" title="{_esc(r["code"])} {_esc(r["name"])} {_fmt(s)}"></div>')
        else:
            pct = float(r.get("pct") or 0)
            prog = f'<div class="prog" style="width:{pct:.1f}%"></div>' if 0 < pct < 100 else ""
            parts.append(f'<div class="bar {cls}" style="left:{px(pos(s))};width:{px(width(s, f))}" title="{_esc(r["code"])} {_esc(r["name"])} · {_fmt(s)} → {_fmt(f)} · {_num(r.get("duration"))}d · {pct:g}%">{prog}</div>')
        tf = r.get("total_float")
        tf_cls = ' class="late"' if (tf is not None and tf < 0) else ""
        out.append(f'<tr><td class="l" style="{"color:#c00000;font-weight:600" if r["critical"] else ""}">{_esc(r["code"])}</td>'
                   f'<td class="l" title="{_esc(r["name"])}">{_esc("　" * lvl + r["name"])}</td><td class="l" style="text-align:right">{_num(r.get("duration"))}</td>'
                   f'<td class="l">{_fmt(s)}</td><td class="l">{_fmt(f)}</td><td class="l"{tf_cls} style="text-align:right">{_num(tf)}</td><td class="tl">{"".join(parts)}</td></tr>')
    out.append("</tbody></table>")
    if dd and t0 <= dd <= t0 + timedelta(days=ndays):
        frac = (pos(dd) + 50 / ndays) / 100
        out.append(f'<div class="dd" style="left:calc({LEFT_W}px + {px(pos(dd))})"></div>')
        out.append(f"<script>(function(){{var t=document.querySelector('table.gantt'),i=document.querySelector('.inner'),d=document.querySelector('.dd');"
                   f"if(!t||!d||!i)return;var rs=t.tBodies[0].rows,c=rs[rs.length-1].cells[{len(COLS)}];"
                   f"var b=c.getBoundingClientRect();d.style.left=(b.left-i.getBoundingClientRect().left+b.width*{frac:.5f})+'px';}})();</script>")
    out.append("</div></div>")
    # baseline comparison
    if compare:
        items = sorted([a for a in compare["activities"] if a.get("finish_variance") not in (None, 0)],
                       key=lambda a: -abs(a["finish_variance"]))
        out.append("<h2>Baseline variance (finish)</h2>")
        out.append(f'<div class="tbl"><table><tr><th>ID</th><th>Activity</th><th>Baseline finish</th><th>Current finish</th><th>Finish var (wd)</th>'
                   f'<th>Baseline start</th><th>Current start</th><th>Start var (wd)</th><th>Baseline %</th><th>Current %</th></tr>')
        for a in items[:60]:
            v = a["finish_variance"]
            cls = "late" if (v is not None and v > 0) else ("early" if (v is not None and v < 0) else "")
            out.append(f'<tr><td>{_esc(a["code"])}</td><td>{_esc(a["name"])}</td><td>{_fmt(a["baseline_finish"])}</td><td>{_fmt(a["finish"])}</td>'
                       f'<td class="{cls}">{_num(v)}</td><td>{_fmt(a["baseline_start"])}</td><td>{_fmt(a["start"])}</td><td>{_num(a.get("start_variance"))}</td>'
                       f'<td>{_num(a.get("baseline_pct"))}%</td><td>{_num(a.get("pct"))}%</td></tr>')
        spi = compare.get("spi")
        spi_txt = f" · SPI (earned/planned) {spi}" if spi is not None else ""
        out.append(f'</table><div style="padding:6px 10px;font-size:12px;color:#6b7280">Project finish variance: {_num(compare.get("project_finish_variance"))} workdays · '
                   f'Late {compare["counts"]["late"]} / on time {compare["counts"]["on_time"]} / early {compare["counts"]["early"]}{spi_txt}</div></div>')
        svg = _scurve_svg(compare)
        if svg:
            out.append(f"<h2>S-curve (baseline vs actual)</h2><div class='sc'>{svg}</div>")
    out.append(f'<footer>Generated by pmsched {date.today().strftime("%Y-%m-%d %H:%M")} · data date {_fmt(dd)}</footer></body></html>')
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(out), encoding="utf-8")
    return out_path
