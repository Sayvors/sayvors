"""MCP Apps interactive widgets (`io.modelcontextprotocol/ui`).

Four read tools return their existing Markdown text unchanged for the model
and for clients that do not support MCP Apps, while also carrying bounded
``structuredContent`` for an inline HTML widget rendered by supporting hosts.
The HTML documents are static, self-contained (no network/CDN), use the host's
theme CSS variables when provided, and render every data value with
``textContent`` (never raw HTML).
"""
from __future__ import annotations

from typing import Any, Self

from mcp.server.apps import Apps

TODAY_BRIEF_URI = "ui://sayvors/today-brief.html"
RANK_GRID_URI = "ui://sayvors/rank-grid.html"
REVIEW_SENTIMENT_URI = "ui://sayvors/review-sentiment.html"
REPORT_SNAPSHOT_URI = "ui://sayvors/report-snapshot.html"

WIDGET_RESOURCE_BY_TOOL: dict[str, str] = {
    "sayvors_today_brief": TODAY_BRIEF_URI,
    "sayvors_local_rank_latest": RANK_GRID_URI,
    "sayvors_reviews_summary": REVIEW_SENTIMENT_URI,
    "sayvors_get_report": REPORT_SNAPSHOT_URI,
}
WIDGET_URIS: tuple[str, ...] = (
    TODAY_BRIEF_URI,
    RANK_GRID_URI,
    REVIEW_SENTIMENT_URI,
    REPORT_SNAPSHOT_URI,
)


class StructuredText(str):
    """Tool text output that also carries structured widget data."""

    structured_content: dict[str, Any]

    def __new__(cls, text: str, structured_content: dict[str, Any]) -> Self:
        instance = super().__new__(cls, text)
        instance.structured_content = structured_content
        return instance


def widget_text(text: str, structured_content: dict[str, Any]) -> StructuredText:
    return StructuredText(text, structured_content)


_BASE_CSS = r"""
:root{
  color-scheme: light dark;
  --fb-bg:#ffffff;--fb-bg2:#f6f7f9;--fb-fg:#171717;--fb-muted:#667085;--fb-faint:#98a2b3;
  --fb-line:rgba(16,24,40,.14);--fb-line2:rgba(16,24,40,.07);
  --fb-good:#067647;--fb-warn:#b54708;--fb-bad:#b42318;
  --bg:var(--color-background-primary,var(--fb-bg));
  --bg2:var(--color-background-secondary,var(--fb-bg2));
  --fg:var(--color-text-primary,var(--fb-fg));
  --muted:var(--color-text-secondary,var(--fb-muted));
  --faint:var(--color-text-tertiary,var(--fb-faint));
  --line:var(--color-border-secondary,var(--fb-line));
  --line2:var(--color-border-tertiary,var(--fb-line2));
  --good:var(--color-text-success,var(--fb-good));
  --warn:var(--color-text-warning,var(--fb-warn));
  --bad:var(--color-text-danger,var(--fb-bad));
  --accent:#6d4aff;
  --accent-soft:rgba(109,74,255,.10);
  --good-bg:rgba(22,163,74,.12);
  --warn-bg:rgba(245,158,11,.14);
  --bad-bg:rgba(220,38,38,.11);
  --radius:var(--border-radius-md,10px);
  --font:var(--font-sans,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif);
  --mono:var(--font-mono,ui-monospace,SFMono-Regular,Menlo,Consolas,monospace);
}
:root[data-theme="light"]{color-scheme:light}
:root[data-theme="dark"]{
  color-scheme:dark;
  --fb-bg:#111214;--fb-bg2:#181a1d;--fb-fg:#f2f4f7;--fb-muted:#98a2b3;--fb-faint:#7b8494;
  --fb-line:rgba(255,255,255,.16);--fb-line2:rgba(255,255,255,.08);
  --fb-good:#6ce9a6;--fb-warn:#fdb022;--fb-bad:#fda29b;--accent:#9b85ff;
  --good-bg:rgba(22,163,74,.18);--warn-bg:rgba(245,158,11,.18);--bad-bg:rgba(220,38,38,.18);
  --accent-soft:rgba(155,133,255,.16);
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    --fb-bg:#111214;--fb-bg2:#181a1d;--fb-fg:#f2f4f7;--fb-muted:#98a2b3;--fb-faint:#7b8494;
    --fb-line:rgba(255,255,255,.16);--fb-line2:rgba(255,255,255,.08);
    --fb-good:#6ce9a6;--fb-warn:#fdb022;--fb-bad:#fda29b;--accent:#9b85ff;
    --good-bg:rgba(22,163,74,.18);--warn-bg:rgba(245,158,11,.18);--bad-bg:rgba(220,38,38,.18);
    --accent-soft:rgba(155,133,255,.16);
  }
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{background:var(--bg);color:var(--fg);font-family:var(--font);font-size:12px;line-height:1.45;-webkit-font-smoothing:antialiased}
.wrap{display:flex;flex-direction:column;gap:10px;min-width:220px;padding:12px}
.head{display:flex;align-items:flex-start;justify-content:space-between;gap:10px}
.title{font-size:14px;font-weight:700;letter-spacing:-.01em;line-height:1.25;overflow-wrap:anywhere}
.sub{font-size:10.5px;color:var(--muted);line-height:1.35;margin-top:2px}
.pill{display:inline-flex;align-items:center;gap:4px;white-space:nowrap;border-radius:999px;padding:3px 8px;font-size:10px;font-weight:700;background:var(--bg2);color:var(--muted);border:1px solid var(--line2)}
.pill.good{background:var(--good-bg);color:var(--good);border-color:transparent}
.pill.warn{background:var(--warn-bg);color:var(--warn);border-color:transparent}
.pill.bad{background:var(--bad-bg);color:var(--bad);border-color:transparent}
.grid{display:grid;gap:8px;grid-template-columns:repeat(auto-fit,minmax(118px,1fr))}
.grid.two{grid-template-columns:repeat(auto-fit,minmax(220px,1fr))}
.stat{border:1px solid var(--line2);border-radius:8px;background:var(--bg2);padding:8px 10px;min-width:0}
.stat .k,.panel-title{font-size:9.5px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--faint);line-height:1.2}
.stat .v{font-size:18px;font-weight:700;line-height:1.15;margin-top:3px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.stat .s{font-size:10px;color:var(--muted);margin-top:2px;line-height:1.3;overflow-wrap:anywhere}
.stat.good{border-color:transparent;background:var(--good-bg)}
.stat.good .v{color:var(--good)}
.stat.warn{border-color:transparent;background:var(--warn-bg)}
.stat.warn .v{color:var(--warn)}
.stat.bad{border-color:transparent;background:var(--bad-bg)}
.stat.bad .v{color:var(--bad)}
.panel{border:1px solid var(--line2);border-radius:9px;background:var(--bg2);padding:9px 10px;min-width:0}
.panel-title{margin:0 0 5px}
.list{display:flex;flex-direction:column;gap:6px;margin:0;padding:0;list-style:none}
.list li{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;font-size:11px;line-height:1.35;min-width:0}
.list .main{min-width:0;overflow-wrap:anywhere}
.list .meta{flex-shrink:0;color:var(--muted);font-size:10px;text-align:right;line-height:1.35;overflow-wrap:anywhere}
.actions{display:flex;flex-wrap:wrap;gap:6px}
.btn{appearance:none;border:1px solid var(--line);background:var(--bg);color:var(--fg);font:inherit;font-size:10.5px;font-weight:600;border-radius:7px;padding:5px 9px;line-height:1.2;cursor:pointer;text-decoration:none}
.btn:hover{border-color:var(--accent)}
.btn:focus-visible,.heat-cell:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.fallback{white-space:pre-wrap;overflow-wrap:anywhere;font-family:var(--mono);font-size:10.5px;line-height:1.45;margin:0;padding:9px 10px;border:1px solid var(--line2);border-radius:8px;background:var(--bg2);color:var(--fg);max-height:360px;overflow:auto}
.fallback.err{border-color:var(--bad);color:var(--bad)}
.empty{padding:14px 10px;text-align:center;color:var(--muted);font-size:11px}
.banner{border-radius:8px;padding:8px 10px;font-size:11px;font-weight:600}
.banner.good{background:var(--good-bg);color:var(--good)}
.banner.info{background:var(--accent-soft);color:var(--fg)}
.bar{height:8px;border-radius:999px;overflow:hidden;display:flex;background:var(--line2)}
.bar>span{display:block;height:100%}
.seg-pos{background:#16a34a}.seg-neu{background:#94a3b8}.seg-neg{background:#dc2626}
.mini-bar{height:5px;border-radius:999px;background:var(--line2);overflow:hidden;margin-top:3px}
.mini-bar>span{display:block;height:100%;background:var(--accent);border-radius:999px}
.heat-wrap{max-width:380px}
.heat-grid{display:grid;gap:4px}
.heat-cell{aspect-ratio:1/1;border:0;border-radius:6px;display:flex;align-items:center;justify-content:center;font:inherit;font-size:10.5px;font-weight:700;cursor:pointer;min-width:0;padding:0;transition:transform .08s ease,box-shadow .08s ease}
.heat-cell:hover{transform:scale(1.05)}
.heat-cell.selected{box-shadow:0 0 0 2px var(--accent),0 0 0 4px var(--bg)}
.heat-1{background:#16a34a;color:#fff}.heat-2{background:#f59e0b;color:#1f2937}.heat-3{background:#f97316;color:#fff}.heat-4{background:#dc2626;color:#fff}
.heat-none{background:var(--line2);color:var(--muted)}
.heat-err{background:repeating-linear-gradient(45deg,var(--line2),var(--line2) 4px,transparent 4px,transparent 8px);color:var(--bad)}
.legend{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px;font-size:10px;color:var(--muted)}
.legend i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:4px;vertical-align:-1px}
.heat-detail{font-size:10.5px;color:var(--muted);min-height:15px;margin-top:6px}
.chips{display:flex;flex-wrap:wrap;gap:5px}
.chip{display:inline-flex;align-items:center;gap:4px;border-radius:999px;padding:2px 7px;font-size:10px;font-weight:600;background:var(--bg2);color:var(--muted);border:1px solid var(--line2)}
.dot{width:6px;height:6px;border-radius:999px;display:inline-block;flex-shrink:0}
.dot.good{background:#16a34a}.dot.warn{background:#f59e0b}.dot.bad{background:#dc2626}.dot.neutral{background:var(--faint)}
@media (max-width:420px){.wrap{padding:10px}.grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
"""

_BRIDGE_JS = r"""
(function () {
  "use strict";
  const pending = new Map();
  let nextId = 1;
  let render = null;
  let lastResult = null;
  let initialized = false;
  let sizeQueued = false;
  let hostCtx = null;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function fmtNum(value) {
    if (value === null || value === undefined || value === "") return "—";
    const num = Number(value);
    if (!Number.isFinite(num)) return String(value);
    try { return num.toLocaleString(); } catch (_) { return String(value); }
  }
  function pct(part, whole) {
    const wholeNum = Number(whole || 0);
    if (!wholeNum) return 0;
    return Math.round((Number(part || 0) / wholeNum) * 100);
  }
  function post(message) {
    try { window.parent.postMessage(message, "*"); } catch (_) {}
  }
  function request(method, params) {
    return new Promise(function (resolve, reject) {
      const id = nextId++;
      pending.set(id, { resolve: resolve, reject: reject });
      post({ jsonrpc: "2.0", id: id, method: method, params: params || {} });
    });
  }
  function notify(method, params) {
    post({ jsonrpc: "2.0", method: method, params: params || {} });
  }
  function respond(id, result) {
    post({ jsonrpc: "2.0", id: id, result: result || {} });
  }
  function errorText(params) {
    if (!params || !Array.isArray(params.content)) return "";
    return params.content
      .map(function (item) { return item && typeof item.text === "string" ? item.text : ""; })
      .filter(Boolean)
      .join("\n");
  }
  function applyHostContext(ctx) {
    if (!ctx || typeof ctx !== "object") return;
    hostCtx = Object.assign(hostCtx || {}, ctx);
    const root = document.documentElement;
    if (ctx.theme === "dark" || ctx.theme === "light") root.dataset.theme = ctx.theme;
    if (ctx.locale) root.lang = String(ctx.locale);
    if (ctx.styles && ctx.styles.variables && typeof ctx.styles.variables === "object") {
      Object.keys(ctx.styles.variables).forEach(function (key) {
        const value = ctx.styles.variables[key];
        if (typeof value === "string" && key.indexOf("--") === 0) {
          root.style.setProperty(key, value);
        }
      });
    }
    if (ctx.styles && ctx.styles.css && ctx.styles.css.fonts) {
      let style = document.getElementById("sayvors-host-fonts");
      if (!style) {
        style = document.createElement("style");
        style.id = "sayvors-host-fonts";
        document.head.appendChild(style);
      }
      style.textContent = String(ctx.styles.css.fonts);
    }
  }
  function sendSize() {
    if (!initialized) return;
    sizeQueued = false;
    const body = document.body;
    const root = document.documentElement;
    if (!body || !root) return;
    notify("ui/notifications/size-changed", {
      width: Math.ceil(Math.max(root.scrollWidth, body.scrollWidth)),
      height: Math.ceil(Math.max(root.scrollHeight, body.scrollHeight))
    });
  }
  function queueSize() {
    if (sizeQueued) return;
    sizeQueued = true;
    window.requestAnimationFrame(sendSize);
  }
  function showFallback(container, text, isError) {
    if (!container) return;
    container.replaceChildren();
    container.appendChild(el("pre", "fallback" + (isError ? " err" : ""), text || "No data returned."));
  }
  function applyResult() {
    if (!render || !lastResult) return;
    const structured = lastResult.structuredContent && typeof lastResult.structuredContent === "object"
      ? lastResult.structuredContent : null;
    try {
      render(structured, errorText(lastResult), lastResult.isError === true);
    } catch (err) {
      const root = document.getElementById("app");
      if (root) {
        root.replaceChildren(el("pre", "fallback err", "Widget render error: " + (err && err.message ? err.message : String(err))));
      }
    }
    queueSize();
  }
  function openLink(url) {
    if (typeof url !== "string" || !/^https?:\/\//i.test(url)) return;
    request("ui/open-link", { url: url }).catch(function () {
      try { window.open(url, "_blank", "noopener,noreferrer"); } catch (_) {}
    });
  }
  function handleMessage(event) {
    if (event.source !== window.parent) return;
    const data = event.data;
    if (!data || typeof data !== "object" || data.jsonrpc !== "2.0") return;
    if (typeof data.method === "string") {
      if (data.id !== undefined) {
        if (data.method === "ping" || data.method === "ui/resource-teardown") {
          respond(data.id, {});
        }
        return;
      }
      if (data.method === "ui/notifications/tool-result") {
        lastResult = data.params || {};
        applyResult();
      } else if (data.method === "ui/notifications/host-context-changed") {
        applyHostContext(data.params || {});
        queueSize();
      } else if (data.method === "ui/notifications/tool-cancelled") {
        const root = document.getElementById("app");
        const reason = data.params && data.params.reason ? ": " + data.params.reason : "";
        if (root) showFallback(root, "Tool call cancelled" + reason, false);
      }
      return;
    }
    if (data.id !== undefined && pending.has(data.id)) {
      const entry = pending.get(data.id);
      pending.delete(data.id);
      if (data.error) entry.reject(new Error(data.error.message || "Host request failed"));
      else entry.resolve(data.result || {});
    }
  }
  window.addEventListener("message", handleMessage);

  window.SayvorsWidget = {
    mount: function (fn) {
      render = fn;
      applyResult();
      queueSize();
    },
    openLink: openLink,
    el: el,
    fmtNum: fmtNum,
    pct: pct,
    showFallback: showFallback
  };

  (function handshake() {
    request("ui/initialize", {
      protocolVersion: "2026-01-26",
      appCapabilities: { availableDisplayModes: ["inline"] },
      appInfo: { name: "sayvors-mcp-app", version: "1.0.0" }
    }).then(function (result) {
      applyHostContext((result && result.hostContext) || {});
      notify("ui/notifications/initialized", {});
      initialized = true;
      queueSize();
    }).catch(function () {});
  })();

  if (typeof ResizeObserver !== "undefined" && document.body) {
    new ResizeObserver(queueSize).observe(document.body);
  }
  window.addEventListener("resize", queueSize);
})();
"""

_TODAY_BRIEF_SCRIPT = r"""
(function () {
  const W = window.SayvorsWidget;
  const el = W.el;
  const content = document.getElementById("content");
  const sub = document.getElementById("sub");
  const pill = document.getElementById("window-pill");

  function stat(label, value, hint, tone) {
    const box = el("div", "stat" + (tone ? " " + tone : ""));
    box.appendChild(el("div", "k", label));
    box.appendChild(el("div", "v", value));
    if (hint) box.appendChild(el("div", "s", hint));
    return box;
  }
  function actionButton(label, url, primary) {
    const button = el("button", "btn" + (primary ? " primary" : ""), label);
    button.type = "button";
    button.addEventListener("click", function () { W.openLink(url); });
    return button;
  }
  function render(data, text, isError) {
    if (!data) {
      sub.textContent = "Could not load brief";
      W.showFallback(content, text, isError);
      return;
    }
    if (data.window_hours) pill.textContent = data.window_hours + "h window";
    if (data.empty) {
      sub.textContent = "No brief data";
      W.showFallback(content, data.message || text, isError);
      return;
    }
    const reviews = data.reviews || {};
    const tickets = data.tickets || {};
    const inbox = data.inbox || {};
    const other = data.other || {};
    const links = data.links || {};
    sub.textContent = data.generated_at ? "As of " + new Date(data.generated_at).toLocaleString() : "What needs attention today";
    content.replaceChildren();

    const issues = Number(reviews.low_unreplied || 0) + Number(reviews.pending_replies || 0)
      + Number(reviews.failed_replies || 0) + Number(tickets.open || 0)
      + Number(inbox.unanswered || 0) + Number(inbox.failed_sends || 0)
      + Number(other.failed_requests || 0) + Number(other.pos_needs_reauth || 0)
      + Number(other.unread_alerts || 0);
    content.appendChild(el("div", "banner " + (issues ? "info" : "good"),
      issues ? "Items waiting for attention across reviews, tickets and inbox." : "All clear — nothing needs attention right now."));

    const grid = el("div", "grid");
    grid.appendChild(stat("New reviews", W.fmtNum(reviews.new), "Avg " + Number(reviews.avg_rating || 0).toFixed(2) + "/5", ""));
    grid.appendChild(stat("Low-rating unanswered", W.fmtNum(reviews.low_unreplied),
      W.fmtNum(reviews.pending_replies) + " pending · " + W.fmtNum(reviews.failed_replies) + " failed drafts",
      reviews.low_unreplied ? "warn" : "good"));
    grid.appendChild(stat("Open tickets", W.fmtNum(tickets.open),
      W.fmtNum(tickets.overdue) + " overdue · " + W.fmtNum(tickets.review_issues) + " review issues",
      tickets.overdue ? "warn" : (tickets.open ? "" : "good")));
    grid.appendChild(stat("Inbox waiting", W.fmtNum(inbox.unanswered),
      W.fmtNum(inbox.failed_sends) + " failed sends in window",
      inbox.failed_sends ? "bad" : (inbox.unanswered ? "warn" : "good")));
    content.appendChild(grid);

    const chips = el("div", "chips");
    function chip(label, value, tone) {
      const node = el("span", "chip");
      node.appendChild(el("span", "dot " + (tone || "neutral")));
      node.appendChild(document.createTextNode(label + ": " + W.fmtNum(value)));
      chips.appendChild(node);
    }
    if (reviews.new) chip("New reviews", reviews.new, "good");
    if (other.unread_alerts) chip("Unread alerts", other.unread_alerts, "warn");
    if (other.failed_requests) chip("Failed review requests", other.failed_requests, "bad");
    if (other.pos_needs_reauth) chip("Foodics reauth", other.pos_needs_reauth, "bad");
    if (chips.childNodes.length) content.appendChild(chips);

    const lowItems = reviews.low_unreplied_items || [];
    if (lowItems.length) {
      const panel = el("div", "panel");
      panel.appendChild(el("p", "panel-title", "Needs a reply"));
      const list = el("ul", "list");
      lowItems.forEach(function (item) {
        const li = el("li");
        const main = el("div", "main");
        main.appendChild(el("div", "", (item.reviewer || "Guest") + " · " + (item.rating || "?") + "★"));
        if (item.excerpt) {
          const excerpt = el("div", "meta", item.excerpt);
          excerpt.style.textAlign = "left";
          excerpt.style.marginTop = "2px";
          main.appendChild(excerpt);
        }
        li.appendChild(main);
        li.appendChild(el("span", "meta", item.when || ""));
        list.appendChild(li);
      });
      panel.appendChild(list);
      content.appendChild(panel);
    }

    const ticketItems = tickets.items || [];
    if (ticketItems.length) {
      const panel = el("div", "panel");
      panel.appendChild(el("p", "panel-title", "Open tickets"));
      const list = el("ul", "list");
      ticketItems.forEach(function (item) {
        const li = el("li");
        li.appendChild(el("div", "main", item.subject || "(no subject)"));
        li.appendChild(el("span", "meta", [item.severity, item.status, item.due ? "due " + item.due : ""].filter(Boolean).join(" · ")));
        list.appendChild(li);
      });
      panel.appendChild(list);
      content.appendChild(panel);
    }

    const actions = el("div", "actions");
    if (links.reviews) actions.appendChild(actionButton("Reviews", links.reviews, true));
    if (links.approvals) actions.appendChild(actionButton("Approvals", links.approvals));
    if (links.outbox) actions.appendChild(actionButton("Outbox", links.outbox));
    if (links.tickets) actions.appendChild(actionButton("Tickets", links.tickets));
    if (links.inbox) actions.appendChild(actionButton("Inbox", links.inbox));
    if (links.notifications) actions.appendChild(actionButton("Alerts", links.notifications));
    if (actions.childNodes.length) content.appendChild(actions);
  }
  W.mount(render);
})();
"""

_RANK_GRID_SCRIPT = r"""
(function () {
  const W = window.SayvorsWidget;
  const el = W.el;
  const content = document.getElementById("content");
  const stats = document.getElementById("stats");
  const title = document.getElementById("title");
  const sub = document.getElementById("sub");
  const keywordPill = document.getElementById("keyword-pill");

  function toneForRank(rank) {
    if (rank <= 3) return "heat-1";
    if (rank <= 10) return "heat-2";
    if (rank <= 20) return "heat-3";
    return "heat-4";
  }
  function render(data, text, isError) {
    if (!data) {
      sub.textContent = "No rank data";
      W.showFallback(content, text, isError);
      return;
    }
    if (data.empty) {
      title.textContent = "Local rank grid";
      sub.textContent = "No stored run";
      keywordPill.style.display = "none";
      W.showFallback(content, data.message || text, isError);
      return;
    }
    keywordPill.style.display = "inline-flex";
    title.textContent = data.location || "Local rank grid";
    sub.textContent = [data.status, data.source, data.created_at ? new Date(data.created_at).toLocaleString() : ""].filter(Boolean).join(" · ");
    keywordPill.textContent = data.keyword || "No keyword";
    content.replaceChildren();
    stats.replaceChildren();

    const statsGrid = el("div", "grid");
    function stat(label, value, hint) {
      const box = el("div", "stat");
      box.appendChild(el("div", "k", label));
      box.appendChild(el("div", "v", value));
      if (hint) box.appendChild(el("div", "s", hint));
      statsGrid.appendChild(box);
    }
    const avg = data.avg_rank === null || data.avg_rank === undefined ? "—" : Number(data.avg_rank).toFixed(2);
    const gridHint = data.grid_size ? data.grid_size + "×" + data.grid_size + " grid · " + W.fmtNum(data.radius_m) + " m" : "Stored run";
    const top3 = data.top3_share === null || data.top3_share === undefined ? "—" : Number(data.top3_share).toFixed(1) + "%";
    const found = data.found_share === null || data.found_share === undefined ? "—" : Number(data.found_share).toFixed(1) + "%";
    stat("Average rank", avg, gridHint);
    stat("Top-3 share", top3, "Points ranking 1–3");
    stat("Found share", found, "Visible in top 20");
    stat("Cost", W.fmtNum(data.cost_requests), "Requests used");
    stats.appendChild(statsGrid);

    const gridSize = Number(data.grid_size || 0);
    const heatWrap = el("div", "heat-wrap");
    if (gridSize > 0 && gridSize <= 15) {
      const byPos = {};
      (data.points || []).forEach(function (point) {
        if (!point) return;
        byPos[String(point.row) + ":" + String(point.col)] = point;
      });
      const heatGrid = el("div", "heat-grid");
      heatGrid.style.gridTemplateColumns = "repeat(" + gridSize + ", minmax(0, 1fr))";
      const detail = el("div", "heat-detail", "Select a cell to inspect its rank.");
      let selected = null;
      for (let row = 0; row < gridSize; row++) {
        for (let col = 0; col < gridSize; col++) {
          (function (r, c) {
            const point = byPos[String(r) + ":" + String(c)] || {};
            const failed = Boolean(point.error);
            const rank = point.rank === null || point.rank === undefined ? null : Number(point.rank);
            const cls = failed ? "heat-err" : (rank === null ? "heat-none" : toneForRank(rank));
            const label = failed ? "×" : (rank === null ? "·" : String(rank));
            const cell = el("button", "heat-cell " + cls, label);
            cell.type = "button";
            cell.title = "Row " + (r + 1) + ", col " + (c + 1) + (failed ? " · failed" : (rank === null ? " · not in top 20" : " · rank #" + rank));
            cell.addEventListener("click", function () {
              if (selected) selected.classList.remove("selected");
              selected = cell;
              cell.classList.add("selected");
              detail.textContent = "Row " + (r + 1) + " · Col " + (c + 1) + (failed ? " · lookup failed" : (rank === null ? " · not found in top 20" : " · rank #" + rank));
            });
            heatGrid.appendChild(cell);
          })(row, col);
        }
      }
      heatWrap.appendChild(heatGrid);
      const legend = el("div", "legend");
      [["heat-1", "Top 3"], ["heat-2", "4–10"], ["heat-3", "11–20"], ["heat-none", "Not found"], ["heat-err", "Failed"]].forEach(function (item) {
        const span = el("span");
        span.appendChild(el("i", item[0]));
        span.appendChild(document.createTextNode(item[1]));
        legend.appendChild(span);
      });
      heatWrap.appendChild(legend);
      heatWrap.appendChild(detail);
    } else {
      heatWrap.appendChild(el("div", "empty", "No valid grid stored for this run."));
    }
    content.appendChild(heatWrap);

    const competitors = data.competitors || [];
    if (competitors.length) {
      const panel = el("div", "panel");
      panel.appendChild(el("p", "panel-title", "Tracked competitors"));
      const chips = el("div", "chips");
      competitors.forEach(function (name) { chips.appendChild(el("span", "chip", name)); });
      panel.appendChild(chips);
      content.appendChild(panel);
    }
    const actions = el("div", "actions");
    if (data.links && data.links.dashboard) {
      const button = el("button", "btn primary", "Open Local Rank");
      button.type = "button";
      button.addEventListener("click", function () { W.openLink(data.links.dashboard); });
      actions.appendChild(button);
    }
    if (actions.childNodes.length) content.appendChild(actions);
  }
  W.mount(render);
})();
"""

_REVIEW_SENTIMENT_SCRIPT = r"""
(function () {
  const W = window.SayvorsWidget;
  const el = W.el;
  const content = document.getElementById("content");
  const sub = document.getElementById("sub");
  const period = document.getElementById("period");

  function render(data, text, isError) {
    if (!data) {
      sub.textContent = "No review data";
      W.showFallback(content, text, isError);
      return;
    }
    if (data.days) period.textContent = "Last " + data.days + " days";
    if (data.empty || !data.total) {
      sub.textContent = data.days ? "Last " + data.days + " days" : "Review health";
      W.showFallback(content, data.message || text || "No reviews in this period.", isError);
      return;
    }
    sub.textContent = data.location ? "Location: " + data.location : "Review health across locations";
    content.replaceChildren();

    const total = Number(data.total || 0);
    const average = Number(data.average_rating || 0);
    const top = el("div", "grid");
    function stat(label, value, hint, tone) {
      const box = el("div", "stat" + (tone ? " " + tone : ""));
      box.appendChild(el("div", "k", label));
      box.appendChild(el("div", "v", value));
      if (hint) box.appendChild(el("div", "s", hint));
      top.appendChild(box);
    }
    stat("Average rating", average.toFixed(2) + " / 5", W.fmtNum(total) + " reviews in window");
    const replyRate = Number(data.reply_rate_pct || 0);
    stat("Reply rate", replyRate + "%", W.fmtNum(data.replied || 0) + " replied", replyRate >= 80 ? "good" : (replyRate < 50 ? "warn" : ""));
    const prior = data.prior || {};
    let deltaText = "No prior reviews";
    let deltaHint = "Comparison window empty";
    if (prior.total) {
      const diff = total - Number(prior.total);
      deltaText = (diff >= 0 ? "+" : "") + diff + " reviews";
      deltaHint = "Rating " + Number(prior.average_rating || 0).toFixed(2) + " → " + average.toFixed(2);
    }
    stat("Vs prior window", deltaText, deltaHint);
    content.appendChild(top);

    const sentiment = data.sentiment || {};
    const pos = Number(sentiment.positive || 0);
    const neu = Number(sentiment.neutral || 0);
    const neg = Number(sentiment.negative || 0);
    const panel = el("div", "panel");
    panel.appendChild(el("p", "panel-title", "Sentiment split"));
    const bar = el("div", "bar");
    [["seg-pos", pos, "Positive"], ["seg-neu", neu, "Neutral"], ["seg-neg", neg, "Negative"]].forEach(function (item) {
      if (!item[1]) return;
      const segment = el("span", item[0]);
      segment.style.width = (item[1] / total * 100).toFixed(2) + "%";
      segment.title = item[2] + ": " + item[1];
      bar.appendChild(segment);
    });
    panel.appendChild(bar);
    const legend = el("div", "chips");
    legend.style.marginTop = "7px";
    [["Positive", pos, "good"], ["Neutral", neu, "neutral"], ["Negative", neg, "bad"]].forEach(function (item) {
      const chip = el("span", "chip");
      chip.appendChild(el("span", "dot " + item[2]));
      chip.appendChild(document.createTextNode(item[0] + ": " + W.fmtNum(item[1]) + " (" + W.pct(item[1], total) + "%)"));
      legend.appendChild(chip);
    });
    panel.appendChild(legend);
    content.appendChild(panel);

    const topics = data.topics || [];
    const problems = data.problems || [];
    if (topics.length || problems.length) {
      const cols = el("div", "grid two");
      function barList(titleText, rows, isProblem) {
        const box = el("div", "panel");
        box.appendChild(el("p", "panel-title", titleText));
        if (!rows.length) {
          box.appendChild(el("div", "empty", "None tagged"));
          return box;
        }
        const max = Math.max.apply(null, rows.map(function (r) { return Number(r.count || 0); }).concat([1]));
        rows.forEach(function (row) {
          const wrap = el("div");
          wrap.style.marginBottom = "6px";
          const line = el("div");
          line.style.display = "flex";
          line.style.justifyContent = "space-between";
          line.style.gap = "8px";
          line.style.fontSize = "11px";
          line.appendChild(el("span", "", row.name));
          const count = el("span", "", W.fmtNum(row.count));
          count.style.color = "var(--muted)";
          line.appendChild(count);
          wrap.appendChild(line);
          const track = el("div", "mini-bar");
          const fill = el("span");
          fill.style.width = Math.max(4, Number(row.count || 0) / max * 100).toFixed(1) + "%";
          if (isProblem) fill.style.background = "var(--bad)";
          track.appendChild(fill);
          wrap.appendChild(track);
          box.appendChild(wrap);
        });
        return box;
      }
      cols.appendChild(barList("Recurring topics", topics, false));
      cols.appendChild(barList("Top problems", problems, true));
      content.appendChild(cols);
    }

    const actions = el("div", "actions");
    if (data.links && data.links.dashboard) {
      const button = el("button", "btn primary", "Open Reviews");
      button.type = "button";
      button.addEventListener("click", function () { W.openLink(data.links.dashboard); });
      actions.appendChild(button);
    }
    if (actions.childNodes.length) content.appendChild(actions);
  }
  W.mount(render);
})();
"""

_REPORT_SNAPSHOT_SCRIPT = r"""
(function () {
  const W = window.SayvorsWidget;
  const el = W.el;
  const content = document.getElementById("content");
  const title = document.getElementById("title");
  const sub = document.getElementById("sub");
  const status = document.getElementById("status");

  function render(data, text, isError) {
    if (!data) {
      sub.textContent = "No report data";
      W.showFallback(content, text, isError);
      return;
    }
    if (data.empty) {
      title.textContent = "Monthly report";
      sub.textContent = "No stored snapshot";
      status.style.display = "none";
      W.showFallback(content, data.message || text, isError);
      return;
    }
    status.style.display = "inline-flex";
    title.textContent = (data.branch ? data.branch + " · " : "") + (data.month || "Monthly report");
    sub.textContent = ["v" + (data.version === undefined || data.version === null ? "—" : data.version), data.covers, data.generated_at ? new Date(data.generated_at).toLocaleString() : ""].filter(Boolean).join(" · ");
    status.textContent = data.status || "stored";
    status.className = "pill " + (data.status === "ready" ? "good" : "warn");
    content.replaceChildren();

    const highlights = el("div", "grid");
    if (data.health && data.health.score !== null && data.health.score !== undefined) {
      const score = Number(data.health.score);
      const box = el("div", "stat " + (score >= 80 ? "good" : (score < 60 ? "bad" : "warn")));
      box.appendChild(el("div", "k", "Profile health"));
      box.appendChild(el("div", "v", W.fmtNum(score) + " / 100"));
      if (data.health.grade) box.appendChild(el("div", "s", "Grade " + data.health.grade));
      highlights.appendChild(box);
    }
    if (data.reviews && data.reviews.count !== null && data.reviews.count !== undefined) {
      const box = el("div", "stat");
      box.appendChild(el("div", "k", "Reviews"));
      box.appendChild(el("div", "v", W.fmtNum(data.reviews.count)));
      const bits = [];
      if (data.reviews.avg_rating !== null && data.reviews.avg_rating !== undefined) bits.push("Avg " + Number(data.reviews.avg_rating).toFixed(2) + "/5");
      if (data.reviews.reply_rate_pct !== null && data.reviews.reply_rate_pct !== undefined) bits.push("Reply rate " + data.reviews.reply_rate_pct + "%");
      if (bits.length) box.appendChild(el("div", "s", bits.join(" · ")));
      highlights.appendChild(box);
    }
    if (highlights.childNodes.length) content.appendChild(highlights);

    const blocks = data.blocks || [];
    if (blocks.length) {
      const panel = el("div", "panel");
      panel.appendChild(el("p", "panel-title", "Stored snapshot"));
      const list = el("ul", "list");
      blocks.forEach(function (block) {
        const li = el("li");
        const main = el("div", "main");
        const label = el("div", "", block.label || block.key || "");
        label.style.fontWeight = "700";
        main.appendChild(label);
        if (block.summary) {
          const summary = el("div", "meta", block.summary);
          summary.style.textAlign = "left";
          summary.style.marginTop = "2px";
          main.appendChild(summary);
        }
        li.appendChild(main);
        list.appendChild(li);
      });
      panel.appendChild(list);
      content.appendChild(panel);
    } else {
      content.appendChild(el("div", "panel empty", "Snapshot has no stored metric blocks."));
    }

    const steps = data.next_steps || [];
    if (steps.length) {
      const panel = el("div", "panel");
      panel.appendChild(el("p", "panel-title", "Next steps"));
      const list = el("ul", "list");
      steps.forEach(function (step, index) {
        const li = el("li");
        const number = el("span", "chip", String(index + 1));
        li.appendChild(number);
        li.appendChild(el("div", "main", step));
        list.appendChild(li);
      });
      panel.appendChild(list);
      content.appendChild(panel);
    }

    const actions = el("div", "actions");
    if (data.links && data.links.dashboard) {
      const button = el("button", "btn primary", "Open Reports");
      button.type = "button";
      button.addEventListener("click", function () { W.openLink(data.links.dashboard); });
      actions.appendChild(button);
    }
    if (actions.childNodes.length) content.appendChild(actions);
  }
  W.mount(render);
})();
"""


def _page(title: str, body: str, script: str) -> str:
    return (
        "<!DOCTYPE html>"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{_BASE_CSS}</style></head>"
        f'<body><div id="app" class="wrap">{body}</div>'
        f"<script>{_BRIDGE_JS}\n{script}</script></body></html>"
    )


_TODAY_BRIEF_BODY = """
<div class="head">
  <div><div class="title">Today brief</div><div class="sub" id="sub">Loading…</div></div>
  <span class="pill" id="window-pill">24h window</span>
</div>
<div id="content"></div>
"""

_RANK_GRID_BODY = """
<div class="head">
  <div><div class="title" id="title">Local rank grid</div><div class="sub" id="sub">Loading…</div></div>
  <span class="pill" id="keyword-pill"></span>
</div>
<div id="stats"></div>
<div id="content"></div>
"""

_REVIEW_SENTIMENT_BODY = """
<div class="head">
  <div><div class="title">Review sentiment</div><div class="sub" id="sub">Loading…</div></div>
  <span class="pill" id="period"></span>
</div>
<div id="content"></div>
"""

_REPORT_SNAPSHOT_BODY = """
<div class="head">
  <div><div class="title" id="title">Monthly report</div><div class="sub" id="sub">Loading…</div></div>
  <span class="pill" id="status"></span>
</div>
<div id="content"></div>
"""


apps = Apps()
apps.add_html_resource(
    TODAY_BRIEF_URI,
    _page("Sayvors Today Brief", _TODAY_BRIEF_BODY, _TODAY_BRIEF_SCRIPT),
    name="sayvors_today_brief_widget",
    title="Sayvors Today Brief",
    description="Interactive daily brief card: reviews, tickets, inbox and alerts needing attention.",
    prefers_border=True,
)
apps.add_html_resource(
    RANK_GRID_URI,
    _page("Sayvors Rank Grid", _RANK_GRID_BODY, _RANK_GRID_SCRIPT),
    name="sayvors_rank_grid_widget",
    title="Sayvors Rank Grid",
    description="Interactive local rank-grid heatmap with cell details, shares and tracked competitors.",
    prefers_border=True,
)
apps.add_html_resource(
    REVIEW_SENTIMENT_URI,
    _page("Sayvors Review Sentiment", _REVIEW_SENTIMENT_BODY, _REVIEW_SENTIMENT_SCRIPT),
    name="sayvors_review_sentiment_widget",
    title="Sayvors Review Sentiment",
    description="Review health card: rating, reply rate, sentiment split, topics and problems.",
    prefers_border=True,
)
apps.add_html_resource(
    REPORT_SNAPSHOT_URI,
    _page("Sayvors Report Snapshot", _REPORT_SNAPSHOT_BODY, _REPORT_SNAPSHOT_SCRIPT),
    name="sayvors_report_snapshot_widget",
    title="Sayvors Report Snapshot",
    description="Monthly report snapshot card: health score, stored metrics and next steps.",
    prefers_border=True,
)


__all__ = [
    "RANK_GRID_URI",
    "REPORT_SNAPSHOT_URI",
    "REVIEW_SENTIMENT_URI",
    "TODAY_BRIEF_URI",
    "WIDGET_RESOURCE_BY_TOOL",
    "WIDGET_URIS",
    "StructuredText",
    "apps",
    "widget_text",
]
