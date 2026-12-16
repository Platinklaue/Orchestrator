/* Orchestrator app - project boards (roadmap, kanban, tables, notes) + Claude sessions. */
"use strict";

const S = {
  view: localGet("view") || "sessions",   // "sessions" or a project id
  tab: localGet("tab") || "overview",
  projects: [], sessions: null, board: null, boardMtime: 0, revs: {},
  filter: { q: "", milestone: "", owner: "" }, editing: false, jobs: {},
};
const LANE_ORDER = ["Todo: needs your input", "Todo: Claude can do", "In progress: working",
  "In progress: needs input", "Review: playtest", "Done"];
const STICKY = { light_yellow: "#fff6b6", yellow: "#ffe86d", orange: "#ffcf9a", light_green: "#d5f692", green: "#b3e65f",
  dark_green: "#9fd8a8", cyan: "#c4f0f0", light_pink: "#ffd6e7", pink: "#ffc6c6", violet: "#dedaff", red: "#ffb3b3",
  light_blue: "#c6dcff", blue: "#a0c4fb", dark_blue: "#a9b8ff", gray: "#e7e7e7", black: "#d0d0d0" };
const STATE_COLOR = { done: "#2f9e6a", review: "#6b8cff", in_progress: "#e3b21c", todo: "#c7cbd6" };

/* ---------------------------------------------------------------- utils */
function localGet(k) { try { return localStorage.getItem("orc." + k); } catch { return null; } }
function localSet(k, v) { try { localStorage.setItem("orc." + k, v); } catch { /* private mode */ } }
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const $ = (sel, root = document) => root.querySelector(sel);
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: "bad response" }));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
let toastT;
function toast(msg, err) {
  const t = $("#toast"); t.textContent = msg; t.className = "on" + (err ? " err" : "");
  clearTimeout(toastT); toastT = setTimeout(() => t.className = "", err ? 5000 : 2200);
}
function chip(value, col, extra = "") {
  if (value === "" || value == null) return "";
  const o = col && (col.options || []).find(o => o.value === value);
  return `<span class="chip" style="background:${o ? o.color : "#e7e7e7"}" ${extra}>${esc(value)}</span>`;
}
function optColor(col, value) { const o = (col?.options || []).find(o => o.value === value); return o ? o.color : "#e7e7e7"; }
function tbl(key) { return S.board?.board.tables.find(t => t.key === key); }
function col(t, name) { return t?.columns.find(c => c.name.toLowerCase() === name.toLowerCase()); }
function titleCol(t) { return (t.columns.find(c => c.role === "title") || t.columns[0]).name; }
function statusCol(t) { return t.columns.find(c => c.role === "status")?.name; }
function rowKey(t, r) { const m = String(r.cells[titleCol(t)] || "").match(/^([A-Z]{1,3}\d+[a-z]?)\b/); return m ? m[1] : r.id; }
function tkey(el) { return el.closest("[data-tablekey]")?.dataset.tablekey || S.tab; }
function project() { return S.projects.find(p => p.id === S.view); }
function needsCount(s) { return (s.lanes?.["Todo: needs your input"] || 0) + (s.design_open || 0) + (s.user_tasks_open || 0) + (s.designs_open || 0); }

async function op(body) {
  try {
    const r = await api("/api/op", { p: S.view, ...body });
    await loadBoard(true);
    return r;
  } catch (e) { toast(e.message, true); throw e; }
}

/* ---------------------------------------------------------------- data loading */
async function loadProjects() { S.projects = await api("/api/projects"); }
async function loadSessions() { S.sessions = await api("/api/sessions"); }
async function loadBoard(force) {
  const p = project();
  if (!p || !p.has_board) { S.board = null; return; }
  S.board = await api("/api/board?p=" + encodeURIComponent(p.id));
  S.boardMtime = S.revs[p.id] || 0;
  if (force) render();
}
async function poll() {
  try {
    await loadSessions();
    const revs = await api("/api/revs");
    const changed = Object.keys(revs).some(k => revs[k] !== S.revs[k]) || Object.keys(revs).length !== Object.keys(S.revs).length;
    S.revs = revs;
    if (changed) await loadProjects();
    const p = project();
    let boardChanged = false;
    if (p && revs[p.id] !== S.boardMtime && !S.editing) { await loadBoard(); boardChanged = true; }
    if (Object.values(S.jobs).length || Object.keys(S.jobs).length === 0) S.jobs = await api("/api/jobs");
    renderSide();
    if (S.view === "sessions") { if (!S.editing) renderMain(); }
    else if (boardChanged) renderMain();
    else if (S.tab === "overview" && !S.editing) renderSessionStrip();
  } catch (e) { /* server restarting */ }
}

/* ---------------------------------------------------------------- render: sidebar */
function render() { renderSide(); renderMain(); }
function renderSide() {
  const sess = S.sessions?.cards || [];
  const active = sess.filter(c => c.running).length;
  let h = `<div class="navitem ${S.view === "sessions" ? "active" : ""}" data-nav="sessions">
    <span class="dot" style="background:${active ? "#2f9e6a" : "#555"}"></span>
    <span class="nm">Sessions<span class="sub">${active} open · ${sess.length - active} closed</span></span></div>
    <div class="navsec">Projects</div>`;
  for (const p of S.projects) {
    const s = p.summary || {};
    const needs = needsCount(s);
    const ms = s.my_status;
    const dot = { Present: "#2f9e6a", AFK: "#6b8cff", "Reachable - on the move": "#e3b21c" }[ms] || "#555";
    const sessOpen = sess.some(c => c.running && c.project === p.id);
    h += `<div class="navitem ${S.view === p.id ? "active" : ""}" data-nav="${esc(p.id)}" title="${esc(p.root)}">
      <span class="dot" style="background:${dot}"></span>
      <span class="nm">${esc(p.name)}<span class="sub">${p.has_board ? `${s.cards ?? 0} cards · ${esc(ms || "")}` : "no board yet"}${sessOpen ? " · ● session" : ""}</span></span>
      ${needs ? `<span class="badge" title="needs you">${needs}</span>` : ""}</div>`;
  }
  $("#nav").innerHTML = h;
  // Good night / morning
  const ss = S.sessions;
  let n = "";
  if (ss) {
    if (ss.shutdown_in != null) {
      n = `<button class="bigbtn night" disabled>Shutting down in ${ss.shutdown_in}s</button>
           <button class="cancel" data-act="cancel-shutdown">Cancel shutdown</button>`;
    } else if (ss.goodnight_running) {
      n = `<button class="bigbtn night" disabled><span class="spin"></span> Good night…</button>
           <button class="cancel" data-act="cancel-shutdown">Stop Good night</button>
           <div class="nightnote">The PC turns off when all sessions sleep, at the latest 20 minutes after the start.</div>`;
    } else if (ss.any_open) {
      n = `<button class="bigbtn night" data-act="goodnight">🌙 Good night</button>
           <div class="nightnote">Hard-sleeps every session, then turns the PC off${ss.dry_run ? " (dry run: no shutdown)" : ""}.</div>`;
    } else {
      const k = ss.goodnight_saved.length;
      n = `<button class="bigbtn morning" data-act="goodmorning" ${k ? "" : "disabled"}>☀ Good morning${k ? ` (${k})` : ""}</button>
           <div class="nightnote">${k ? "Reopens and wakes: " + esc(ss.goodnight_saved.join(", ")) : "No sessions saved by Good night."}</div>`;
    }
  }
  // the 2.5 s poll redraws the sidebar; don't close an open usage setting under the user's finger
  if (!$("#night").contains(document.activeElement) || document.activeElement === document.body) $("#night").innerHTML = usageHtml(ss?.usage) + locksHtml(ss?.locks) + n + `<div class="quit"><span class="linky" data-act="quit">Quit app</span></div>`;
  // phone: top bar with a view menu and the night button
  const opts = [`<option value="sessions" ${S.view === "sessions" ? "selected" : ""}>Sessions (${active} open)</option>`]
    .concat(S.projects.map(p => {
      const s = p.summary || {}, needs = needsCount(s);
      return `<option value="${esc(p.id)}" ${S.view === p.id ? "selected" : ""}>${esc(p.name)}${needs ? ` (${needs} for you)` : ""}</option>`;
    }));
  let mb = "";
  if (ss) {
    if (ss.shutdown_in != null) mb = `<button class="mbtn bad" data-act="cancel-shutdown">Cancel shutdown (${ss.shutdown_in}s)</button>`;
    else if (ss.goodnight_running) mb = `<button class="mbtn bad" data-act="cancel-shutdown"><span class="spin"></span> Stop</button>`;
    else if (ss.any_open) mb = `<button class="mbtn night" data-act="goodnight">🌙</button>`;
    else mb = `<button class="mbtn morning" data-act="goodmorning" ${ss.goodnight_saved.length ? "" : "disabled"}>☀</button>`;
  }
  const u5 = ss?.usage?.five_hour;
  const upill = u5 && u5.used_percentage != null ? `<span class="upill" style="--c:${usageColor(u5.used_percentage, ss.usage)}" title="5-hour usage">${Math.round(u5.used_percentage)}%</span>` : "";
  $("#mobilebar").innerHTML = `<span class="logo"></span><select id="mview">${opts.join("")}</select>${upill}${mb}`;
}

/* ---------------------------------------------------------------- render: main */
const TABS = [["overview", "Overview"], ["roadmap", "Roadmap"], ["kanban", "Todo and Done"], ["ideas", "Ideas inbox"],
  ["designs", "Designs"], ["gallery", "Art"], ["review", "Review"], ["design", "Design questions"], ["user_tasks", "Tasks for you"], ["settings", "Settings"],
  ["notes", "Vision & notes"], ["more", "More"]];

function renderMain() {
  const m = $("#main");
  const keep = m.scrollTop;
  if (S.view === "sessions") { m.innerHTML = renderSessionsView(); m.scrollTop = keep; return; }
  const p = project();
  if (!p) { S.view = "sessions"; return renderMain(); }
  if (!p.has_board || !S.board) { m.innerHTML = renderNoBoard(p); return; }
  const b = S.board.board;
  const tables = b.tables.map(t => t.key);
  const badge = { ideas: count("ideas", "Status", "New"), design: count("design", "Status", "Waiting for you"),
    user_tasks: count("user_tasks", "Status", "Open"), kanban: count("kanban", "Status", "Todo: needs your input"),
    designs: (S.board.designs || []).filter(r => r.status === "open").length };
  const extra = b.tables.filter(t => !TABS.some(([k]) => k === t.key) && t.key !== "status");
  const tabs = TABS.filter(([k]) => ["overview", "roadmap", "notes", "gallery"].includes(k) || tables.includes(k) || (k === "more" && extra.length)
    || k === "designs");
  if (!tabs.some(([k]) => k === S.tab)) S.tab = "overview";
  let h = `<div class="head"><h1>${esc(b.title || p.name)}</h1><div class="subtitle">${esc(b.subtitle || "")}</div>
    <div class="tabs">${tabs.map(([k, l]) => `<button class="tab ${S.tab === k ? "active" : ""}" data-tab="${k}">${l}${badge[k] ? `<span class="badge">${badge[k]}</span>` : ""}</button>`).join("")}</div></div>
    <div class="body">${renderBanner(p, b)}`;
  try {
    h += ({ overview: renderOverview, roadmap: renderRoadmap, kanban: renderKanban, notes: renderNotes, more: renderMore, designs: renderDesigns, gallery: renderGallery }[S.tab]
      || (() => renderTable(S.tab)))();
  } catch (e) { h += `<div class="empty">Could not show this view: ${esc(e.message)}</div>`; console.error(e); }
  h += `</div>`;
  m.innerHTML = h;
  m.scrollTop = keep;
  if (S.tab === "notes") drawDiagrams();
  const at = $(".tab.active"); if (at) { const tb = at.parentElement; tb.scrollLeft = Math.max(0, at.getBoundingClientRect().left - tb.getBoundingClientRect().left + tb.scrollLeft - 40); }
}
function count(key, c, v) { const t = tbl(key); return t ? t.rows.filter(r => r.cells[c] === v).length : 0; }

function renderBanner(p, b) {
  const job = S.jobs["import:" + p.id];
  const busy = job && job.state === "running";
  const jl = job ? `<span class="muted">${busy ? '<span class="spin"></span> ' : ""}${esc(job.log.slice(-1)[0] || "")}</span>` : "";
  if (b.backend === "local") {
    return `<div class="banner local"><span class="grow"><b>This board lives in the app.</b> Claude reads and writes it with board.py; Miro is no longer used.
      ${p.outbox ? ` · ${p.outbox} worker update(s) waiting in the outbox.` : ""}</span>
      ${p.outbox ? `<button class="btn small" data-act="outbox">Apply outbox now</button>` : ""}</div>`;
  }
  return `<div class="banner"><span class="grow"><b>Preview.</b> Imported from Miro ${esc((b.imported_at || "").replace("T", " ").slice(0, 16))}.
    Claude still uses Miro for this project, so edits here don't reach Claude yet. ${jl}</span>
    <button class="btn small" data-act="import" ${busy ? "disabled" : ""}>Re-import from Miro</button>
    <button class="btn small primary" data-act="switch" ${busy ? "disabled" : ""}>Switch to the app board</button></div>`;
}

function renderNoBoard(p) {
  const job = S.jobs["import:" + p.id];
  return `<div class="head"><h1>${esc(p.name)}</h1><div class="subtitle">${esc(p.root)}</div><div class="tabs"></div></div>
  <div class="body"><div class="panel"><h2>No board yet</h2>
  <p class="muted">Import this project's Miro board once. One Claude call reads the board (1-3 Miro calls) and the app keeps it from then on.</p>
  <div class="row"><input id="miroUrl" class="grow" style="padding:8px;border:1px solid var(--line);border-radius:8px;background:var(--panel2)" value="${esc(p.miro_url)}" placeholder="https://miro.com/app/board/...">
  <button class="btn primary" data-act="import-url">Import from Miro</button></div>
  ${job ? `<div class="log">${esc(job.log.join("\n"))}</div>` : ""}</div></div>`;
}

/* ---------------------------------------------------------------- overview */
function renderOverview() {
  const b = S.board.board, k = tbl("kanban"), st = tbl("status");
  const lanes = S.board.summary.lanes || {};
  const scol = col(k, "Status");
  let h = `<div class="grid two"><div>`;
  // My status
  if (st && st.rows.length) {
    const r = st.rows[0], sc = statusCol(st) || "Status", c = col(st, sc);
    const noteCol = st.columns.find(x => x.name !== titleCol(st) && x.name !== sc);
    h += `<div class="panel"><h2>My status</h2><div class="seg">${(c.options || []).map(o =>
      `<button class="${r.cells[sc] === o.value ? "on" : ""}" style="${r.cells[sc] === o.value ? `background:${o.color}` : ""}" data-status="${esc(o.value)}">${esc(o.value)}</button>`).join("")}</div>
      ${noteCol ? `<div style="margin-top:12px"><div class="muted" style="font-size:12.5px;margin-bottom:4px">${esc(noteCol.name)} - a direct instruction Claude reads every round</div>
      <textarea class="note" data-note="${esc(noteCol.name)}" placeholder="e.g. Check the Ideas Inbox">${esc(r.cells[noteCol.name] || "")}</textarea></div>` : ""}
      ${st.legend ? `<div class="legend">${esc(st.legend)}</div>` : ""}</div>`;
  }
  // KPI tiles
  h += `<h2>Todo and Done</h2><div class="grid kpis">${LANE_ORDER.filter(l => lanes[l] !== undefined || l === "Done").map(l =>
    `<div class="kpi" style="--c:${optColor(scol, l)}" data-goto="kanban" data-lane="${esc(l)}"><div class="n">${lanes[l] || 0}</div><div class="l">${esc(l)}</div></div>`).join("")}</div>`;
  // compact roadmap
  h += `<h2>Roadmap <span class="linky" style="font-weight:400;font-size:12.5px" data-goto="roadmap">open</span></h2>${roadmapTrack(true)}`;
  h += `</div><div>`;
  h += versionPanel();
  // Needs you
  const needs = [];
  const tc = titleCol(k);
  k.rows.filter(r => r.cells.Status === "Todo: needs your input" || r.cells.Status === "In progress: needs input")
    .forEach(r => needs.push(`<li><span class="linky" data-card="${esc(r.id)}">${esc(r.cells[tc])}</span> ${chip(r.cells.Status, scol)} ${chatButton(r, k)}</li>`));
  const d = tbl("design");
  d?.rows.filter(r => r.cells.Status === "Waiting for you" || r.cells.Status === "On hold")
    .forEach(r => needs.push(`<li><span class="linky" data-goto="design">${esc(r.cells[titleCol(d)])}</span> ${chip(r.cells.Status, col(d, "Status"))}</li>`));
  (S.board.designs || []).filter(r => r.status === "open").forEach(r => needs.push(
    `<li><span class="linky" data-goto="designs">🎨 ${esc([r.card, r.title].filter(Boolean).join(" "))}</span> <span class="chip" style="background:#ffd6e7">pick a design</span></li>`));
  const u = tbl("user_tasks");
  u?.rows.filter(r => r.cells.Status === "Open").forEach(r => needs.push(`<li><span class="linky" data-goto="user_tasks">${esc(r.cells[titleCol(u)])}</span> ${chip(r.cells.Priority, col(u, "Priority"))}</li>`));
  const rv = tbl("review");
  const untested = rv ? rv.rows.filter(r => !r.cells["Your answer"] || String(r.cells["Your answer"]).startsWith("[Claude")).length : 0;
  h += `<div class="panel"><h2>Needs you <span class="badge">${needs.length}</span></h2>
    ${needs.length ? `<ul class="needs">${needs.join("")}</ul>` : `<div class="muted">Nothing waits for you.</div>`}
    ${untested ? `<div style="margin-top:10px" class="muted"><span class="linky" data-goto="review">${untested} review question(s)</span> without your answer.</div>` : ""}
    <div class="row" style="margin-top:12px"><button class="btn small" data-goto="ideas">+ Add an idea</button></div></div>`;
  h += chatsPanel();
  // sessions for this project
  h += `<div class="panel" style="margin-top:14px"><h2>Claude session</h2><div id="sessStrip">${sessionStripHtml()}</div></div>`;
  const log = (b.log || []).slice(-8).reverse();
  if (log.length) h += `<div class="panel" style="margin-top:14px"><h2>Recent changes</h2><div class="log" style="margin:0">${log.map(l => `${esc(l.at.slice(5, 16).replace("T", " "))}  ${esc(l.by)}: ${esc(l.what)}`).join("\n")}</div></div>`;
  h += `</div></div>`;
  return h;
}
function sessionStripHtml() {
  const mine = (S.sessions?.cards || []).filter(c => c.project === S.view);
  if (!mine.length) return `<div class="muted">No session for this project.</div><div class="row" style="margin-top:8px"><button class="btn small" data-act="new-session">Open a Claude session here</button></div>`;
  return `<div class="scards">${mine.map(sessionCard).join("")}</div>`;
}
function renderSessionStrip() { const el = $("#sessStrip"); if (el) el.innerHTML = sessionStripHtml(); }

/* ---------------------------------------------------------------- roadmap */
function ring(pct, color, size = 46) {
  const r = size / 2 - 5, c = 2 * Math.PI * r, off = c * (1 - pct / 100);
  return `<svg class="ring" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}"><circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="var(--line)" stroke-width="6"/>
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${color}" stroke-width="6" stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${off}" transform="rotate(-90 ${size / 2} ${size / 2})"/>
    <text x="50%" y="54%" text-anchor="middle" dominant-baseline="middle">${pct}%</text></svg>`;
}
function roadmapTrack(compact) {
  const nodes = S.board.roadmap.filter(n => n.total || !compact);
  if (!nodes.length) return `<div class="muted">No milestones on the kanban.</div>`;
  return `<div class="track">${nodes.map(n => {
    const pctDone = n.total ? Math.round(100 * n.done / n.total) : 0;
    const seg = k => n.total ? (100 * n[k] / n.total) : 0;
    const stateLabel = n.total === 0 ? "later" : { done: "done", wip: "in progress", todo: "todo" }[n.state];
    return `<div class="station" data-milestone="${esc(n.milestone)}"><div class="stn ${n.state}" style="--mc:${n.color}">
      <div class="top">${ring(pctDone, n.state === "done" ? STATE_COLOR.done : n.state === "wip" ? "#e3b21c" : "#aab")}
      <div><div class="name">${esc(n.milestone)}</div><div class="state">${stateLabel}</div></div></div>
      <div class="bar"><i style="width:${seg("done")}%;background:${STATE_COLOR.done}"></i><i style="width:${seg("review")}%;background:${STATE_COLOR.review}"></i><i style="width:${seg("in_progress")}%;background:${STATE_COLOR.in_progress}"></i></div>
      <div class="counts"><span style="--c:${STATE_COLOR.done}">${n.done}/${n.total} done</span>${n.review ? `<span style="--c:${STATE_COLOR.review}">${n.review} review</span>` : ""}${n.in_progress ? `<span style="--c:${STATE_COLOR.in_progress}">${n.in_progress} working</span>` : ""}${n.todo ? `<span style="--c:${STATE_COLOR.todo}">${n.todo} todo</span>` : ""}</div>
      </div></div>`;
  }).join("")}</div>`;
}
function renderRoadmap() {
  const k = tbl("kanban"), scol = col(k, "Status"), tc = titleCol(k);
  let h = `<div class="legendrow"><span style="--c:${STATE_COLOR.done}">done</span><span style="--c:${STATE_COLOR.review}">in review (playtest)</span><span style="--c:${STATE_COLOR.in_progress}">in progress</span><span style="--c:${STATE_COLOR.todo}">todo</span><span class="muted">Click a milestone to see its cards on the kanban.</span></div>`;
  h += roadmapTrack(false);
  h += `<div class="mlist">${S.board.roadmap.map(n => {
    const cards = k.rows.filter(r => r.cells.Milestone === n.milestone)
      .sort((a, b) => LANE_ORDER.indexOf(a.cells.Status) - LANE_ORDER.indexOf(b.cells.Status));
    return `<div class="mrow" style="--mc:${n.color}"><div><b>${esc(n.milestone)}</b><div class="muted" style="font-size:12px">${n.done}/${n.total} done · avg ${n.percent}%</div></div>
      <div class="cards">${cards.map(r => `<span class="mini" style="--sc:${optColor(scol, r.cells.Status)}" title="${esc(r.cells.Status)}" data-card="${esc(r.id)}">${esc(r.cells[tc])}</span>`).join("") || '<span class="muted">no cards yet</span>'}</div></div>`;
  }).join("")}</div>`;
  return h;
}

/* ---------------------------------------------------------------- kanban */
function renderKanban() {
  const k = tbl("kanban"), scol = col(k, "Status"), mcol = col(k, "Milestone"), ocol = col(k, "Owner"), rcol = col(k, "Ready");
  const tc = titleCol(k);
  const f = S.filter;
  const lanes = (scol.options || []).map(o => o.value);
  const rows = k.rows.filter(r => (!f.milestone || r.cells.Milestone === f.milestone) && (!f.owner || r.cells.Owner === f.owner) &&
    (!f.q || JSON.stringify(r.cells).toLowerCase().includes(f.q.toLowerCase())));
  let h = `<div class="filters"><input id="fq" placeholder="Search cards…" value="${esc(f.q)}">
    <select id="fm"><option value="">All milestones</option>${(mcol?.options || []).map(o => `<option ${f.milestone === o.value ? "selected" : ""}>${esc(o.value)}</option>`).join("")}</select>
    <select id="fo"><option value="">Any owner</option>${(ocol?.options || []).map(o => `<option ${f.owner === o.value ? "selected" : ""}>${esc(o.value)}</option>`).join("")}</select>
    <span class="muted">${rows.length} of ${k.rows.length} cards · drag a card to move it</span><span class="grow"></span>
    <button class="btn primary" data-act="new-card">+ New card</button></div><div class="board">`;
  for (const lane of lanes) {
    const lr = rows.filter(r => r.cells.Status === lane);
    h += `<div class="lane" data-lane="${esc(lane)}"><div class="lanehead" style="--lc:${optColor(scol, lane)}">${esc(lane)}<span class="n">${lr.length}</span></div><div class="lanebody">`;
    for (const r of lr) {
      const c = r.cells, prog = Number(c.Progress) || 0;
      const desc = String(c.Description || "").replace(/^[▰▱]+\s*\d+%\s*\|?\s*/, "");
      const deps = blockersOf(r);
      h += `<div class="card ${c.Ready === "Blocked" ? "blocked" : ""}" draggable="true" data-card="${esc(r.id)}" data-key="${esc(rowKey(k, r))}" style="--mc:${optColor(mcol, c.Milestone)}">
        <div class="t">${esc(c[tc])}</div>${desc ? `<div class="d">${esc(desc)}</div>` : ""}
        <div class="pbar"><i style="width:${prog}%"></i></div>
        <div class="meta">${chip(c.Milestone, mcol)}${chip(c.Owner, ocol)}${c.Ready === "Blocked" ? chip("Blocked", rcol) : ""}${deps.length ? `<span class="chip outline" title="Blocked by ${esc(deps.join(", "))} - hover to see the chain">⛓ ${esc(deps.join(", "))}</span>` : ""}<span class="chip outline">${prog}%</span>${chatButton(r, k)}</div></div>`;
    }
    h += `</div></div>`;
  }
  return h + `<svg class="deps"></svg></div>`;
}

/* ---------------------------------------------------------------- dependency arrows on the kanban */
const DEP_RE = /(?:blocked by|depends on|blockiert (?:durch|von)|wartet auf|abhängig von)\s*:?\s*((?:T\d+[a-z]?(?:\s*(?:,|and|und|&|\+)\s*)?)+)/gi;
function blockersOf(r) {
  const out = [];
  for (const m of String(r.cells.Description || "").matchAll(DEP_RE))
    for (const t of m[1].match(/T\d+[a-z]?/g) || []) if (!out.includes(t)) out.push(t);
  return out;
}
function depChain(startKey) {
  // edges [from, to, depth] following blockers recursively; cycle-safe
  const k = tbl("kanban"), byKey = new Map(k.rows.map(r => [rowKey(k, r), r]));
  const edges = [], seen = new Set([startKey]);
  let frontier = [[startKey, 0]];
  while (frontier.length) {
    const next = [];
    for (const [key, depth] of frontier) {
      const r = byKey.get(key); if (!r) continue;
      for (const b of blockersOf(r)) {
        if (!byKey.has(b)) continue;
        edges.push([key, b, depth]);
        if (!seen.has(b)) { seen.add(b); next.push([b, depth + 1]); }
      }
    }
    frontier = next;
  }
  return edges;
}
function clearDeps() {
  const svg = document.querySelector(".board svg.deps"); if (svg) svg.innerHTML = "";
  document.querySelectorAll(".card.dep-src,.card.dep-hit").forEach(c => c.classList.remove("dep-src", "dep-hit"));
}
function drawDeps(card) {
  clearDeps();
  const board = card.closest(".board"), svg = board?.querySelector("svg.deps");
  if (!svg) return;
  const edges = depChain(card.dataset.key);
  if (!edges.length) return;
  const k = tbl("kanban"), done = new Set(k.rows.filter(r => r.cells.Status === "Done").map(r => rowKey(k, r)));
  const br = board.getBoundingClientRect();
  svg.setAttribute("width", board.scrollWidth); svg.setAttribute("height", board.scrollHeight);
  // a card hidden by a filter or scrolled out of its lane is drawn at the lane edge, dashed
  const box = key => {
    const el = board.querySelector(`.card[data-key="${CSS.escape(key)}"]`);
    if (!el) return null;
    const r = el.getBoundingClientRect(), lb = el.closest(".lanebody").getBoundingClientRect();
    const top = Math.max(r.top, lb.top), bottom = Math.min(r.bottom, lb.bottom);
    const clipped = r.bottom < lb.top + 8 || r.top > lb.bottom - 8;
    const y = clipped ? (r.top > lb.bottom ? lb.bottom - 6 : lb.top + 6) : (top + bottom) / 2;
    return { el, x0: r.left - br.left + board.scrollLeft, x1: r.right - br.left + board.scrollLeft,
      y: y - br.top + board.scrollTop, clipped };
  };
  let paths = `<defs>${["live", "done"].map(n => `<marker id="ah-${n}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="ah ${n}"/></marker>`).join("")}</defs>`;
  card.classList.add("dep-src");
  for (const [from, to, depth] of edges) {
    const a = box(from), b = box(to);
    if (!a || !b) continue;
    b.el.classList.add("dep-hit");
    let d;
    if (Math.abs(a.x0 - b.x0) < 20) {           // same lane: bow out to the right
      const x = a.x1, bow = 34 + 14 * depth;
      d = `M${x},${a.y} C${x + bow},${a.y} ${x + bow},${b.y} ${x + 2},${b.y}`;
    } else {
      const right = b.x0 > a.x0, sx = right ? a.x1 : a.x0, ex = right ? b.x0 - 2 : b.x1 + 2, dx = Math.max(40, Math.abs(ex - sx) / 2);
      d = `M${sx},${a.y} C${sx + (right ? dx : -dx)},${a.y} ${ex + (right ? -dx : dx)},${b.y} ${ex},${b.y}`;
    }
    const isDone = done.has(to);
    paths += `<path d="${d}" class="dep ${isDone ? "done" : "live"} ${a.clipped || b.clipped ? "clipped" : ""}" style="opacity:${Math.max(.45, 1 - depth * .15)}" marker-end="url(#ah-${isDone ? "done" : "live"})"/>`;
    if (b.clipped) paths += `<text x="${b.x0 + 8}" y="${b.y + (b.y < a.y ? 14 : -6)}" class="deplabel">${esc(to)} ${b.y < a.y ? "↑" : "↓"}</text>`;
  }
  svg.innerHTML = paths;
}
document.addEventListener("mouseover", e => {
  const c = e.target.closest?.(".board .card");
  if (!c || c.contains(e.relatedTarget)) return;
  drawDeps(c);
});
document.addEventListener("mouseout", e => {
  const c = e.target.closest?.(".board .card");
  if (c && !c.contains(e.relatedTarget)) clearDeps();
});
document.addEventListener("scroll", e => { if (e.target.classList?.contains("lanebody") || e.target.classList?.contains("board")) clearDeps(); }, true);

/* ---------------------------------------------------------------- generic tables */
const WIDE = /description|context|decision|answer|how to test|current value|what i need|where it goes|format|details|note|what it does|result|created todos/i;
const KNOWN_SETTINGS = {  // defaults from the skill's session-settings.md
  "max workers at the same time": ["1", "2", "3", "4", "5", "6"], "max heavy tool instances": ["1", "2", "3"],
  "rounds": ["Continuous", "One round then wait", "Paused"], "usage pause at": ["70%", "80%", "90%"],
  "weekly limit": ["Use it fully", "Spread over the week"], "push to main": ["After all tests pass", "Never (I merge myself)"],
  "build after each round": ["Yes", "No"], "close unneeded apps when afk": ["Yes", "No"],
  "own todos when the board runs dry": ["Yes", "No"], "usage tracking": ["Off", "ccusage"],
  "report language": ["Same as the user", "English", "German"], "report detail": ["Short", "Normal", "Detailed"],
};
function settingOptions(row) {
  const what = String(row.cells["What it does"] || ""), value = String(row.cells.Value ?? "");
  const name = String(row.cells.Setting || Object.values(row.cells)[0] || "").toLowerCase();
  const ok = a => a && a.length > 1 && (value === "" || a.some(x => x.toLowerCase() === value.toLowerCase())) ? a : null;
  let m = what.match(/^Options?:\s*(\d+)\s*-\s*(\d+)/i);
  if (m) { const a = []; for (let i = +m[1]; i <= +m[2]; i++) a.push(String(i)); if (ok(a)) return a; }
  m = what.match(/^Options?:\s*([^.]+)\./i);
  if (m && ok(m[1].split(/\s*[,/]\s*/).filter(Boolean))) return m[1].split(/\s*[,/]\s*/).filter(Boolean);
  const first = what.split(/\.\s|\.$/)[0];
  for (const parts of [first.split(/\s*\/\s*/), first.split(/\s*,\s*(?:or\s+)?|\s+or\s+/)]) {
    const a = parts.map(s => s.trim().replace(/^or\s+/i, "")).filter(s => s && s.length < 40);
    if (ok(a)) return a;
  }
  return ok(KNOWN_SETTINGS[name]);
}
function renderTable(key) {
  const t = tbl(key);
  if (!t) return `<div class="empty">This board has no ${esc(key)} table.</div>`;
  const tc = titleCol(t);
  const canDelete = ["ideas", "user_tasks", "design"].includes(t.key) || !["kanban", "review", "status", "settings"].includes(t.key);
  let h = `<div class="row" style="margin-bottom:6px"><h2 style="margin:0" class="grow">${esc(t.title)} <span class="muted" style="font-weight:400">${t.rows.length}</span></h2>
    ${t.key !== "settings" && t.key !== "status" ? `<button class="btn primary" data-add="${esc(t.key)}">+ Add ${t.key === "ideas" ? "idea" : "row"}</button>` : ""}</div>
    ${t.intro ? `<div class="intro">${esc(t.intro)}</div>` : ""}`;
  if (!t.rows.length) return h + `<div class="panel muted">${t.key === "ideas" ? "The inbox is empty. Add an idea and leave Status on New - Claude turns it into cards next round." : "No rows yet."}</div>`;
  const files = t.key === "user_tasks";
  h += `<div class="tablewrap" data-tablekey="${esc(t.key)}"><table class="dt"><thead><tr>${t.columns.map((c, i) => `<th>${esc(c.name)}</th>${files && i === 0 ? "<th>Files</th>" : ""}`).join("")}${canDelete ? "<th></th>" : ""}</tr></thead><tbody>`;
  for (const r of t.rows) {
    h += `<tr data-row="${esc(r.id)}">`;
    let first = true;
    for (const c of t.columns) {
      const v = r.cells[c.name] ?? "";
      const cls = [c.name === tc ? "title" : "", WIDE.test(c.name) ? "wide" : ""].join(" ");
      if (c.type === "select") {
        h += `<td><select class="chipsel" data-cell="${esc(c.name)}" style="background-color:${optColor(c, v)}"><option value=""></option>${(c.options || []).map(o => `<option ${o.value === v ? "selected" : ""}>${esc(o.value)}</option>`).join("")}</select></td>`;
      } else if (t.key === "settings" && c.name === "Value" && settingOptions(r)) {
        const opts = settingOptions(r);
        if (!opts.includes(String(v))) opts.unshift(String(v));
        h += `<td><select class="chipsel" data-cell="Value" style="background-color:#e7e7e7">${opts.map(o => `<option ${o === String(v) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select></td>`;
      } else if (c.name === "Rating" && c.type === "number") {
        const n = Number(v) || 0;
        h += `<td><span class="stars" data-rate>${[1, 2, 3, 4, 5].map(i => `<span data-star="${i}" class="${i <= n ? "" : "off"}">★</span>`).join("")}</span></td>`;
      } else {
        h += `<td class="ed ${cls} ${v === "" ? "empty" : ""}" data-edit="${esc(c.name)}" data-type="${c.type}">${esc(v)}</td>`;
      }
      if (files && first) h += fileCell(t, r);
      first = false;
    }
    if (canDelete) h += `<td><button class="btn small danger" data-del="${esc(r.id)}" title="Delete row">✕</button></td>`;
    h += `</tr>`;
  }
  return h + `</tbody></table></div>`;
}
function renderMore() {
  const extra = S.board.board.tables.filter(t => !TABS.some(([k]) => k === t.key) && t.key !== "status");
  return extra.map(t => renderTable(t.key)).join("<div style='height:24px'></div>") +
    `<h2>Board file</h2><div class="muted">${esc(project().root)}\\board.json · rev ${S.board.board.rev} · updated ${esc(S.board.board.updated || "")}</div>
     <div class="row" style="margin-top:8px"><button class="btn small" data-act="open-folder">Open board folder</button>${project().repo ? `<button class="btn small" data-act="open-repo">Open repo folder</button>` : ""}</div>`;
}

/* ---------------------------------------------------------------- notes / frames */
function renderNotes() {
  const frames = S.board.board.frames || [];
  if (!frames.length) return `<div class="empty">No vision or note frames on this board.</div>`;
  return frames.map((f, fi) => `<div class="frame"><h3>${esc(f.title)}</h3><div class="fitems">${f.items.map((it, ii) => {
    if (it.type === "heading") return ii === 0 && it.text === f.title ? "" : `<div class="full fh">${esc(it.text)}</div>`;
    if (it.type === "text") return `<div class="full ft">${esc(it.text)}</div>`;
    if (it.type === "sticky") return `<div class="sticky" style="--sc:${STICKY[it.color] || "#fff6b6"}">${it.title ? `<b>${esc(it.title)}</b>` : ""}${esc(it.text)}</div>`;
    if (it.type === "note") return `<div class="fnote" style="--nc:${esc(it.color || "#c6dcff")}">${it.title ? `<b>${esc(it.title)}</b>` : ""}${esc(it.text)}</div>`;
    if (it.type === "diagram") {
      if (/roadmap/i.test(it.title || "") || /roadmap/i.test(f.title)) return `<div class="full muted">The roadmap is drawn live from the cards - see the <span class="linky" data-goto="roadmap">Roadmap</span> tab.</div>`;
      return `<div class="full diagram"><div class="dt">${esc(it.title || "Diagram")}</div><pre class="mermaid" data-src="${fi}-${ii}">${esc(it.text)}</pre></div>`;
    }
    if (it.type === "image") return `<div class="fnote muted">🖼 ${esc(it.title || "image")} (images stay on Miro)</div>`;
    return "";
  }).join("")}</div></div>`).join("");
}
let mermaidReady = false;
async function drawDiagrams() {
  if (!window.mermaid) return;
  if (!mermaidReady) { window.mermaid.initialize({ startOnLoad: false, theme: "default", securityLevel: "strict", flowchart: { htmlLabels: false } }); mermaidReady = true; }
  try { await window.mermaid.run({ querySelector: "pre.mermaid" }); } catch (e) { console.warn(e); }
}

/* ---------------------------------------------------------------- sessions view */
function sessionCard(c) {
  const color = { active: "#2f9e6a", sleeping: "#d9a441", closed: "#8a90a6" }[c.mode];
  const label = { active: "active", sleeping: "sleeping", closed: "not open" }[c.mode] + (c.sleep && c.running ? ` · ${c.sleep} sleep` : "") + (c.running ? ` · ${c.status}` : "");
  const gn = S.sessions?.goodnight_running;
  let btns;
  if (c.busy) btns = `<button class="busy" disabled>${esc(c.busy)}</button>`;
  else if (c.mode === "active") btns = `<button class="soft" data-sess="${esc(c.id)}" data-do="soft sleep" ${gn ? "disabled" : ""}>Soft sleep</button><button class="hard" data-sess="${esc(c.id)}" data-do="hard sleep" ${gn ? "disabled" : ""}>Hard sleep</button>`;
  else btns = `<button class="wake" data-sess="${esc(c.id)}" data-do="wake up" ${gn ? "disabled" : ""}>Wake up</button>`;
  const proj = c.project && S.projects.find(p => p.id === c.project);
  return `<div class="scard" style="--sc:${color}"><div class="in"><div class="nm">${esc(c.name)}${!c.running ? `<span class="x" data-sess="${esc(c.id)}" data-do="hide" title="Remove card">✕</span>` : ""}</div>
    <div class="cwd">${esc(c.cwd)}</div><div class="st">● ${esc(label)}</div>
    ${proj && S.view === "sessions" ? `<div style="margin-top:6px"><span class="linky" data-nav="${esc(proj.id)}">${esc(proj.name)} board →</span></div>` : ""}</div>
    <div class="flush">${btns}</div></div>`;
}
function renderSessionsView() {
  const ss = S.sessions;
  if (!ss) return `<div class="empty">Loading sessions…</div>`;
  return `<div class="head"><h1>Claude sessions</h1><div class="subtitle">Every Claude Code session on this PC. Active: soft or hard sleep. Sleeping or closed: wake up (closed ones open in a terminal first).</div><div class="tabs"></div></div>
    <div class="body">${ss.cards.length ? `<div class="scards">${ss.cards.map(sessionCard).join("")}</div>` : `<div class="empty">No Claude sessions yet.</div>`}
    ${ss.messages.length ? `<div class="log">${esc(ss.messages.slice().reverse().join("\n"))}</div>` : ""}</div>`;
}

/* ---------------------------------------------------------------- drawer (card / row editor) */
function openEditor(key, rowId) {
  const t = tbl(key); if (!t) return;
  const r = rowId ? t.rows.find(x => x.id === rowId) : null;
  const isNew = !r;
  const cells = r ? { ...r.cells } : {};
  if (isNew) {
    const tc = titleCol(t);
    const prefix = { kanban: "T", review: "R", design: "D", user_tasks: "U" }[key];
    if (prefix) cells[tc] = S.board.next[prefix] + " ";
    if (key === "kanban") Object.assign(cells, { Status: "Todo: Claude can do", Owner: "Claude", Ready: "Ready", Progress: 0 });
    if (key === "ideas") cells.Status = "New";
    if (key === "user_tasks") Object.assign(cells, { Status: "Open", Priority: "Medium" });
    if (key === "design") cells.Status = "Waiting for you";
    if (key === "review") cells.Verdict = "Not tested";
  }
  const field = c => {
    const v = cells[c.name] ?? "";
    if (c.type === "select") return `<select name="${esc(c.name)}"><option value=""></option>${(c.options || []).map(o => `<option ${o.value === v ? "selected" : ""}>${esc(o.value)}</option>`).join("")}</select>`;
    if (c.type === "number") return `<input name="${esc(c.name)}" type="number" value="${esc(v)}" ${c.percent ? 'min="0" max="100"' : ""}>`;
    if (WIDE.test(c.name)) return `<textarea name="${esc(c.name)}">${esc(v)}</textarea>`;
    return `<input name="${esc(c.name)}" value="${esc(v)}">`;
  };
  const d = $("#drawer");
  d.innerHTML = `<div class="dpanel"><div class="dhead"><h3>${isNew ? "New " + (key === "kanban" ? "card" : key === "ideas" ? "idea" : "row") : esc(cells[titleCol(t)] || "Edit")}</h3><button class="btn small" data-close>Close</button></div>
    <form class="dbody" id="edform">${t.columns.map(c => `<label>${esc(c.name)}${field(c)}</label>`).join("")}</form>
    <div class="dfoot"><button class="btn primary" data-save>${isNew ? "Add" : "Save"}</button><button class="btn" data-close>Cancel</button><span class="grow"></span>
    ${!isNew && key === "kanban" ? `<span class="muted" style="font-size:12px;align-self:center">${esc(rowKey(t, r))}</span>` : ""}</div></div>`;
  d.classList.remove("hidden");
  S.editing = true;
  d.dataset.key = key; d.dataset.row = rowId || "";
  setTimeout(() => d.querySelector(isNew ? "input,textarea" : "textarea,input")?.focus(), 30);
}
function closeDrawer() { $("#drawer").classList.add("hidden"); S.editing = false; }
async function saveDrawer() {
  const d = $("#drawer"), key = d.dataset.key, rowId = d.dataset.row;
  const t = tbl(key), form = $("#edform");
  const cells = {};
  for (const c of t.columns) {
    const el = form.elements[c.name]; if (!el) continue;
    const v = el.value;
    const old = rowId ? (t.rows.find(r => r.id === rowId).cells[c.name] ?? "") : "";
    if (!rowId || String(v) !== String(old)) cells[c.name] = v;
  }
  if (key === "kanban" && cells.Progress !== undefined && cells.Description === undefined) {
    const r = rowId && t.rows.find(r => r.id === rowId);
    const desc = String(form.elements.Description?.value || (r ? r.cells.Description : "") || "");
    const n = Math.max(0, Math.min(100, Math.round(Number(cells.Progress) || 0)));
    const bar = "▰".repeat(Math.round(n / 10)) + "▱".repeat(10 - Math.round(n / 10)) + ` ${n}%`;
    cells.Description = /^[▰▱]+\s*\d+%/.test(desc) ? desc.replace(/^[▰▱]+\s*\d+%/, bar) : (bar + (desc ? " | " + desc : ""));
  }
  try {
    if (rowId) { if (Object.keys(cells).length) await op({ op: "set", table: key, row: rowId, cells }); }
    else await op({ op: "add", table: key, cells });
    closeDrawer(); toast(rowId ? "Saved" : "Added"); render();
  } catch { /* toast shown */ }
}

/* ---------------------------------------------------------------- inline cell editing */
function editCell(td) {
  if (td.querySelector("textarea,input")) return;
  const tr = td.closest("tr"), name = td.dataset.edit, t = tbl(tkey(td));
  const row = t.rows.find(r => r.id === tr.dataset.row);
  const v = row.cells[name] ?? "";
  S.editing = true;
  td.classList.remove("empty");
  td.innerHTML = td.dataset.type === "number" ? `<input class="cell" type="number" value="${esc(v)}">` : `<textarea class="cell">${esc(v)}</textarea>`;
  const el = td.firstChild; el.focus();
  const done = async save => {
    S.editing = false;
    if (save && String(el.value) !== String(v)) {
      try { await op({ op: "set", table: t.key, row: row.id, cells: { [name]: el.value } }); toast("Saved"); }
      catch { render(); }
    } else render();
  };
  el.addEventListener("blur", () => done(true));
  el.addEventListener("keydown", e => {
    if (e.key === "Escape") { el.removeEventListener("blur", done); done(false); }
    if (e.key === "Enter" && (e.ctrlKey || el.tagName === "INPUT")) { e.preventDefault(); el.blur(); }
  });
}

/* ---------------------------------------------------------------- events */
document.addEventListener("click", async e => {
  if (e.target.closest("#lightbox")) return lightboxClick(e);
  const ce = e.target.closest("[data-chatcard],[data-openchat],[data-chat],[data-choose]");
  if (ce) {
    e.stopPropagation();
    if (ce.dataset.choose !== undefined) return chatAction("choose:" + ce.dataset.choose);
    if (ce.dataset.chat) return chatAction(ce.dataset.chat);
    if (ce.dataset.openchat) return showChat(S.view, ce.dataset.openchat, await api(`/api/chat?p=${encodeURIComponent(S.view)}&id=${encodeURIComponent(ce.dataset.openchat)}`).catch(() => null));
    return openChat(ce.dataset.chatcard);
  }
  const dz = e.target.closest("[data-dz]");
  if (dz) return designClick(dz, e);
  const el = e.target.closest("[data-nav],[data-tab],[data-act],[data-card],[data-goto],[data-milestone],[data-sess],[data-status],[data-add],[data-del],[data-edit],[data-star],[data-close],[data-save]");
  if (!el) { if (e.target.id === "drawer") closeDrawer(); return; }
  const ds = el.dataset;
  if (ds.nav) { S.view = ds.nav; localSet("view", S.view); S.board = null; await loadBoard(); render(); $("#main").scrollTop = 0; return; }
  if (ds.tab) { S.tab = ds.tab; localSet("tab", S.tab); renderMain(); $("#main").scrollTop = 0; return; }
  if (ds.close !== undefined) return closeDrawer();
  if (ds.save !== undefined) return saveDrawer();
  if (ds.sess) {
    if (ds.do === "hard sleep" && !confirm("Hard sleep stops this session's work right now (WIP commits, nothing merged). Continue?")) return;
    const r = await api("/api/session", { id: ds.sess, action: ds.do }).catch(err => ({ msg: err.message }));
    if (r.msg && !["sending", "ok", "hidden"].includes(r.msg)) toast(r.msg, true);
    await loadSessions(); render(); return;
  }
  if (ds.status) { const st = tbl("status"); await op({ op: "set", table: "status", row: st.rows[0].id, cells: { [statusCol(st) || "Status"]: ds.status } }); toast("Status: " + ds.status); return; }
  if (ds.card) { openEditor("kanban", ds.card); return; }
  if (ds.milestone) { S.filter.milestone = ds.milestone; S.tab = "kanban"; localSet("tab", "kanban"); renderMain(); return; }
  if (ds.goto) {
    S.tab = ds.goto; localSet("tab", S.tab);
    if (ds.lane) S.filter = { q: "", milestone: "", owner: "" };
    renderMain();
    if (ds.goto === "ideas") setTimeout(() => openEditor("ideas"), 50);
    if (ds.lane) setTimeout(() => document.querySelector(`.lane[data-lane="${CSS.escape(ds.lane)}"]`)?.scrollIntoView({ inline: "center", behavior: "smooth" }), 50);
    return;
  }
  if (ds.add) return openEditor(ds.add);
  if (ds.del) {
    const t = tbl(tkey(el));
    if (!confirm("Delete this row?")) return;
    await op({ op: "delete", table: t.key, row: ds.del }); toast("Deleted"); return;
  }
  if (ds.edit) return editCell(el);
  if (ds.star) {
    const tr = el.closest("tr"), n = Number(ds.star);
    await op({ op: "set", table: tkey(el), row: tr.dataset.row, cells: { Rating: n } }); return;
  }
  const act = ds.act, p = project();
  try {
    if (act === "goodnight") {
      const ss = S.sessions, open = ss.cards.filter(c => c.running).map(c => c.name);
      if (!confirm(`Good night: every open session goes into hard sleep (stops right now, WIP commits, nothing merged):\n${open.join(", ")}\n\nWhen all are done, the PC shuts down (2-minute cancel window).\nAfter 20 minutes it shuts down anyway, even if a session is not asleep. Only you can stop it.${ss.dry_run ? "\n\n(dry run: the PC will NOT shut down)" : ""}`)) return;
      toast((await api("/api/goodnight", {})).msg);
    } else if (act === "goodmorning") { toast((await api("/api/goodmorning", {})).msg === "ok" ? "Good morning - sessions are opening" : "Nothing to wake"); }
    else if (act === "lock-drop") {
      if (!confirm(`Remove ${ds.name} from the ${ds.kind} lock queue?`)) return;
      toast((await api("/api/locks/drop", { kind: ds.kind, sid: ds.sid })).msg); await loadSessions(); renderSide();
    } else if (act === "lock-free") {
      if (!confirm(`Free this ${ds.kind} lock?

${ds.owner}

Only do this if that job is really over (stale lock): a running Unity job keeps running, but the next session may start one in parallel.`)) return;
      toast((await api("/api/locks/free", { kind: ds.kind, path: ds.path })).msg); await loadSessions(); renderSide();
    }
    else if (act === "usage-wake") { toast((await api("/api/usage/wake", {})).msg); await loadSessions(); renderSide(); }
    else if (act === "cancel-shutdown") { await api("/api/cancel-shutdown", {}); toast("Stopped - the PC stays on"); await loadSessions(); renderSide(); }
    else if (act === "import" || act === "import-url") {
      if (act === "import" && !confirm("Re-import from Miro replaces this preview with the current Miro board (a backup of board.json is kept). Continue?")) return;
      await api("/api/import", { p: p.id, miro_url: $("#miroUrl")?.value || "" });
      S.jobs = await api("/api/jobs"); toast("Reading the Miro board…"); watchJob("import:" + p.id);
    } else if (act === "switch") {
      if (!confirm(`Switch ${p.name} to the app board?\n\nFrom now on Claude reads and writes this board with board.py and makes no Miro calls. Do this right after a fresh re-import, so nothing Claude wrote to Miro is lost.\n\nIf a Claude session for this project is open, the app tells it about the move.`)) return;
      const r = await api("/api/backend", { p: p.id, backend: "local", notify: true });
      toast(r.told.length ? "Switched - told " + r.told.join(", ") : "Switched to the app board");
      await loadProjects(); await loadBoard(); render();
    } else if (act === "outbox") {
      const r = await api("/api/outbox", { p: p.id }); toast(`${r.report.length} update(s) applied`); await loadBoard(true);
    } else if (act === "new-card") openEditor("kanban");
    else if (act === "new-session") { await api("/api/session/new", { p: p.id }); toast("Opening a Claude session…"); }
    else if (act === "quit") {
      if (!confirm("Quit the Orchestrator app? Phones and laptops can't reach it until it starts again (desktop shortcut or next login).")) return;
      toast((await api("/api/quit", {})).msg);
    }
    else if (act === "open-folder") await api("/api/open-folder", { path: p.root });
    else if (act === "open-repo") await api("/api/open-folder", { path: p.repo });
  } catch (err) { toast(err.message, true); }
});
async function watchJob(name) {
  for (let i = 0; i < 200; i++) {
    await new Promise(r => setTimeout(r, 1500));
    S.jobs = await api("/api/jobs");
    const j = S.jobs[name];
    renderMain();
    if (!j || j.state !== "running") {
      if (j?.state === "done") { toast("Import finished"); await loadProjects(); await loadBoard(); render(); }
      else if (j) toast(j.log.slice(-1)[0] || "Import failed", true);
      return;
    }
  }
}
document.addEventListener("change", async e => {
  const el = e.target;
  if (el.matches("select.chipsel[data-cell]")) {
    const tr = el.closest("tr");
    await op({ op: "set", table: tkey(el), row: tr.dataset.row, cells: { [el.dataset.cell]: el.value } });
    toast("Saved");
  } else if (el.id === "mview") {
    S.view = el.value; localSet("view", S.view); S.board = null; await loadBoard(); render(); $("#main").scrollTop = 0;
  } else if (el.id === "fm") { S.filter.milestone = el.value; renderMain(); }
  else if (el.id === "fo") { S.filter.owner = el.value; renderMain(); }
});
document.addEventListener("input", e => {
  if (e.target.id === "fq") {
    S.filter.q = e.target.value;
    clearTimeout(window._fq); window._fq = setTimeout(() => { renderMain(); const f = $("#fq"); f.focus(); f.setSelectionRange(f.value.length, f.value.length); }, 250);
  }
});
document.addEventListener("focusin", e => { if (e.target.matches("textarea.note, .dround textarea")) S.editing = true; });
document.addEventListener("focusout", e => { if (e.target.matches(".dround textarea")) { S.editing = false; designNoteChanged(e.target); } });
document.addEventListener("focusout", async e => {
  if (!e.target.matches("textarea.note")) return;
  S.editing = false;
  const st = tbl("status"), name = e.target.dataset.note;
  if ((st.rows[0].cells[name] || "") !== e.target.value) { await op({ op: "set", table: "status", row: st.rows[0].id, cells: { [name]: e.target.value } }); toast("Note saved"); }
});
document.addEventListener("keydown", e => {
  if ($("#lightbox")) { if (e.key === "Escape") closeLightbox(); else if (e.key === "ArrowRight") lbStep(1); else if (e.key === "ArrowLeft") lbStep(-1); return; }
  if (e.key === "Escape" && !$("#drawer").classList.contains("hidden")) closeDrawer();
  if (e.key === "Enter" && e.ctrlKey && !$("#drawer").classList.contains("hidden")) saveDrawer();
});
// drag and drop on the kanban
document.addEventListener("dragstart", e => { const c = e.target.closest?.(".card"); if (!c) return; e.dataTransfer.setData("text/plain", c.dataset.card); c.classList.add("dragging"); S.editing = true; });
document.addEventListener("dragend", e => { e.target.closest?.(".card")?.classList.remove("dragging"); S.editing = false; });
document.addEventListener("dragover", e => { const l = e.target.closest(".lane"); if (!l) return; e.preventDefault(); document.querySelectorAll(".lane.over").forEach(x => x !== l && x.classList.remove("over")); l.classList.add("over"); });
document.addEventListener("drop", async e => {
  const l = e.target.closest(".lane"); if (!l) return; e.preventDefault(); l.classList.remove("over"); S.editing = false;
  const id = e.dataTransfer.getData("text/plain"), k = tbl("kanban"), r = k.rows.find(x => x.id === id);
  if (!r || r.cells.Status === l.dataset.lane) return;
  const cells = { Status: l.dataset.lane };
  if (l.dataset.lane === "Done") { cells.Progress = 100; cells.Description = String(r.cells.Description || "").replace(/^[▰▱]+\s*\d+%/, "▰▰▰▰▰▰▰▰▰▰ 100%"); }
  await op({ op: "set", table: "kanban", row: id, cells }); toast(`Moved to ${l.dataset.lane}`);
});

/* ---------------------------------------------------------------- designs (pick / rework / merge) */
const KIND = { finished: ["✓ Finished", "#b3e65f"], rework: ["↻ Rework", "#ffcf9a"], merge: ["⧉ Merge", "#dedaff"] };
S.dz = {};       // round id -> {items, note, sel:Set, edit}
let dzSaveT = {};
function dzState(r) {
  if (!S.dz[r.id]) {
    const src = r.draft || (r.status !== "open" ? r.verdicts : null) || {};
    S.dz[r.id] = { items: (src.items || []).map(i => ({ ...i, options: [...i.options] })), note: src.note || "", sel: new Set(), edit: r.status === "open" };
  }
  return S.dz[r.id];
}
function dImg(r, f) { return `/api/designs/file?p=${encodeURIComponent(S.view)}&r=${encodeURIComponent(r.id)}&f=${encodeURIComponent(f)}&v=${r.mtime || 0}`; }
function findRound(id) { return (S.board.designs || []).find(r => r.id === id); }

function renderDesigns() {
  const rounds = S.board.designs || [];
  if (!rounds.length) return `<div class="empty">No design rounds yet.<br><span style="font-size:13px">When Claude has visual options for you to choose from (characters, sprites, screens), they appear here as cards you mark Finished, Rework or Merge.</span></div>`;
  const open = rounds.filter(r => r.status !== "closed"), closed = rounds.filter(r => r.status === "closed");
  let h = `<div class="intro">Tap options to select them, then mark them: <b>Finished</b> (pick it), <b>Rework</b> (with a note what to change; select several to send them in different directions, one rework note each) or <b>Merge</b> (select several and describe how to combine them). 🔍 zooms. Submit sends your answers to the project's Claude session.</div>`;
  h += open.map(roundHtml).join("");
  if (closed.length) h += `<details class="dclosed"><summary>${closed.length} closed round(s)</summary>${closed.map(roundHtml).join("")}</details>`;
  return h;
}
function roundHtml(r) {
  const z = dzState(r), editing = z.edit;
  const tags = {};
  z.items.forEach((it, i) => it.options.forEach(o => (tags[o] ||= []).push([it.kind, i])));
  const statusChip = { open: ["waiting for you", "#ffd6e7"], answered: ["answered", "#d5f692"], closed: ["closed", "#e7e7e7"] }[r.status] || [r.status, "#e7e7e7"];
  let h = `<div class="panel dround" data-round="${esc(r.id)}">
    <div class="dhead"><div><h2>${r.card ? `<span class="muted">${esc(r.card)}</span> ` : ""}${esc(r.title || r.id)}</h2>
      <div class="muted dmeta">${esc(r.id)}${r.created ? " · " + esc(r.created) : ""} · ${(r.options || []).length} options
      <span class="chip" style="background:${statusChip[1]}">${statusChip[0]}</span>${r.answered ? ` <span class="muted">${esc(r.answered.replace("T", " ").slice(0, 16))}</span>` : ""}</div></div>
      ${r.sheet ? `<button class="btn small" data-dz="zoom" data-round="${esc(r.id)}" data-sheet="1">🗺 Full sheet</button>` : ""}</div>
    ${r.note ? `<div class="intro" style="margin:8px 0 0">${esc(r.note)}</div>` : ""}
    ${(r.problems || []).length ? `<div class="dprob">⚠ ${r.problems.map(esc).join("<br>⚠ ")}</div>` : ""}
    <div class="dgrid">`;
  (r.options || []).forEach(o => {
    const imgs = o.images || [], sel = z.sel.has(o.id);
    h += `<div class="dopt ${sel ? "sel" : ""} ${editing ? "" : "ro"}" data-dz="opt" data-round="${esc(r.id)}" data-opt="${esc(o.id)}">
      <div class="dimg">${imgs[0] ? `<img src="${dImg(r, imgs[0])}" alt="" loading="lazy">` : `<span class="muted">no image</span>`}
        <button class="dzoom" data-dz="zoom" data-round="${esc(r.id)}" data-opt="${esc(o.id)}" data-i="0" title="Zoom">🔍</button>
        ${editing ? `<span class="dcheck">${sel ? "✓" : ""}</span>` : ""}</div>
      ${imgs.length > 1 ? `<div class="dthumbs">${imgs.slice(1).map((f, i) => `<img src="${dImg(r, f)}" alt="" loading="lazy" data-dz="zoom" data-round="${esc(r.id)}" data-opt="${esc(o.id)}" data-i="${i + 1}">`).join("")}</div>` : ""}
      <div class="dlabel"><b>${esc(o.id)}</b>${o.label && o.label !== o.id ? " · " + esc(o.label) : ""}</div>
      ${o.desc ? `<div class="ddesc">${esc(o.desc)}</div>` : ""}
      ${(tags[o.id] || []).length ? `<div class="dtags">${tags[o.id].map(([k, i]) => `<span class="chip" style="background:${KIND[k][1]}" title="verdict ${i + 1}">${KIND[k][0]}</span>`).join("")}</div>` : ""}
    </div>`;
  });
  h += `</div>`;
  if (editing) {
    const n = z.sel.size, ids = [...z.sel].join(", ");
    h += `<div class="dbar ${n ? "on" : ""}"><span>${n ? `<b>${n}</b> selected: ${esc(ids)}` : "Select options above"}</span>
      <button class="btn small" data-dz="mark" data-kind="finished" data-round="${esc(r.id)}" ${n ? "" : "disabled"}>✓ Finished</button>
      <button class="btn small" data-dz="mark" data-kind="rework" data-round="${esc(r.id)}" ${n ? "" : "disabled"}>↻ Rework${n > 1 ? " each" : ""}</button>
      <button class="btn small" data-dz="mark" data-kind="merge" data-round="${esc(r.id)}" ${n > 1 ? "" : "disabled"} title="Select two or more">⧉ Merge</button>
      ${n ? `<span class="linky" data-dz="clear" data-round="${esc(r.id)}">clear</span>` : ""}</div>`;
  }
  // verdict list
  h += `<div class="dverdicts">`;
  z.items.forEach((it, i) => {
    h += `<div class="dv"><span class="chip" style="background:${KIND[it.kind][1]}">${KIND[it.kind][0]}</span> <b>${esc(it.options.join(" + "))}</b>
      ${editing ? `<span class="linky dvx" data-dz="del" data-round="${esc(r.id)}" data-i="${i}" title="Remove">✕</span>` : ""}
      ${it.kind === "finished" && !editing ? (it.note ? `<div class="ddesc">${esc(it.note)}</div>` : "") :
        editing ? `<textarea class="dnote" data-round="${esc(r.id)}" data-i="${i}" placeholder="${it.kind === "merge" ? "How to combine them, e.g. head from S5 but red candles, upper body from S4, legs mixed S3/S4" : it.kind === "rework" ? "What to change" : "Optional note"}">${esc(it.note || "")}</textarea>`
        : `<div class="ddesc">${esc(it.note || "")}</div>`}</div>`;
  });
  if (!z.items.length && !editing) h += `<div class="muted">No verdicts.</div>`;
  h += `</div>`;
  if (editing) {
    h += `<textarea class="dnote dgen" data-round="${esc(r.id)}" data-general="1" placeholder="Optional note for the whole round">${esc(z.note)}</textarea>
      <div class="row" style="margin-top:10px;gap:8px"><button class="btn primary" data-dz="submit" data-round="${esc(r.id)}">Submit answers</button>
      ${r.status !== "open" ? `<button class="btn" data-dz="cancel-edit" data-round="${esc(r.id)}">Cancel</button>` : ""}
      <span class="muted" style="font-size:12.5px">${z.items.length} verdict(s) · drafts are saved automatically</span></div>`;
  } else {
    if (z.note) h += `<div class="ddesc" style="margin-top:8px"><b>Note:</b> ${esc(z.note)}</div>`;
    h += `<div class="row" style="margin-top:10px;gap:8px"><button class="btn small" data-dz="edit" data-round="${esc(r.id)}">Change answers</button>
      ${r.status === "answered" ? `<span class="linky" data-dz="close" data-round="${esc(r.id)}">mark closed</span>` : ""}
      ${r.status === "closed" ? `<span class="linky" data-dz="reopen" data-round="${esc(r.id)}">reopen</span>` : ""}</div>`;
  }
  return h + `</div>`;
}
function rerenderRound(id) {
  const el = document.querySelector(`.dround[data-round="${CSS.escape(id)}"]`), r = findRound(id);
  if (el && r) el.outerHTML = roundHtml(r);
}
function saveDraft(id) {
  clearTimeout(dzSaveT[id]);
  dzSaveT[id] = setTimeout(() => {
    const z = S.dz[id];
    api("/api/designs/draft", { p: S.view, round: id, items: z.items, note: z.note }).catch(e => toast(e.message, true));
  }, 600);
}
async function designClick(el, e) {
  const ds = el.dataset, id = ds.round, r = findRound(id);
  if (!r) return;
  const z = dzState(r);
  if (ds.dz === "zoom") { e.stopPropagation(); return openLightbox(r, ds.sheet ? null : ds.opt, Number(ds.i || 0)); }
  if (ds.dz === "opt") { if (!z.edit) return; z.sel.has(ds.opt) ? z.sel.delete(ds.opt) : z.sel.add(ds.opt); return rerenderRound(id); }
  if (ds.dz === "clear") { z.sel.clear(); return rerenderRound(id); }
  if (ds.dz === "mark") {
    const sel = [...z.sel];
    if (ds.kind === "merge") z.items.push({ kind: "merge", options: sel, note: "" });
    else sel.forEach(o => {   // one verdict per option: own rework note each; replaces an earlier finished/rework of it
      z.items = z.items.filter(it => !(it.options.length === 1 && it.options[0] === o && it.kind !== "merge" && (ds.kind === "finished" || it.kind === "finished")));
      z.items.push({ kind: ds.kind, options: [o], note: "" });
    });
    z.sel.clear(); rerenderRound(id); saveDraft(id);
    if (ds.kind !== "finished") setTimeout(() => { const t = [...document.querySelectorAll(`.dround[data-round="${CSS.escape(id)}"] textarea.dnote:not(.dgen)`)].find(x => !x.value); t?.focus(); }, 30);
    return;
  }
  if (ds.dz === "del") { z.items.splice(Number(ds.i), 1); rerenderRound(id); saveDraft(id); return; }
  if (ds.dz === "edit") { z.edit = true; return rerenderRound(id); }
  if (ds.dz === "cancel-edit") { delete S.dz[id]; return rerenderRound(id); }
  if (ds.dz === "submit") {
    document.querySelectorAll(`.dround[data-round="${CSS.escape(id)}"] textarea`).forEach(designNoteChanged);
    const miss = z.items.find(it => it.kind !== "finished" && !String(it.note || "").trim());
    if (miss) { toast(`${KIND[miss.kind][0]} ${miss.options.join(" + ")}: please write a note`, true); return; }
    try {
      await api("/api/designs/submit", { p: S.view, round: id, items: z.items, note: z.note });
      delete S.dz[id]; toast("Answers sent"); await loadBoard(true); await loadProjects(); renderSide();
    } catch (err) { toast(err.message, true); }
    return;
  }
  if (ds.dz === "close" || ds.dz === "reopen") {
    await api("/api/designs/status", { p: S.view, round: id, status: ds.dz === "close" ? "closed" : "open" }).catch(err => toast(err.message, true));
    delete S.dz[id]; await loadBoard(true); await loadProjects(); renderSide();
  }
}
function designNoteChanged(t) {
  const z = S.dz[t.dataset.round]; if (!z) return;
  if (t.dataset.general) { if (z.note === t.value) return; z.note = t.value; }
  else { const it = z.items[Number(t.dataset.i)]; if (!it || it.note === t.value) return; it.note = t.value; }
  saveDraft(t.dataset.round);
}
document.addEventListener("input", e => { if (e.target.matches(".dround textarea")) designNoteChanged(e.target); });

/* lightbox: pixel-art zoom, arrows between images of the option (or the whole round) */
let LB = null;
function openLightbox(r, optId, i) {
  const list = [];
  if (r.sheet) list.push([r.sheet, "Full sheet"]);
  (r.options || []).forEach(o => (o.images || []).forEach((f, k) => list.push([f, `${o.id}${o.label && o.label !== o.id ? " · " + o.label : ""} (${k + 1}/${o.images.length})`, o.id, k])));
  let idx = optId == null ? 0 : list.findIndex(x => x[2] === optId && x[3] === i);
  openLightboxList(list, Math.max(0, idx), f => dImg(r, f));
}
// list: [[file, label], ...]; url(file) -> src. Videos (.mp4/.webm) play in a <video>.
function openLightboxList(list, idx, url) {
  closeLightbox();
  LB = { list, idx, zoom: 0, url };
  const d = document.createElement("div"); d.id = "lightbox"; document.body.appendChild(d); drawLightbox();
}
function drawLightbox() {
  const { list, idx, zoom, url } = LB, [f, label] = list[idx], src = url(f);
  const media = /\.(mp4|webm)$/i.test(f) ? `<video src="${src}" controls autoplay loop muted playsinline></video>`
    : `<img src="${src}" alt="" ${zoom ? `onload="this.style.width=this.naturalWidth*${zoom}+'px'"` : ""}>`;
  $("#lightbox").innerHTML = `<div class="lbbar"><span class="lbt">${esc(label)}</span>
    ${[0, 1, 2, 4, 8].map(z => `<button class="btn small ${zoom === z ? "primary" : ""}" data-lbz="${z}">${z ? z + "×" : "Fit"}</button>`).join("")}
    ${list.length > 1 ? `<button class="btn small" data-lb="-1">‹</button><button class="btn small" data-lb="1">›</button>` : ""}<button class="btn small" data-lbx>✕</button></div>
    <div class="lbview ${zoom ? "" : "fit"}">${media}</div>`;
}
function lbStep(d) { LB.idx = (LB.idx + d + LB.list.length) % LB.list.length; drawLightbox(); }
function closeLightbox() { $("#lightbox")?.remove(); LB = null; }
function lightboxClick(e) {
  const b = e.target.closest("[data-lbz],[data-lb],[data-lbx]");
  if (b?.dataset.lbz !== undefined) { LB.zoom = Number(b.dataset.lbz); return drawLightbox(); }
  if (b?.dataset.lb) return lbStep(Number(b.dataset.lb));
  if (b || e.target.classList.contains("lbview")) closeLightbox();
}
document.addEventListener("wheel", e => {
  if (!LB || !e.ctrlKey) return;
  e.preventDefault();
  const steps = [0, 1, 2, 4, 8], i = steps.indexOf(LB.zoom);
  LB.zoom = steps[Math.min(steps.length - 1, Math.max(0, i + (e.deltaY < 0 ? 1 : -1)))]; drawLightbox();
}, { passive: false });

/* ---------------------------------------------------------------- file drop for "Tasks for you" */
function fileKey(t, r) { return rowKey(t, r).replace(/[^A-Za-z0-9_-]/g, "_"); }
function fmtSize(n) { return n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB"; }
function fileCell(t, r) {
  const key = fileKey(t, r), list = (S.board.uploads || {})[key] || [];
  const href = f => `/api/uploads/file?p=${encodeURIComponent(S.view)}&task=${encodeURIComponent(key)}&name=${encodeURIComponent(f.name)}`;
  return `<td class="filecell"><div class="filedrop" data-fkey="${esc(key)}" data-frow="${esc(r.id)}">
    ${list.map(f => `<div class="fitem"><a href="${href(f)}" target="_blank" download="${esc(f.name)}" title="${fmtSize(f.size)}">📄 ${esc(f.name)}</a>
      <span class="linky" data-fdel="${esc(f.name)}" title="Remove">✕</span></div>`).join("")}
    <label class="fpick">📎 ${list.length ? "Add files" : "Drop files here or tap"}<input type="file" multiple class="filepick" hidden></label>
    <div class="fprog"></div></div></td>`;
}
function uploadOne(key, file, onProgress) {
  return new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/upload?p=${encodeURIComponent(S.view)}&task=${encodeURIComponent(key)}&name=${encodeURIComponent(file.name)}`);
    x.setRequestHeader("Content-Type", "application/octet-stream");
    x.upload.onprogress = e => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch { /* */ } x.status === 200 ? res(j) : rej(new Error(j.error || "upload failed")); };
    x.onerror = () => rej(new Error("upload failed (connection)"));
    x.send(file);
  });
}
async function syncResultCell(rowId, key, deliver) {
  // keep one "📎 Files ..." line in "Your result" so Claude sees what was delivered and where it is
  await loadBoard();
  const t = tbl("user_tasks"), r = t.rows.find(x => x.id === rowId), rc = col(t, "Your result");
  const list = (S.board.uploads || {})[key] || [];
  const dir = (project().root + "/uploads/" + key).replace(/\//g, "\\");
  const keep = String(r.cells[rc?.name] ?? "").split("\n").filter(l => !l.startsWith("📎 Files")).join("\n").trim();
  const line = list.length ? `📎 Files in ${dir}: ${list.map(f => f.name).join(", ")}` : "";
  const cells = {};
  if (rc) cells[rc.name] = [keep, line].filter(Boolean).join("\n");
  if (deliver && list.length && ["Open", "In progress", ""].includes(r.cells.Status || "")) cells.Status = "Delivered";
  if (Object.keys(cells).length) await op({ op: "set", table: "user_tasks", row: rowId, cells });
  else render();
}
async function uploadFiles(zone, files) {
  const key = zone.dataset.fkey, rowId = zone.dataset.frow, prog = zone.querySelector(".fprog");
  if (!files.length) return;
  S.editing = true;
  let done = 0;
  try {
    for (const f of files) {
      await uploadOne(key, f, p => { prog.textContent = `Uploading ${done + 1}/${files.length}: ${f.name} ${Math.round(p * 100)}%`; });
      done++;
    }
    toast(`${done} file(s) delivered - status set to Delivered`);
  } catch (e) { toast(e.message, true); }
  finally { S.editing = false; }
  await syncResultCell(rowId, key, done > 0);
}
document.addEventListener("dragover", e => {
  if (![...(e.dataTransfer?.types || [])].includes("Files")) return;
  e.preventDefault();   // never let a dropped file replace the app page
  const z = e.target.closest?.(".filedrop");
  document.querySelectorAll(".filedrop.over").forEach(x => x !== z && x.classList.remove("over"));
  z?.classList.add("over");
  e.dataTransfer.dropEffect = z ? "copy" : "none";
});
document.addEventListener("drop", e => {
  if (![...(e.dataTransfer?.types || [])].includes("Files")) return;
  e.preventDefault(); e.stopImmediatePropagation();
  document.querySelectorAll(".filedrop.over").forEach(x => x.classList.remove("over"));
  const z = e.target.closest?.(".filedrop");
  if (z) uploadFiles(z, [...e.dataTransfer.files]);
  else toast("Drop the files on a task's 📎 field", true);
}, true);
document.addEventListener("change", e => {
  if (!e.target.matches("input.filepick")) return;
  uploadFiles(e.target.closest(".filedrop"), [...e.target.files]);
});
document.addEventListener("click", async e => {
  const d = e.target.closest("[data-fdel]");
  if (!d) return;
  e.stopImmediatePropagation();
  const z = d.closest(".filedrop");
  if (!confirm(`Remove ${d.dataset.fdel}?`)) return;
  try {
    await api("/api/uploads/delete", { p: S.view, task: z.dataset.fkey, name: d.dataset.fdel });
    await syncResultCell(z.dataset.frow, z.dataset.fkey, false);
  } catch (err) { toast(err.message, true); }
}, true);

/* ---------------------------------------------------------------- usage (usage_status.py + usage_guard.py) */
function usageColor(pct, u, lim) { return pct >= (lim || u?.usage_pause_pct || 90) ? "#e5484d" : pct >= 70 ? "#e3b21c" : "#2f9e6a"; }
function usageHtml(u) {
  if (!u) return "";
  const w = (x, label) => {
    if (!x || x.used_percentage == null) return "";
    const pct = Math.round(x.used_percentage);
    const reset = x.resets_at ? new Date(x.resets_at * 1000) : null;
    const rt = reset ? (label === "5h" ? reset.toTimeString().slice(0, 5) : reset.toLocaleDateString(undefined, { weekday: "short" }) + " " + reset.toTimeString().slice(0, 5)) : "";
    return `<div class="urow"><span class="ul">${label}</span><span class="ubar"><span style="width:${Math.min(100, pct)}%;background:${usageColor(pct, u, label === "5h" ? u.usage_pause_pct : u.usage_week_stop_pct)}"></span><i style="left:${label === "5h" ? u.usage_pause_pct : u.usage_week_stop_pct}%"></i></span><b>${pct}%</b></div>
      ${rt ? `<div class="ureset">resets ${esc(rt)}</div>` : ""}`;
  };
  const age = u.updated ? Math.round((Date.now() / 1000 - u.updated) / 60) : null;
  let h = `<div class="usage"><div class="uhead">Usage <span class="muted">${age == null ? "· waiting for a session reply" : age < 2 ? "· now" : `· ${age} min ago`}</span></div>
    ${w(u.five_hour, "5h")}${w(u.seven_day, "week")}`;
  if (u.paused) h += `<div class="unote paused">⏸ ${esc(u.note)}</div><button class="btn small" data-act="usage-wake">Wake them now</button>`;
  else if (u.note) h += `<div class="unote">${esc(u.note)}</div>`;
  h += `<div class="uset"><label><input type="checkbox" id="uauto" ${u.usage_auto_pause ? "checked" : ""}> Auto-pause at</label>
    <select id="upct">${[75, 80, 85, 90, 95].map(v => `<option ${v === u.usage_pause_pct ? "selected" : ""}>${v}</option>`).join("")}</select>%
    · week at <select id="uwpct">${[90, 95, 97, 98, 99].map(v => `<option ${v === u.usage_week_stop_pct ? "selected" : ""}>${v}</option>`).join("")}</select>%</div></div>`;
  return h;
}
document.addEventListener("change", async e => {
  if (e.target.id !== "uauto" && e.target.id !== "upct" && e.target.id !== "uwpct") return;
  try {
    await api("/api/usage/config", { usage_auto_pause: $("#uauto").checked, usage_pause_pct: Number($("#upct").value), usage_week_stop_pct: Number($("#uwpct").value) });
    await loadSessions(); renderSide(); toast("Saved");
  } catch (err) { toast(err.message, true); }
});

/* ---------------------------------------------------------------- tool locks (locks.py) */
function locksHtml(L) {
  if (!L || !L.locks) return "";
  const ago = s => { const m = Math.round((Date.now() / 1000 - s) / 60); return m < 1 ? "now" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };
  let h = `<div class="locks"><div class="uhead">Tool locks</div>`;
  for (const [kind, k] of Object.entries(L.locks)) {
    const held = k.slots.filter(s => s.held).length;
    h += `<div class="lkind"><div class="lrow"><b>${esc(kind)}</b><span class="lslots">${k.slots.map(s => `<i class="${s.held ? "on" : ""}" title="${esc(s.held ? s.owner : "free")}"></i>`).join("")}</span><span class="muted">${held}/${k.slots.length}</span></div>`;
    for (const s of k.slots.filter(s => s.held))
      h += `<div class="lhold" title="${esc(s.path)}">🔒 ${esc(s.owner)} <span class="linky" data-act="lock-free" data-kind="${esc(kind)}" data-path="${esc(s.path)}" data-owner="${esc(s.owner)}">free</span></div>`;
    for (const r of k.reserved)
      h += `<div class="lres">⏳ reserved for ${esc(r.name)}${r.what ? " · " + esc(r.what) : ""} (${Math.max(0, Math.ceil(r.left_s / 60))} min)</div>`;
    k.queue.forEach((e, i) => {
      h += `<div class="lq">${i + 1}. ${esc(e.name)}${e.what ? " · " + esc(e.what) : ""} <span class="muted">${ago(e.at)}</span> <span class="linky" data-act="lock-drop" data-kind="${esc(kind)}" data-sid="${esc(e.sid)}" data-name="${esc(e.name)}">✕</span></div>`;
    });
    h += `</div>`;
  }
  return h + `</div>`;
}

/* ---------------------------------------------------------------- current version (builds.py) */
function versionPanel() {
  const list = S.board.builds || [];
  if (!list.length) return `<div class="panel vpanel" style="margin-bottom:14px"><h2>Current version</h2><div class="muted">No build yet. Claude registers each build with <code>board.py build add --version 0.0.1 --path &lt;exe|zip|apk&gt; --image &lt;screenshot&gt;</code>.</div></div>`;
  const b = list[list.length - 1], it = b.preview != null ? S.board.gallery?.items?.[b.preview] : null;
  const dl = v => `/api/build/download?p=${encodeURIComponent(S.view)}&v=${encodeURIComponent(v)}`;
  const single = x => ["exe", "zip", "apk", "other"].includes(x.kind) && x.path;
  const older = list.slice(0, -1).reverse().slice(0, 6);
  return `<div class="panel vpanel" style="margin-bottom:14px"><h2>Current version</h2>
    <div class="vrow">${it ? `<div class="gimg vimg" data-gzoom="${it.id}">${gThumb(it)}</div>` : ""}
      <div class="vinfo"><div class="vnum">v${esc(b.version)}</div>
        <div class="muted" style="font-size:12.5px">${esc(gDate(b.created))}${b.by ? " · " + esc(b.by) : ""}${b.card ? " · " + esc(b.card) : ""}${b.commit ? ` · <code>${esc(b.commit.slice(0, 8))}</code>` : ""}</div>
        ${b.notes ? `<div class="vnotes">${esc(b.notes)}</div>` : ""}
        <div class="row" style="gap:6px;margin-top:8px;flex-wrap:wrap">
          ${b.kind === "exe" ? `<button class="btn small primary" data-vrun="${esc(b.version)}">▶ Start on PC</button>` : ""}
          ${b.path ? `<button class="btn small" data-vopen="${esc(b.version)}">📂 Open folder</button>` : ""}
          ${single(b) ? `<a class="btn small" href="${dl(b.version)}" download>⬇ Download ${esc(b.kind)}</a>` : ""}
          ${it ? `<button class="btn small" data-ginfo="${it.id}">ℹ More info</button>` : ""}</div></div></div>
    ${older.length ? `<details class="volder"><summary>Older versions (${list.length - 1})</summary>${older.map(o =>
      `<div class="vold"><b>v${esc(o.version)}</b> <span class="muted">${esc(gDate(o.created).slice(0, 10))}</span> ${esc(o.notes || "")}
        ${single(o) ? `<a class="linky" href="${dl(o.version)}" download>⬇</a>` : ""}${o.preview != null ? ` <span class="linky" data-ginfo="${o.preview}">#${o.preview}</span>` : ""}</div>`).join("")}</details>` : ""}</div>`;
}
document.addEventListener("click", async e => {
  const el = e.target.closest("[data-vrun],[data-vopen]");
  if (!el) return;
  e.stopImmediatePropagation();
  try {
    if (el.dataset.vrun) {
      if (!confirm(`Start version ${el.dataset.vrun} on the PC?`)) return;
      await api("/api/build/run", { p: S.view, version: el.dataset.vrun }); toast("Started on the PC");
    } else { await api("/api/build/open", { p: S.view, version: el.dataset.vopen }); toast("Folder opened on the PC"); }
  } catch (err) { toast(err.message, true); }
}, true);

/* ---------------------------------------------------------------- art board (gallery.py) */
S.gfolder = localGet("gfolder") || ""; S.gq = ""; S.gall = false;
const GSTATUS = { current: ["current", "#adf0c7"], superseded: ["older version", "#e7e7e7"], rejected: ["rejected", "#ffc6c6"], archived: ["archived", "#d0d0d0"] };
const GKIND = { sprite: "🧩", render: "🎬", screenshot: "📸", gif: "🎞", video: "🎥", concept: "✏", ui: "🖼", other: "📄" };
function gItems() { return Object.values(S.board?.gallery?.items || {}); }
function gUrl(it) { return `/api/gallery/file?p=${encodeURIComponent(S.view)}&id=${it.id}&v=${encodeURIComponent(it.file)}`; }
function gIsVideo(it) { return /\.(mp4|webm)$/i.test(it.file); }
function gThumb(it, cls = "") {
  return gIsVideo(it) ? `<video class="${cls}" src="${gUrl(it)}" muted loop autoplay playsinline preload="metadata"></video>`
    : `<img class="${cls}" src="${gUrl(it)}" alt="" loading="lazy">`;
}
function gDate(s) { return String(s || "").slice(0, 16).replace("T", " "); }
function gVisible(it) {
  if (!S.gall && it.status !== "current") return false;
  if (!S.gq) return true;
  const q = S.gq.toLowerCase().replace(/^#(?=\d)/, "");
  if (/^\d+$/.test(q)) return String(it.id) === q;
  return [it.title, it.folder, it.reason, it.model, it.card, it.by, (it.tags || []).join(" "), it.prompt].join(" ").toLowerCase().includes(q);
}
function renderGallery() {
  const items = gItems();
  let h = `<div class="intro">Screenshots, GIFs, renders and sprites from the Claude sessions, in folders. Every file keeps a permanent <b>#ID</b>; <b>ℹ More info</b> shows when, with which model and why it was made and where it was used. To go back to an older version, tell the session e.g. "go back to the sprite #12".</div>`;
  if (!items.length) return h + `<div class="panel muted">The art board is empty. Claude sessions add pictures here with <code>board.py gallery add &lt;file&gt; --folder "Characters/Dragon" --reason "..."</code>.</div>`;
  const vis = items.filter(gVisible), f = S.gfolder;
  // folder tree from all items (so a folder does not vanish when filtered)
  const counts = {};
  vis.forEach(it => { const parts = it.folder.split("/"); for (let i = 1; i <= parts.length; i++) { const k = parts.slice(0, i).join("/"); counts[k] = (counts[k] || 0) + 1; } });
  const folders = Object.keys(counts).sort((a, b) => a.localeCompare(b));
  const crumbs = [`<span class="linky" data-gfolder="">All</span>`].concat(f ? f.split("/").map((p, i, a) => `<span class="linky" data-gfolder="${esc(a.slice(0, i + 1).join("/"))}">${esc(p)}</span>`) : []);
  h += `<div class="gtools"><input id="gq" placeholder="Search or #ID" value="${esc(S.gq)}">
    <label class="muted"><input type="checkbox" id="gall" ${S.gall ? "checked" : ""}> show older / rejected versions</label>
    <select id="gfsel" class="gfsel"><option value="">All folders (${vis.length})</option>${folders.map(k => `<option value="${esc(k)}" ${k === f ? "selected" : ""}>${"  ".repeat(k.split("/").length - 1)}${esc(k.split("/").pop())} (${counts[k]})</option>`).join("")}</select></div>
    <div class="glayout"><nav class="gtree">${[["", "All", vis.length]].concat(folders.map(k => [k, k.split("/").pop(), counts[k]])).map(([k, name, n]) =>
      `<div class="gfold ${k === f ? "on" : ""}" style="padding-left:${8 + (k ? k.split("/").length : 0) * 12}px" data-gfolder="${esc(k)}">📁 ${esc(name)} <span class="muted">${n}</span></div>`).join("")}</nav><div class="gmain">
    <div class="gcrumbs">${crumbs.join(" / ")}</div>`;
  // subfolders of the current folder as tiles, then the items directly in it
  const depth = f ? f.split("/").length : 0;
  const subs = folders.filter(k => (f ? k.startsWith(f + "/") : true) && k.split("/").length === depth + 1);
  const here = vis.filter(it => it.folder === f || (!f && !it.folder)).sort((a, b) => b.id - a.id);
  const all = S.gq ? vis.slice().sort((a, b) => b.id - a.id) : here;   // search covers every folder
  if (!S.gq && subs.length) h += `<div class="ggrid">${subs.map(k => {
    const last = vis.filter(it => it.folder === k || it.folder.startsWith(k + "/")).sort((a, b) => b.id - a.id).slice(0, 4);
    return `<div class="gtile gfoldtile" data-gfolder="${esc(k)}"><div class="gmini">${last.map(it => gThumb(it)).join("")}</div><div class="gname">📁 ${esc(k.split("/").pop())} <span class="muted">${counts[k]}</span></div></div>`;
  }).join("")}</div>`;
  if (all.length) h += `<div class="ggrid">${all.map(it => {
    const st = GSTATUS[it.status] || [it.status, "#e7e7e7"];
    return `<div class="gtile ${it.status !== "current" ? "old" : ""}"><div class="gimg" data-gzoom="${it.id}">${gThumb(it)}</div>
      <div class="gname"><b>#${it.id}</b> ${esc(it.title)}</div>
      <div class="gmeta">${GKIND[it.kind] || ""} ${esc(gDate(it.created).slice(0, 10))}${it.card ? " · " + esc(it.card) : ""}${S.gq && it.folder !== f ? ` · <span class="muted">${esc(it.folder)}</span>` : ""}
        ${it.status !== "current" ? `<span class="chip" style="background:${st[1]}">${st[0]}</span>` : ""}</div>
      <button class="btn small ginfo" data-ginfo="${it.id}">ℹ More info</button></div>`;
  }).join("")}</div>`;
  else if (!subs.length || S.gq) h += `<div class="muted" style="padding:20px 0">Nothing here${S.gq ? " for this search" : ""}.</div>`;
  return h + `</div></div>`;
}
function gInfo(id) {
  const data = S.board.gallery, it = data.items[String(id)];
  if (!it) return;
  const anc = [], kids = gItems().filter(x => x.parent === it.id).map(x => x.id);
  for (let p = it.parent, seen = new Set([it.id]); p != null && data.items[p] && !seen.has(p); p = data.items[p].parent) { seen.add(p); anc.unshift(p); }
  const chain = anc.concat([it.id]).map(x => { const o = data.items[x]; return `<div class="gchain ${x === it.id ? "on" : ""}" data-ginfo="${x}">${gThumb(o)}<span>#${x}</span></div>`; }).join('<span class="garrow">→</span>');
  const row = (k, v) => v ? `<tr><th>${k}</th><td>${v}</td></tr>` : "";
  const st = GSTATUS[it.status] || [it.status, "#e7e7e7"];
  const back = `Go back to the ${it.kind === "other" ? "art" : it.kind} #${it.id} (${it.title}) - restore it with: board.py gallery get ${it.id}`;
  $("#ginfo")?.remove();
  const d = document.createElement("div"); d.id = "ginfo";
  d.innerHTML = `<div class="gpanel"><div class="chathead"><div class="ct"><b>#${it.id}</b> ${esc(it.title)}<div class="muted" style="font-size:12px">📁 ${esc(it.folder)} <span class="chip" style="background:${st[1]}">${st[0]}</span></div></div>
      <button class="btn small" data-gclose>✕</button></div>
    <div class="gbody"><div class="gbig" data-gzoom="${it.id}">${gThumb(it)}</div>
    <table class="ginfotab">
      ${row("ID", `<b>#${it.id}</b>`)}${row("Created", esc(gDate(it.created)) + (it.by ? " by " + esc(it.by) : ""))}${row("Model / tool", esc(it.model))}
      ${row("Why", esc(it.reason))}${row("Card", esc(it.card))}${row("Kind", (GKIND[it.kind] || "") + " " + esc(it.kind))}${row("Tags", esc((it.tags || []).join(", ")))}
      ${it.prompt ? row("Prompt", `<details><summary>show</summary><div class="gpre">${esc(it.prompt)}</div></details>`) : ""}
      ${row("Source", `<span class="gpath">${esc(it.source)}</span>`)}${row("Stored as", `<span class="gpath">${esc(it.file)}</span>`)}</table>
    ${anc.length || kids.length ? `<h3>Versions</h3><div class="gchainrow">${chain}</div>${kids.length ? `<div class="muted" style="font-size:12.5px;margin-top:4px">Made from it: ${kids.map(k => `<span class="linky" data-ginfo="${k}">#${k}</span>`).join(", ")}</div>` : ""}` : ""}
    <h3>History</h3><div class="ghist">${it.history.slice().reverse().map(h => `<div><span class="muted">${esc(gDate(h.at))}</span> <b>${esc(h.by)}</b>: ${esc(h.what)}</div>`).join("")}</div>
    <div class="gactions">
      <button class="btn small" data-gcopy="${esc(back)}">📋 Copy "go back to #${it.id}"</button>
      <a class="btn small" href="${gUrl(it)}" download="${esc(it.file.split("/").pop())}">⬇ Download</a>
      <select class="chipsel" id="gstatus" data-gid="${it.id}">${Object.entries(GSTATUS).map(([k, v]) => `<option value="${k}" ${k === it.status ? "selected" : ""}>${v[0]}</option>`).join("")}</select></div>
    <textarea id="gnote" class="dnote" placeholder="Add a note to the history (e.g. 'liked the colours, not the pose')"></textarea>
    <button class="btn small" data-gnote="${it.id}" style="margin-top:6px">Add note</button></div></div>`;
  document.body.appendChild(d);
}
document.addEventListener("click", async e => {
  const el = e.target.closest("[data-gfolder],[data-ginfo],[data-gzoom],[data-gclose],[data-gcopy],[data-gnote]");
  if (!el && e.target.id === "ginfo") { $("#ginfo").remove(); return; }
  if (!el) return;
  e.stopImmediatePropagation();
  const ds = el.dataset;
  if (ds.gfolder !== undefined) { S.gfolder = ds.gfolder; localSet("gfolder", S.gfolder); renderMain(); return; }
  if (ds.ginfo) return gInfo(ds.ginfo);
  if (ds.gclose !== undefined) { $("#ginfo")?.remove(); return; }
  if (ds.gzoom) {
    const it = S.board.gallery.items[ds.gzoom];
    const list = gItems().filter(x => x.folder === it.folder && (S.gall || x.status === "current" || x.id === it.id)).sort((a, b) => b.id - a.id);
    return openLightboxList(list.map(x => [x.file, `#${x.id} ${x.title}`, x.id]), Math.max(0, list.findIndex(x => x.id === it.id)), f => gUrl(list.find(x => x.file === f)));
  }
  if (ds.gcopy) { try { await navigator.clipboard.writeText(ds.gcopy); toast("Copied - paste it into the session's chat"); } catch { prompt("Copy this:", ds.gcopy); } return; }
  if (ds.gnote) {
    const t = $("#gnote").value.trim(); if (!t) return;
    try { await api("/api/gallery/note", { p: S.view, id: ds.gnote, text: t }); await loadBoard(); gInfo(ds.gnote); toast("Note added"); } catch (err) { toast(err.message, true); }
  }
}, true);
document.addEventListener("change", async e => {
  if (e.target.id === "gstatus") {
    try { await api("/api/gallery/set", { p: S.view, id: e.target.dataset.gid, status: e.target.value }); await loadBoard(true); gInfo(e.target.dataset.gid); toast("Saved"); } catch (err) { toast(err.message, true); }
  } else if (e.target.id === "gall") { S.gall = e.target.checked; renderMain(); }
  else if (e.target.id === "gfsel") { S.gfolder = e.target.value; localSet("gfolder", S.gfolder); renderMain(); }
});
document.addEventListener("input", e => {
  if (e.target.id !== "gq") return;
  S.gq = e.target.value.trim();
  clearTimeout(window._gq); window._gq = setTimeout(() => { renderMain(); const g = $("#gq"); g.focus(); g.setSelectionRange(g.value.length, g.value.length); }, 250);
});
document.addEventListener("keydown", e => { if (e.key === "Escape" && $("#ginfo") && !$("#lightbox")) $("#ginfo").remove(); });

/* ---------------------------------------------------------------- chat for "needs your input" cards */
const NEEDS_LANES = ["Todo: needs your input", "In progress: needs input"];
const CHAT_STATE = { preparing: ["preparing…", "#fff6b6"], running: ["Claude is writing…", "#fff6b6"], idle: ["your turn", "#ffbd83"],
  done: ["finished", "#adf0c7"], failed: ["failed", "#ffc6c6"] };
let CH = null;   // {p, id, data, timer}
function chatFor(key) { return (S.board?.chats || []).find(c => c.card === key && c.state !== "done"); }
function chatButton(r, k) {
  const key = rowKey(k, r), c = chatFor(key);
  if (!c && !NEEDS_LANES.includes(r.cells.Status)) return "";
  return `<button class="chatbtn ${c ? "on" : ""}" data-chatcard="${esc(r.id)}" title="${c ? "Continue the conversation" : "Talk this card through with Claude"}">💬 ${c ? (c.state === "idle" ? "Your turn" : CHAT_STATE[c.state]?.[0] || "Chat") : "Chat"}</button>`;
}
function mdLite(t) {
  const parts = String(t).split(/```(?:[\w-]*)\n?([\s\S]*?)```/g);
  return parts.map((x, i) => i % 2 ? `<pre>${esc(x)}</pre>` :
    esc(x).replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
      .replace(/^#{1,4} (.+)$/gm, "<b>$1</b>").replace(/\n/g, "<br>")).join("");
}
/* answer buttons: a ```choices {json}``` block at the end of Claude's message (see chats.py), or as a fallback a
   numbered list in the last message ("1. ...", "B) ...") with a "recommended"/"Empfehlung" hint */
const REC_RE = /(recommend|empfehl|empfohl|my pick|i would pick|i'd pick|ich würde|⭐)/i;
function parseChoices(text) {
  const t = String(text || "");
  const m = t.match(/```choices\s*([\s\S]*?)```/);
  if (m) {
    const rest = (t.slice(0, m.index) + t.slice(m.index + m[0].length)).trim();
    try {
      const j = JSON.parse(m[1]);
      const options = (j.options || []).map((o, i) => typeof o === "string" ? { id: String(i + 1), label: o } : { id: String(o.id ?? i + 1), label: String(o.label ?? o.text ?? "") }).filter(o => o.label);
      return { text: rest, choices: { question: j.question || "", options, recommended: j.recommended != null ? String(j.recommended) : "", why: j.why || "" } };
    } catch { return { text: t, choices: null }; }
  }
  const lines = t.split("\n"), options = [];
  let rec = "", recText = "";
  for (const ln of lines) {
    const o = ln.match(/^\s*(?:[-*]\s*)?(?:\*\*)?\(?(\d{1,2}|[A-H])[.):](?:\*\*)?\s+(.{3,})$/);
    if (o) {
      const label = o[2].replace(/\*\*/g, "").trim();
      options.push({ id: o[1], label });
      if (REC_RE.test(label)) rec = o[1];
    } else {
      const r = ln.match(/^\s*(?:\*\*)?(?:my )?(recommendation|empfehlung|i recommend|ich empfehle)[^:]*:(?:\*\*)?\s*(.+)$/i);
      if (r) recText = r[2].replace(/\*\*/g, "").trim();
    }
  }
  if (options.length < 2) return { text: t, choices: null };
  return { text: t, choices: { question: "", options, recommended: rec || recText, why: "", fallback: true } };
}
function choicesHtml(ch) {
  const rec = ch.recommended, recOpt = ch.options.find(o => o.id === rec);
  const recLabel = recOpt ? `${recOpt.id}. ${recOpt.label}` : rec;
  return `<div class="choices">${ch.question ? `<div class="cq">${esc(ch.question)}</div>` : ""}
    ${ch.options.map(o => `<button class="choice ${o.id === rec ? "rec" : ""}" data-choose="${esc(o.id + ". " + o.label)}"><b>${esc(o.id)}</b> ${esc(o.label)}${o.id === rec ? ' <span class="recbadge">⭐ recommended</span>' : ""}</button>`).join("")}
    ${rec ? `<button class="choice recbtn" data-choose="${esc("I'll go with your recommendation: " + recLabel)}">⭐ Claude's recommendation: <b>${esc(recLabel)}</b>${ch.why ? `<div class="why">${esc(ch.why)}</div>` : ""}</button>` : ""}
    <button class="choice own" data-choose="">✏ Answer myself…</button></div>`;
}
async function openChat(rowId) {
  try {
    const c = await api("/api/chat/start", { p: S.view, card: rowId });
    showChat(S.view, c.id, c);
  } catch (e) { toast(e.message, true); }
}
function showChat(p, id, data) {
  closeChat();
  CH = { p, id, data: null };
  const d = document.createElement("div"); d.id = "chatview";
  d.innerHTML = `<div class="chatpanel"><div class="chathead"><div class="ct"></div>
      <button class="btn small" data-chat="terminal" title="Continue this conversation in a terminal on the PC">⌨ Terminal on PC</button>
      <button class="btn small" data-chat="close">✕</button></div>
    <div class="chatmsgs"></div>
    <div class="chatin"><textarea id="chattext" rows="2" placeholder="Write to Claude…"></textarea>
      <button class="btn primary" data-chat="send">Send</button><button class="btn danger hidden" data-chat="stop">Stop</button></div></div>`;
  document.body.appendChild(d);
  drawChat(data);
  CH.timer = setInterval(refreshChat, 1200);
  setTimeout(() => $("#chattext")?.focus(), 50);
}
async function refreshChat() {
  if (!CH) return;
  try { drawChat(await api(`/api/chat?p=${encodeURIComponent(CH.p)}&id=${encodeURIComponent(CH.id)}`)); } catch { /* restarting */ }
}
function drawChat(c) {
  if (!CH || !c) return;
  const prev = CH.data; CH.data = c;
  const st = CHAT_STATE[c.state] || [c.state, "#e7e7e7"], busy = c.state === "running" || c.state === "preparing";
  $("#chatview .ct").innerHTML = `<b>${esc(c.card)}</b> ${esc(c.title.replace(/^T\d+[a-z]?\s*/, ""))}
    <div class="muted" style="font-size:12px">${esc(c.project || "")}${c.branch ? " · " + esc(c.branch) : ""} <span class="chip" style="background:${st[1]}">${busy ? '<span class="spin"></span> ' : ""}${st[0]}</span></div>`;
  $("#chatview [data-chat=send]").disabled = busy || c.state === "done";
  $("#chatview [data-chat=stop]").classList.toggle("hidden", !busy);
  $("#chatview [data-chat=terminal]").disabled = busy;
  $("#chattext").disabled = c.state === "done";
  $("#chattext").placeholder = c.state === "done" ? "This chat is finished." : busy ? "Claude is writing… you can type your next message" : "Write to Claude…";
  if (prev && prev.updated === c.updated && prev.messages.length === c.messages.length) return;
  const box = $("#chatview .chatmsgs"), atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  // consecutive tool steps collapse into one expandable line
  const groups = [];
  c.messages.forEach(m => { const g = groups[groups.length - 1]; if (m.role === "tool" && g?.tools) g.tools.push(m.text); else groups.push(m.role === "tool" ? { tools: [m.text] } : m); });
  let lastA = -1;
  groups.forEach((m, i) => { if (m.role === "assistant") lastA = i; else if (m.role === "user") lastA = -1; });
  box.innerHTML = groups.map((m, gi) => m.tools ? `<details class="cm tool"><summary>🔧 ${m.tools.length === 1 ? esc(m.tools[0].slice(0, 70)) : m.tools.length + " steps"}</summary>${m.tools.map(t => `<div>${esc(t)}</div>`).join("")}</details>`
    : m.role === "note" ? `<div class="cm note">${esc(m.text)}</div>`
    : (() => {
      const pc = m.role === "assistant" ? parseChoices(m.text) : { text: m.text, choices: null };
      const show = pc.choices && gi === lastA && c.state === "idle";
      return `<div class="cm ${m.role}"><div class="bubble">${mdLite(pc.text || (pc.choices ? pc.choices.question : ""))}</div><div class="at">${esc((m.at || "").slice(11, 16))}</div></div>`
        + (show ? choicesHtml(pc.choices) : "");
    })()).join("")
    + (busy ? `<div class="cm note"><span class="spin"></span> ${c.state === "preparing" ? "Preparing the workspace and reading the project (can take a minute)…" : "Claude is working…"}</div>` : "");
  if (atEnd || !prev) box.scrollTop = box.scrollHeight;
}
function closeChat() { if (CH) clearInterval(CH.timer); $("#chatview")?.remove(); CH = null; }
async function chatAction(what) {
  if (!CH) return;
  try {
    if (what === "close") { closeChat(); await loadBoard(true); return; }
    if (what.startsWith("choose:")) {
      const text = what.slice(7);
      if (!text) { const t = $("#chattext"); t.focus(); t.scrollIntoView({ block: "nearest" }); return; }
      drawChat(await api("/api/chat/send", { p: CH.p, id: CH.id, text })); return;
    }
    if (what === "send") {
      const t = $("#chattext"), text = t.value.trim(); if (!text) return;
      t.value = ""; drawChat(await api("/api/chat/send", { p: CH.p, id: CH.id, text }));
    } else if (what === "stop") { await api("/api/chat/stop", { p: CH.p, id: CH.id }); refreshChat(); }
    else if (what === "terminal") {
      if (!confirm("Open this conversation in a terminal window on the PC? (Close the terminal before writing here again.)")) return;
      await api("/api/chat/terminal", { p: CH.p, id: CH.id }); toast("Terminal opened on the PC");
    }
  } catch (e) { toast(e.message, true); }
}
document.addEventListener("keydown", e => {
  if (!CH) return;
  if (e.key === "Escape") { closeChat(); return; }
  if (e.target.id === "chattext" && e.key === "Enter" && !e.shiftKey && !matchMedia("(pointer: coarse)").matches) {
    e.preventDefault(); chatAction("send");
  }
}, true);
function chatsPanel() {
  const list = (S.board.chats || []).slice(0, 6);
  if (!list.length) return "";
  return `<div class="panel" style="margin-top:14px"><h2>Chats</h2><ul class="needs">${list.map(c => {
    const st = CHAT_STATE[c.state] || [c.state, "#e7e7e7"];
    return `<li><span class="linky" data-openchat="${esc(c.id)}">💬 ${esc(c.title || c.card)}</span> <span class="chip" style="background:${st[1]}">${st[0]}</span></li>`;
  }).join("")}</ul></div>`;
}

/* ---------------------------------------------------------------- start */
(async function start() {
  await Promise.all([loadProjects(), loadSessions()]);
  S.revs = await api("/api/revs");
  S.jobs = await api("/api/jobs");
  const [hv, ht] = decodeURIComponent(location.hash.slice(1)).split("/");
  if (hv) { S.view = hv; if (ht) S.tab = ht; }
  if (S.view !== "sessions" && !project()) S.view = "sessions";
  await loadBoard();
  render();
  setInterval(poll, 2500);
})();
