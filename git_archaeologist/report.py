"""Render an :class:`Analysis` as a self-contained HTML page or a terminal summary.

The HTML has no external assets: charts are inline SVG and styling is inline CSS,
so the file can be emailed, attached to a PR or committed as-is.
"""
from __future__ import annotations

import html
from datetime import datetime
from typing import List

from .analysis import Analysis

_CSS = """
:root{--bg:#fafaf7;--card:#fff;--ink:#1d1d1b;--muted:#8a8a82;--line:#e6e4dc;
--accent:#2f6f6b;--hot:#d9582b;--bar:#c9c6b9}
@media (prefers-color-scheme:dark){:root{--bg:#161715;--card:#1f201e;--ink:#ecebe4;
--muted:#8f8f86;--line:#2e2f2b;--accent:#5fb3ab;--hot:#f0794d;--bar:#4a4a44}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:980px;margin:0 auto;padding:32px 16px 64px}
h1{font-size:28px;margin:0 0 4px;letter-spacing:-.01em}
h2{font-size:17px;margin:36px 0 12px}
.sub{color:var(--muted);margin:0 0 24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px}
.story p{margin:0 0 10px}.story p:last-child{margin:0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:20px 0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.kpi b{display:block;font-size:24px;line-height:1.2}.kpi span{color:var(--muted);font-size:13px}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:middle}
th{color:var(--muted);font-weight:500;font-size:12.5px}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
code{font:13px ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all}
.meter{display:inline-block;width:70px;height:7px;background:var(--line);border-radius:4px;
vertical-align:middle;margin-right:6px;overflow:hidden}
.meter i{display:block;height:100%;background:var(--hot)}
.row{display:grid;grid-template-columns:170px 1fr 150px;gap:10px;align-items:center;margin:7px 0}
.row .track{height:9px;background:var(--line);border-radius:5px;overflow:hidden}
.row .track i{display:block;height:100%;background:var(--accent)}
.row small{color:var(--muted)}
.badge{font-size:11px;padding:1px 7px;border-radius:9px;border:1px solid var(--line);
color:var(--muted);margin-left:6px}
svg{width:100%;height:auto;display:block}
svg text{fill:var(--muted);font-size:11px}
.grid{stroke:var(--line);stroke-width:1}.bar{fill:var(--bar)}.bar.hot{fill:var(--hot)}
.era{fill:var(--hot);opacity:.12}
footer{margin-top:40px;color:var(--muted);font-size:12.5px}
@media (max-width:620px){.row{grid-template-columns:1fr}}
"""


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _compact(n: float) -> str:
    if n >= 1_000_000:
        return "%.1fM" % (n / 1_000_000)
    if n >= 1_000:
        return "%.1fk" % (n / 1_000)
    return "%d" % n


def _timeline_svg(a: Analysis) -> str:
    width, height = 960, 240
    pad_l, pad_r, pad_t, pad_b = 52, 12, 14, 30
    plot_w, plot_h = width - pad_l - pad_r, height - pad_t - pad_b
    weeks = a.weeks
    n = len(weeks)
    step = plot_w / n
    bar_w = min(max(step - 0.6, 0.8), 28.0)
    peak = max((w.churn for w in weeks), default=0) or 1
    base_y = pad_t + plot_h

    parts: List[str] = [
        '<svg viewBox="0 0 %d %d" role="img" aria-label="Lines changed per week">' % (width, height)
    ]
    for frac in (0, 0.5, 1):
        y = base_y - plot_h * frac
        parts.append('<line class="grid" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>'
                     % (pad_l, width - pad_r, y, y))
        parts.append('<text x="%d" y="%.1f" text-anchor="end">%s</text>'
                     % (pad_l - 6, y + 4, _compact(peak * frac)))

    first_week = weeks[0].week_start
    hot = set()
    for era in a.eras:
        i0 = (era.start - first_week).days // 7
        i1 = (era.end - first_week).days // 7
        parts.append('<rect class="era" x="%.1f" y="%d" width="%.1f" height="%d"/>'
                     % (pad_l + i0 * step, pad_t, (i1 - i0 + 1) * step, plot_h))
        hot.update(range(i0, i1 + 1))

    for i, w in enumerate(weeks):
        if w.churn <= 0:
            continue
        h = plot_h * w.churn / peak
        x = pad_l + i * step + (step - bar_w) / 2
        cls = "bar hot" if i in hot else "bar"
        parts.append(
            '<rect class="%s" x="%.1f" y="%.1f" width="%.1f" height="%.1f">'
            "<title>Week of %s: +%d / -%d lines, %d commits</title></rect>"
            % (cls, x, base_y - h, bar_w, max(h, 1.0), w.week_start, w.added, w.deleted, w.commits)
        )

    ticks = min(6, n)
    for k in range(ticks):
        idx = round(k * (n - 1) / (ticks - 1)) if ticks > 1 else 0
        x = pad_l + idx * step + step / 2
        anchor = "start" if k == 0 and ticks > 1 else "end" if k == ticks - 1 and ticks > 1 else "middle"
        parts.append('<text x="%.1f" y="%d" text-anchor="%s">%s</text>'
                     % (x, height - 8, anchor, weeks[idx].week_start.strftime("%b %Y")))
    parts.append("</svg>")
    return "".join(parts)


def render_html(a: Analysis, repo_name: str, top: int = 15) -> str:
    """Return the full HTML report as a string."""
    name = _e(repo_name)
    out: List[str] = [
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        "<title>Git-Archaeologist: %s</title><style>%s</style></head><body><main>" % (name, _CSS),
        "<h1>%s</h1>" % name,
        '<p class="sub">%s to %s</p>'
        % (a.first_commit.strftime("%d %b %Y"), a.last_commit.strftime("%d %b %Y")),
        '<div class="card story">%s</div>' % "".join("<p>%s</p>" % _e(s) for s in a.story),
    ]

    kpis = [
        (_compact(a.total_commits), "commits"),
        (str(len(a.authors)), "authors (%d active)" % a.active_authors),
        (str(a.bus_factor), "bus factor"),
        (_compact(a.total_churn), "lines changed"),
        (str(len(a.files)), "files tracked"),
    ]
    out.append('<div class="kpis">%s</div>' % "".join(
        "<div class=\"kpi\"><b>%s</b><span>%s</span></div>" % (_e(v), _e(k)) for v, k in kpis))

    out.append("<h2>Activity timeline</h2><div class=\"card\">%s" % _timeline_svg(a))
    out.append('<small style="color:var(--muted)">Lines changed per week. '
               "Orange marks unusually busy stretches.</small></div>")

    out.append("<h2>Who holds the knowledge</h2><div class=\"card\">")
    for author in a.authors[:10]:
        badge = "" if author.active else '<span class="badge">quiet</span>'
        out.append(
            '<div class="row"><div>%s%s</div><div class="track"><i style="width:%.1f%%"></i></div>'
            "<small>%d%% &middot; %s commits</small></div>"
            % (_e(author.name), badge, author.share * 100, round(author.share * 100),
               _e("{:,}".format(author.commits)))
        )
    out.append("</div>")

    orphan_paths = {o.path for o in a.orphans}
    out.append("<h2>Riskiest files</h2><div class=\"card\"><table><thead><tr>"
               "<th>#</th><th>File</th><th class=\"n\">Commits</th><th class=\"n\">Authors</th>"
               "<th class=\"n\">Lines churned</th><th>Last touched</th><th>Risk</th></tr></thead><tbody>")
    for rank, f in enumerate(a.files[:top], start=1):
        badge = '<span class="badge">orphaned</span>' if f.path in orphan_paths else ""
        out.append(
            "<tr><td>%d</td><td><code>%s</code>%s</td><td class=\"n\">%d</td><td class=\"n\">%d</td>"
            "<td class=\"n\">%s</td><td>%s</td>"
            "<td><span class=\"meter\"><i style=\"width:%d%%\"></i></span>%d</td></tr>"
            % (rank, _e(f.path), badge, f.commits, f.author_count, _e("{:,}".format(f.churn)),
               f.last.strftime("%Y-%m-%d") if f.last else "", round(f.risk), round(f.risk))
        )
    out.append("</tbody></table>")
    out.append('<small style="color:var(--muted)">Risk = 35% commits + 35% lines churned + '
               "30% distinct authors (log-scaled, 0-100).</small></div>")

    if a.eras:
        out.append("<h2>Rewrite eras</h2><div class=\"card\"><table><thead><tr><th>Period</th>"
                   "<th>Kind</th><th class=\"n\">Added</th><th class=\"n\">Deleted</th>"
                   "<th class=\"n\">Commits</th><th>Hot files</th></tr></thead><tbody>")
        for e in a.eras:
            files = ", ".join("<code>%s</code>" % _e(p) for p, _ in e.top_files)
            out.append(
                "<tr><td>%s &rarr; %s</td><td>%s</td><td class=\"n\">%s</td><td class=\"n\">%s</td>"
                "<td class=\"n\">%d</td><td>%s</td></tr>"
                % (e.start, e.end, _e(e.label), _e("{:,}".format(e.added)),
                   _e("{:,}".format(e.deleted)), e.commits, files)
            )
        out.append("</tbody></table></div>")

    if a.orphans:
        out.append("<h2>Orphaned files</h2><div class=\"card\"><p style=\"margin-top:0\">"
                   "Mostly written by someone who has been quiet for %d+ days.</p><table><thead><tr>"
                   "<th>File</th><th>Main author</th><th class=\"n\">Their share</th>"
                   "<th>Last active</th></tr></thead><tbody>" % a.orphan_days)
        for o in a.orphans[:top]:
            out.append(
                "<tr><td><code>%s</code></td><td>%s</td><td class=\"n\">%d%%</td><td>%s</td></tr>"
                % (_e(o.path), _e(o.author), round(o.share * 100), o.last_active.strftime("%Y-%m-%d"))
            )
        out.append("</tbody></table></div>")

    out.append("<footer>Generated by Git-Archaeologist on %s.</footer></main></body></html>"
               % datetime.now().strftime("%d %b %Y"))
    return "".join(out)


def render_text(a: Analysis, repo_name: str, top: int = 10) -> str:
    """Return a plain-text summary for the terminal."""
    lines = ["Git-Archaeologist: %s" % repo_name, "=" * (18 + len(repo_name)), ""]
    lines += ["* " + s for s in a.story]
    lines += ["", "Top contributors"]
    for au in a.authors[:5]:
        lines.append("  %-24s %3d%%  %5d commits%s"
                     % (au.name[:24], round(au.share * 100), au.commits,
                        "" if au.active else "  (quiet)"))
    lines += ["", "Riskiest files", "  %4s %7s %7s %9s  %s" % ("risk", "commits", "authors", "churn", "file")]
    for f in a.files[:top]:
        path = f.path if len(f.path) <= 60 else "..." + f.path[-57:]
        lines.append("  %4d %7d %7d %9s  %s" % (round(f.risk), f.commits, f.author_count,
                                                 "{:,}".format(f.churn), path))
    if a.eras:
        lines += ["", "Rewrite eras"]
        for e in a.eras:
            lines.append("  %s -> %s  %-18s +%s / -%s" % (
                e.start, e.end, e.label, "{:,}".format(e.added), "{:,}".format(e.deleted)))
    return "\n".join(lines)
