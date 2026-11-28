// Minimal UI: company list + summaries, updated live over the WebSocket.
// All text is inserted with textContent (never innerHTML) so transcript text can't inject markup.
const $ = (id) => document.getElementById(id);
let current = null;

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function list(items) { const ul = el("ul"); items.forEach((i) => ul.appendChild(el("li", i))); return ul; }
function section(card, title, node) { card.appendChild(el("h4", title)); card.appendChild(node); }

function renderSummary(s) {
  const c = el("div", null, "card");
  c.appendChild(el("h3", `${s.company} (${s.nse_symbol}) · ${s.quarter}`));
  const meta = el("div", `Call date ${s.call_date} · ${s.source} · ${s.model} · `, "meta");
  if (s.source_url && s.source_url.startsWith("http")) {
    const a = el("a", "transcript"); a.href = s.source_url; a.target = "_blank"; a.rel = "noopener"; meta.appendChild(a);
  }
  c.appendChild(meta);
  if (s.tldr.length) section(c, "TL;DR", list(s.tldr));
  if (s.management_commentary.length) section(c, "Management commentary", list(s.management_commentary));
  if (s.guidance.length) section(c, "Guidance / outlook", list(s.guidance));
  if (s.segment_performance.length)
    section(c, "Segments", list(s.segment_performance.map((x) => `${x.segment}: ${x.notes}`)));
  if (s.key_metrics.length) {
    const t = el("table");
    s.key_metrics.forEach((m) => {
      const r = el("tr"); r.append(el("td", m.metric), el("td", m.value), el("td", m.context)); t.appendChild(r);
    });
    section(c, "Key numbers", t);
  }
  if (s.notable_qa.length) {
    const box = el("div");
    s.notable_qa.forEach((q) => {
      const d = el("div", null, "qa");
      d.append(el("div", `Q (${q.asked_by}): ${q.question}`), el("div", `A: ${q.answer}`));
      box.appendChild(d);
    });
    section(c, "Notable Q&A", box);
  }
  if (s.risks.length) section(c, "Risks / concerns", list(s.risks));
  section(c, "Management tone", el("div", `${s.sentiment.label} (${s.sentiment.score.toFixed(2)}) — ${s.sentiment.rationale}`));
  if (s.warnings.length) section(c, "Quality notes", Object.assign(list(s.warnings), { className: "warn" }));
  return c;
}

async function loadCompanies() {
  const rows = await (await fetch("/api/companies")).json();
  const ul = $("companies"); ul.replaceChildren();
  rows.forEach((r) => {
    const li = el("li"); if (r.symbol === current) li.className = "active";
    li.append(el("span", r.symbol), el("small", r.summaries ? `${r.latest_quarter || ""} · ${r.summaries}` : "—"));
    li.title = r.name;
    li.onclick = () => select(r.symbol);
    ul.appendChild(li);
  });
}

async function select(symbol) {
  current = symbol;
  const rows = await (await fetch(`/api/summaries?symbol=${encodeURIComponent(symbol)}`)).json();
  const box = $("content"); box.replaceChildren();
  if (!rows.length) box.appendChild(el("p", `No summaries for ${symbol} yet.`, "muted"));
  rows.forEach((s) => box.appendChild(renderSummary(s)));
  loadCompanies();
}

function note(text) {
  const li = el("li", `${new Date().toLocaleTimeString()} ${text}`);
  const ul = $("activity"); ul.prepend(li); while (ul.children.length > 8) ul.lastChild.remove();
}
function toast(text) {
  const t = $("toast"); t.textContent = text; t.hidden = false; setTimeout(() => (t.hidden = true), 4000);
}

function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/summaries`);
  ws.onopen = () => { $("ws").textContent = "live"; $("ws").className = "pill on"; };
  ws.onclose = () => { $("ws").textContent = "reconnecting…"; $("ws").className = "pill off"; setTimeout(connect, 3000); };
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.type === "status") note(`${m.data.symbol || ""} → ${m.data.status}`);
    if (m.type === "summary" && !m.replayed) {
      toast(`New summary: ${m.data.nse_symbol} ${m.data.quarter}`);
      loadCompanies();
      if (current === m.data.nse_symbol) select(current);
    }
  };
}

loadCompanies();
connect();
setInterval(async () => {
  try { const h = await (await fetch("/api/health")).json(); $("queue").textContent = `queue ${h.queue}`; } catch (_) {}
}, 5000);
