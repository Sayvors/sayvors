"""Render the report snapshot as a self-contained, print-ready A4 page.

Pure string templating on purpose: no new template engine, no network, and
the same HTML is what gets stored, emailed as a link and printed to PDF.
Every value is escaped - the snapshot carries tenant-entered names.
"""
from __future__ import annotations

import html as _html


def _e(value) -> str:
    return _html.escape(str(value if value is not None else ""))


def _num(value) -> str:
    if value is None:
        return "&mdash;"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return _e(value)


def _pct(value) -> str:
    return f"{_e(value)}%" if value is not None else "&mdash;"


def _duration(seconds) -> str:
    if seconds is None:
        return "&mdash;"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def _grade_color(grade: str) -> str:
    return {
        "excellent": "#0f8a5f",
        "good": "#2f7d32",
        "fair": "#b26a00",
        "poor": "#b3223c",
    }.get(grade, "#3d1d6e")


def _kpi(label: str, value: str, note: str = "") -> str:
    return (
        "<div class='kpi'>"
        f"<div class='kpi-label'>{_e(label)}</div>"
        f"<div class='kpi-value'>{value}</div>"
        f"<div class='kpi-note'>{note}</div>"
        "</div>"
    )


_STYLE = """
@page { size: A4; margin: 16mm 14mm; }
* { box-sizing: border-box; }
body { margin: 0; font: 12px/1.55 -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; color: #1b1725; background: #fff; }
.brand { display: flex; align-items: baseline; justify-content: space-between; border-bottom: 2px solid #3d1d6e; padding-bottom: 10px; }
.brand-name { font-size: 18px; font-weight: 800; letter-spacing: -0.02em; color: #3d1d6e; }
.brand-sub { color: #6b6478; font-size: 11px; }
h1 { font-size: 24px; line-height: 1.2; margin: 18px 0 2px; letter-spacing: -0.02em; }
.period { color: #6b6478; font-size: 12px; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 18px 0; }
.kpi { border: 1px solid #e6e1ef; border-radius: 8px; padding: 10px 12px; }
.kpi-label { font-size: 9px; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; color: #8a8398; }
.kpi-value { font-size: 22px; font-weight: 800; margin-top: 4px; }
.kpi-note { font-size: 10px; color: #8a8398; }
h2 { font-size: 13px; margin: 20px 0 6px; color: #3d1d6e; text-transform: uppercase; letter-spacing: 0.08em; }
table { width: 100%; border-collapse: collapse; }
td { padding: 5px 0; border-bottom: 1px solid #f0edf5; vertical-align: top; }
td.k { color: #6b6478; width: 45%; }
td.v { text-align: right; font-weight: 600; }
.bar { height: 8px; border-radius: 4px; background: #f0edf5; overflow: hidden; display: flex; }
.bar span { height: 100%; }
.fix { padding: 6px 0 6px 12px; border-left: 3px solid #b26a00; margin: 6px 0; }
.muted { color: #8a8398; }
.badge { display: inline-block; border-radius: 999px; padding: 1px 8px; font-size: 9px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em; }
.footer { margin-top: 26px; border-top: 1px solid #e6e1ef; padding-top: 8px; font-size: 9.5px; color: #8a8398; }
"""


def render_report(snapshot: dict) -> str:
    """The full HTML document for one snapshot."""
    branch = snapshot.get("branch") or {}
    month = str(snapshot.get("month") or "")[:7]
    health = snapshot.get("health") or {}
    reviews = snapshot.get("reviews") or {}
    messaging = snapshot.get("messaging") or {}
    tickets = snapshot.get("tickets") or {}
    rank = snapshot.get("rank")
    steps = snapshot.get("next_steps") or []
    score = health.get("score")
    grade = health.get("grade") or ""

    sentiment = reviews.get("sentiment") or {}
    pos = int(sentiment.get("positive") or 0)
    neg = int(sentiment.get("negative") or 0)
    neu = int(sentiment.get("neutral") or 0)
    judged = pos + neg + neu or 1
    sentiment_bar = (
        "<div class='bar' aria-hidden>"
        f"<span style='width:{pos * 100 / judged:.1f}%;background:#0f8a5f'></span>"
        f"<span style='width:{neu * 100 / judged:.1f}%;background:#d9a400'></span>"
        f"<span style='width:{neg * 100 / judged:.1f}%;background:#b3223c'></span>"
        "</div>"
        f"<div class='muted' style='margin-top:4px'>{pos} positive &middot; {neu} neutral &middot; {neg} negative</div>"
    )

    kpis = "".join([
        _kpi(
            "Profile health",
            f"<span style='color:{_grade_color(grade)}'>{_num(score)}<span style='font-size:12px'> /100</span></span>",
            _e(grade.title()),
        ),
        _kpi(
            "Reviews this month",
            _num(reviews.get("count")),
            f"avg {_e(reviews.get('avg_rating') or '&mdash;')} stars",
        ),
        _kpi("Reply rate", _pct(reviews.get("reply_rate_pct")), f"{_num(reviews.get('replied'))} replied"),
        _kpi(
            "Messages handled",
            _num((messaging.get("messages_in") or 0) + (messaging.get("messages_out") or 0)),
            f"{_num(messaging.get('conversations_in'))} conversations",
        ),
    ])

    def row(key: str, value: str) -> str:
        return f"<tr><td class='k'>{_e(key)}</td><td class='v'>{value}</td></tr>"

    response_rows = "".join([
        row("Median first response", _duration(messaging.get("median_first_response_seconds"))),
        row(
            "Conversations answered",
            f"{_num(messaging.get('conversations_replied'))} / {_num(messaging.get('conversations_in'))}",
        ),
        row("Messages in", _num(messaging.get("messages_in"))),
        row("Messages out", _num(messaging.get("messages_out"))),
        row("Followers (end of month)", _num(messaging.get("followers_end"))),
    ])

    work_rows = "".join([
        row("Tickets opened", _num(tickets.get("opened"))),
        row("Tickets resolved", _num(tickets.get("resolved"))),
        row("Open now", _num(tickets.get("open_now"))),
        row("Overdue now", _num(tickets.get("overdue"))),
        row("Posts published", _num(snapshot.get("posts"))),
    ])

    visibility = ""
    if rank:
        visibility = (
            "<h2>Visibility on Maps</h2><table>"
            + row("Keyword", _e(rank.get("keyword")))
            + row("Average rank", f"#{_e(rank.get('avg_rank'))}")
            + row("Top-3 share", _pct(round((rank.get("top3_share") or 0) * 100)))
            + row("Found share", _pct(round((rank.get("found_share") or 0) * 100)))
            + row("Grid", f"{_e(rank.get('grid_size'))}&times;{_e(rank.get('grid_size'))}")
            + "</table>"
        )

    fixes = "".join(
        f"<div class='fix'>{_e(step)}</div>" for step in steps
    ) or "<p class='muted'>Every health check passes - keep the profile fresh with weekly posts.</p>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Sayvors report - {_e(branch.get('name'))} - {_e(month)}</title>
<style>{_STYLE}</style></head>
<body>
  <div class="brand">
    <span class="brand-name">Sayvors</span>
    <span class="brand-sub">Monthly location report</span>
  </div>

  <h1>{_e(branch.get("name") or "Your location")}</h1>
  <div class="period">{_e(month)} &middot; generated by Sayvors</div>

  <div class="kpis">{kpis}</div>

  <h2>Response health</h2>
  <table>{response_rows}</table>

  <h2>What customers said</h2>
  {sentiment_bar}

  {visibility}

  <h2>Work and content</h2>
  <table>{work_rows}</table>

  <h2>Do this next</h2>
  {fixes}

  <h2>How this report is made</h2>
  <p class="muted">Every figure comes from data Sayvors already stores for this location: the
  profile-health checks, your Google reviews, the messaging rollup, your rank-grid runs,
  your tickets and your published posts. No number is estimated; an empty section means
  there was no data that month, not zero performance.</p>

  <div class="footer">
    Sayvors &middot; {_e(month)} &middot; This report is private to your workspace.
    Download it again any time from Dashboard &rarr; Reports.
  </div>
</body>
</html>"""
