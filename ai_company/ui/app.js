/* AI Company OS - founder console (vanilla JS, no build step). */
const API = "";
const state = {
  view: "dashboard",
  agents: [],
  projects: [],
  dashboard: null,
  currentRoomProject: null,
  liveTimer: null,
  seenEvents: new Set(),
};

/* ------------------------------------------------------------------ helpers */
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const time = (ts) => new Date((ts || 0) * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast show" + (isError ? " error" : "");
  clearTimeout(el._t);
  el._t = setTimeout(() => (el.className = "toast"), 3800);
}

async function api(path, options = {}) {
  const res = await fetch(API + path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
  if (!res.ok) {
    toast((data && (data.detail || data.error)) || `Request failed (${res.status})`, true);
    throw new Error((data && data.detail) || res.statusText);
  }
  return data;
}

/* ---------------------------------------------------------------- navigation */
const VIEWS = {
  dashboard: ["Company Dashboard", "Founder view · everything the company is doing right now"],
  organization: ["Organization", "Founder → AI CEO → departments"],
  workspace: ["Workspace", "Live multi-agent rooms: direct exchanges, critique, votes"],
  agents: ["Agents", "Profiles, model, knowledge, memory, self-improvement"],
  projects: ["Projects", "Goals, teams, tasks, deliverables"],
  knowledge: ["Knowledge", "Per-agent knowledge bases with semantic search (RAG)"],
  decisions: ["Decisions", "Contested topics, stances and the CEO's resolution"],
  evolution: ["Evolution", "How each agent upgraded itself, version by version"],
  openagents: ["OpenAgents", "The collaboration runtime the company is built on"],
};

function setView(view) {
  state.view = view;
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  const [title, sub] = VIEWS[view];
  $("#view-title").textContent = title;
  $("#view-sub").textContent = sub;
  loadView(view);
}

function loadView(view) {
  switch (view) {
    case "dashboard": return loadDashboard();
    case "organization": return loadOrganization();
    case "workspace": return loadRooms();
    case "agents": return loadAgents();
    case "projects": return loadProjects();
    case "knowledge": return loadKnowledge();
    case "decisions": return loadDecisions();
    case "evolution": return loadEvolution();
    case "openagents": return loadOpenAgents();
  }
}

/* ----------------------------------------------------------------- dashboard */
async function loadDashboard() {
  const data = await api("/api/dashboard");
  state.dashboard = data;
  const c = data.counts;
  const kpis = [
    ["Active agents", c.active_agents, `${c.agents} total`],
    ["Running projects", c.running_projects, `${c.projects} projects`],
    ["Tasks in progress", c.tasks_in_progress, `${c.tasks} tasks`],
    ["Conflicting decisions", c.decisions_with_conflict, `${c.decisions} decisions`],
    ["Pending approvals", c.pending_approvals, "founder gate"],
    ["Agent evolutions", c.evolutions, "self-improvements"],
    ["Peer handoffs", c.handoffs, "agent → agent"],
    ["Deliverables", c.artifacts, "reviewed output"],
    ["Messages", c.messages, "collaboration log"],
    ["Tokens used", (data.usage.tokens_in + data.usage.tokens_out).toLocaleString(), `$${data.usage.cost_usd} cost`],
  ];
  $("#kpis").innerHTML = kpis.map(([k, v, s]) =>
    `<div class="kpi"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div><div class="s">${esc(s)}</div></div>`).join("");

  const feed = data.events || [];
  $("#feed-count").textContent = `${feed.length} events`;
  $("#live-feed").innerHTML = feed.map((e) => `
    <div class="feed-item">
      <div><div class="t">${time(e.created_at)}</div><div class="type">${esc(e.type)}</div></div>
      <div class="msg">${esc(e.message || "")}${e.agent_id ? ` <span class="pill">${esc(e.agent_id)}</span>` : ""}</div>
    </div>`).join("") || `<p class="muted">No activity yet. Create your first request.</p>`;

  $("#approvals-box").innerHTML = (data.approvals || []).map((a) => `
    <div class="list-item">
      <div class="title">${esc(a.action)} · ${esc(a.requested_by)}</div>
      <div class="meta">${esc(a.summary).slice(0, 220)}</div>
      <div class="row">
        <button class="btn small primary" onclick="decideApproval('${a.approval_id}', true)">Approve</button>
        <button class="btn small danger" onclick="decideApproval('${a.approval_id}', false)">Reject</button>
      </div>
    </div>`).join("") || `<p class="muted">Nothing waiting for you.</p>`;

  const conflicts = (data.decisions || []).filter((d) => d.conflict);
  $("#conflicts-box").innerHTML = conflicts.map((d) => `
    <div class="list-item">
      <div class="title">${esc(d.topic).slice(0, 120)}</div>
      <div class="meta">${Object.entries(d.stances || {}).map(([k, v]) => `${esc(k)}: ${esc(v.stance)}`).join(" · ")}</div>
    </div>`).join("") || `<p class="muted">No open conflicts.</p>`;

  const problems = [...(data.errors || []), ...((data.warnings || []).map((w) => ({
    type: "conflict", message: w.topic, agent_id: null,
  })))];
  $("#errors-box").innerHTML = problems.slice(0, 8).map((e) => `
    <div class="list-item">
      <div class="title">${esc(e.type)}${e.agent_id ? ` · ${esc(e.agent_id)}` : ""}</div>
      <div class="meta">${esc((e.message || "").slice(0, 160))}</div>
    </div>`).join("") || `<p class="muted">No errors. ${(data.warnings || []).length} decision conflicts are tracked separately.</p>`;

  $("#artifacts-box").innerHTML = (data.artifacts || []).map((a) => `
    <div class="list-item">
      <div class="title">${esc(a.title || a.key)} · v${a.version}</div>
      <div class="meta">${esc(a.author)} · ${(a.content || "").length} chars · ${time(a.updated_at || a.created_at)}</div>
    </div>`).join("") || `<p class="muted">No deliverables yet.</p>`;

  $("#projects-table").innerHTML = `
    <table><thead><tr><th>Project</th><th>Status</th><th>Team</th><th>Turns</th><th>Stop reason</th><th></th></tr></thead>
    <tbody>${(data.projects || []).map((p) => `
      <tr>
        <td><span class="link" onclick="openProject('${p.project_id}')">${esc(p.name)}</span></td>
        <td><span class="pill ${p.status === "completed" ? "ok" : p.status === "running" ? "" : "warn"}">${esc(p.status)}</span></td>
        <td>${(p.team || []).length} agents</td>
        <td>${(p.usage || {}).turns || 0}</td>
        <td class="muted">${esc(p.stop_reason || "—")}</td>
        <td><button class="btn small" onclick="openRoom('${p.project_id}')">Open room</button></td>
      </tr>`).join("")}</tbody></table>`;
  $("#org-count").textContent = `${c.agents} employees`;
}

async function decideApproval(id, approve) {
  await api(`/api/approvals/${id}/decision`, { method: "POST", body: JSON.stringify({ approve, note: "" }) });
  toast(approve ? "Approved" : "Rejected");
  loadDashboard();
}

/* -------------------------------------------------------------- organization */
async function loadOrganization() {
  const org = await api("/api/organization");
  const company = org.company || {};
  const founder = org.founder || {};
  let html = `
    <div class="card-head"><h2>${esc(company.name || "AI Company OS")}</h2></div>
    <div class="list-item" style="border-color:#3b4b70">
      <div class="title">${esc(founder.name || "Founder")} · ${esc(founder.role || "Founder")}</div>
      <div class="meta">${esc(founder.authority || "")}</div>
    </div>`;
  Object.entries(org.departments || {}).forEach(([dept, members]) => {
    html += `<div style="margin-top:16px"><h2>${esc(dept)}</h2>
      <div class="list" style="margin-top:8px">${members.map((m) => `
        <div class="list-item agent-card" onclick="showAgent('${m.agent_id}')">
          <div class="title">${esc(m.emoji)} ${esc(m.name)} <span class="muted">· ${esc(m.role)}</span></div>
          <div class="meta">reports to ${esc(m.reports_to || "—")} · ${esc(m.status)}</div>
        </div>`).join("")}</div></div>`;
  });
  $("#org-chart").innerHTML = html;
  $("#org-lines").innerHTML = Object.entries(org.reporting_lines || {}).map(([a, r]) =>
    `<div class="list-item"><span class="title">${esc(a)}</span> <span class="meta">→ ${esc(r || "founder")}</span></div>`).join("");
}

/* ----------------------------------------------------------------- workspace */
async function loadRooms() {
  const { projects } = await api("/api/projects");
  state.projects = projects;
  $("#room-list").innerHTML = projects.map((p) => `
    <div class="list-item agent-card ${state.currentRoomProject === p.project_id ? "active" : ""}"
         onclick="openRoom('${p.project_id}')">
      <div class="title">${esc(p.name)}</div>
      <div class="meta">${esc(p.status)} · ${(p.team || []).length} members · ${(p.usage || {}).turns || 0} turns</div>
    </div>`).join("") || `<p class="muted">No project rooms yet.</p>`;
  if (state.currentRoomProject) await openRoom(state.currentRoomProject, true);
}

async function openRoom(projectId, silent = false) {
  state.currentRoomProject = projectId;
  if (state.view !== "workspace") setView("workspace");
  const containers = $$("#room-list .list-item");
  containers.forEach((el) => el.classList.remove("active"));
  const project = state.projects.find((p) => p.project_id === projectId) || {};
  $("#room-title").textContent = project.name || "Project room";
  $("#room-meta").textContent = `${project.status || ""} · ${(project.team || []).length} members`;
  const { messages } = await api(`/api/projects/${projectId}/messages?limit=500`);
  const agents = Object.fromEntries((state.agents.length ? state.agents : (await api("/api/agents")).agents)
    .map((a) => [a.agent_id, a]));
  state.agents = Object.values(agents);
  const byId = Object.fromEntries(messages.map((m) => [m.message_id, m]));
  $("#room-messages").innerHTML = messages.map((m) => {
    const agent = agents[m.sender_id];
    const name = m.sender_kind === "human" ? "Founder" : (agent ? `${agent.emoji} ${agent.name}` : m.sender_id);
    const role = agent ? agent.role : m.sender_kind;
    const quoted = m.reply_to && byId[m.reply_to] ? `↳ replying to ${esc(byId[m.reply_to].sender_id)}: ${esc((byId[m.reply_to].text || "").slice(0, 90))}…` : "";
    return `<div class="msg ${m.sender_kind === "system" ? "system" : ""} ${m.sender_kind === "human" ? "human" : ""}">
      <div class="avatar">${m.sender_kind === "human" ? "🧑‍💼" : esc(agent ? agent.emoji : "🤖")}</div>
      <div>
        <div class="msg-head">
          <span class="msg-name">${esc(name)}</span>
          <span class="msg-role">${esc(role)}</span>
          <span class="intent ${esc(m.intent)}">${esc(m.intent)}</span>
          <span class="msg-role">${time(m.created_at)}</span>
        </div>
        ${quoted ? `<div class="reply-note">${quoted}</div>` : ""}
        <div class="msg-body">${esc(m.text)}</div>
      </div>
    </div>`;
  }).join("") || `<p class="muted">No messages yet.</p>`;
  const box = $("#room-messages");
  box.scrollTop = box.scrollHeight;
  if (!silent) toast("Room opened");
}

$("#composer")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#composer-input");
  const text = input.value.trim();
  if (!text || !state.currentRoomProject) return;
  input.value = "";
  // @mentions make the addressed specialists answer immediately (autonomous participation)
  const mentions = Array.from(text.matchAll(/@([a-z0-9_]+)/gi)).map((m) => m[1].toLowerCase());
  toast(mentions.length ? `${mentions.join(", ")} is answering…` : "The CEO is reading your message…");
  await api(`/api/projects/${state.currentRoomProject}/messages`,
    { method: "POST", body: JSON.stringify({ text, mentions }) });
  await openRoom(state.currentRoomProject, true);
});

/* -------------------------------------------------------------------- agents */
async function loadAgents() {
  const { agents } = await api("/api/agents?include_retired=true");
  state.agents = agents;
  $("#agent-grid").innerHTML = agents.map((a) => `
    <div class="card agent-card" onclick="showAgent('${a.agent_id}')">
      <div class="agent-top">
        <div class="agent-emoji">${esc(a.emoji)}</div>
        <div>
          <div class="agent-name">${esc(a.name)} ${a.is_ceo ? "👑" : ""}</div>
          <div class="agent-role">${esc(a.role)} · ${esc(a.department)}</div>
        </div>
      </div>
      <div class="muted">v${a.version} · score ${a.metrics.score || 0}/10 · ${a.metrics.turns} turns · ${a.learned_notes.length} lessons</div>
      <div class="bar"><div style="width:${Math.min(100, (a.metrics.score || 0) * 10)}%"></div></div>
      <div class="chips">${(a.capabilities || []).slice(0, 4).map((c) => `<span class="chip">${esc(c)}</span>`).join("")}</div>
      <div class="chips"><span class="chip">${esc(a.model.provider)}/${esc(a.model.model)}</span>
        <span class="chip">${(a.knowledge_scopes || []).join(", ")}</span>
        <span class="pill ${a.status === "active" ? "ok" : "warn"}">${esc(a.status)}</span></div>
    </div>`).join("");
}

async function showAgent(agentId) {
  setView("agents");
  const detail = await api(`/api/agents/${agentId}`);
  const a = detail.agent;
  const box = $("#agent-detail");
  box.style.display = "block";
  box.innerHTML = `
    <div class="card-head"><h2>${esc(a.emoji)} ${esc(a.name)} — ${esc(a.role)}</h2>
      <button class="btn small ghost" onclick="document.querySelector('#agent-detail').style.display='none'">Close</button></div>
    <div class="split">
      <div>
        <div class="list">
          <div class="list-item"><div class="title">Persona</div><div class="meta">${esc(a.persona)}</div></div>
          <div class="list-item"><div class="title">Mission</div><div class="meta">${esc(a.mission)}</div></div>
          <div class="list-item"><div class="title">Learned lessons (v${a.version})</div>
            <div class="meta">${(a.learned_notes || []).map(esc).join("<br>") || "none yet"}</div></div>
          <div class="list-item"><div class="title">Skills</div>
            <div class="meta">${(a.skills || []).map((s) => `${esc(s.name)} L${s.level}`).join(" · ")}</div></div>
          <div class="list-item"><div class="title">Intent mix</div>
            <div class="meta">${Object.entries(detail.intents || {}).map(([k, v]) => `${esc(k)}: ${v}`).join(" · ") || "no activity yet"}</div></div>
          <div class="list-item"><div class="title">Tools</div><div class="meta">${(a.tools || []).map(esc).join(", ")}</div></div>
          <div class="list-item"><div class="title">Knowledge scopes</div><div class="meta">${(a.knowledge_scopes || []).join(", ")}</div></div>
        </div>
        <div class="row">
          <button class="btn small" onclick="askAgent('${a.agent_id}')">Ask this agent</button>
          <button class="btn small ghost" onclick="toggleAgent('${a.agent_id}', '${a.status}')">
            ${a.status === "active" ? "Pause" : "Resume"}</button>
        </div>
      </div>
      <div>
        <h2>Evolution history</h2>
        <div class="list" style="margin-top:8px">${(detail.evolution || []).map((h) => `
          <div class="list-item">
            <div class="title">v${h.from_version} → v${h.to_version} · ${esc(h.reason)}</div>
            <div class="meta">${(h.lessons || []).map(esc).join("<br>") || "no new lessons"}</div>
            ${h.prompt_patch ? `<div class="meta">patch: ${esc(h.prompt_patch)}</div>` : ""}
          </div>`).join("") || `<p class="muted">No evolutions yet.</p>`}</div>
        <h2 style="margin-top:16px">Recent messages</h2>
        <div class="list" style="margin-top:8px">${(detail.recent_messages || []).slice(0, 6).map((m) => `
          <div class="list-item"><div class="meta">${time(m.created_at)} · ${esc(m.intent)}</div>
            <div>${esc((m.text || "").slice(0, 260))}</div></div>`).join("") || `<p class="muted">—</p>`}</div>
      </div>
    </div>`;
  box.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function toggleAgent(agentId, status) {
  const path = status === "active" ? "pause" : "resume";
  await api(`/api/agents/${agentId}/${path}`, { method: "POST" });
  toast(`Agent ${path}d`);
  loadAgents();
  showAgent(agentId);
}

async function askAgent(agentId) {
  const question = prompt(`Ask ${agentId} a question:`);
  if (!question) return;
  toast("Agent is thinking…");
  const project = state.currentRoomProject || (state.projects[0] && state.projects[0].project_id);
  if (project) {
    await api(`/api/projects/${project}/ask`, { method: "POST", body: JSON.stringify({ agent_id: agentId, question }) });
    await openRoom(project, true);
  } else {
    const res = await api("/api/consult", { method: "POST", body: JSON.stringify({ agent_id: agentId, question }) });
    toast((res.message.text || "").slice(0, 200));
  }
}

/* ------------------------------------------------------------------ projects */
async function loadProjects() {
  const { projects } = await api("/api/projects");
  state.projects = projects;
  $("#project-cards").innerHTML = projects.map((p) => `
    <div class="card">
      <div class="card-head"><h2>${esc(p.name)}</h2><span class="pill ${p.status === "completed" ? "ok" : "warn"}">${esc(p.status)}</span></div>
      <p class="muted">${esc(p.goal).slice(0, 180)}</p>
      <div class="chips">${(p.team || []).map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>
      <div class="muted" style="margin-top:10px">turns ${(p.usage || {}).turns || 0} · rounds ${(p.usage || {}).rounds || 0} ·
        tokens ${(p.usage || {}).tokens || 0} · ${esc(p.stop_reason || "")}</div>
      <div class="row">
        <button class="btn small" onclick="openRoom('${p.project_id}')">Room</button>
        <button class="btn small ghost" onclick="openProject('${p.project_id}')">Report</button>
        <button class="btn small ghost" onclick="cancelProject('${p.project_id}')">Cancel</button>
      </div>
    </div>`).join("") || `<p class="muted">No projects yet — use “New request”.</p>`;
}

async function cancelProject(id) {
  if (!confirm("Cancel this project?")) return;
  await api(`/api/projects/${id}/cancel`, { method: "POST" });
  toast("Project cancelled");
  loadProjects();
}

async function openProject(projectId) {
  const report = await api(`/api/projects/${projectId}/report`);
  const p = report.project;
  const box = $("#agent-detail");
  const container = $("#project-cards");
  container.insertAdjacentHTML("afterbegin", `
    <div class="card" style="grid-column:1/-1">
      <div class="card-head"><h2>${esc(p.name)} — report</h2>
        <button class="btn small ghost" onclick="loadProjects()">Close</button></div>
      <div class="split">
        <div>
          <h2>Founder summary</h2>
          <div class="msg-body">${esc(p.summary || "—")}</div>
          <h2 style="margin-top:16px">Decisions</h2>
          <div class="list">${(report.decisions || []).map((d) => `
            <div class="list-item"><div class="title">${esc(d.topic)}</div>
              <div class="meta">${esc(d.status)} ${d.conflict ? "· conflict" : ""}</div>
              <div class="meta">${Object.entries(d.stances || {}).map(([k, v]) => `${esc(k)}: <b>${esc(v.stance)}</b> — ${esc((v.rationale || "").slice(0, 110))}`).join("<br>")}</div>
              ${d.resolution ? `<div style="margin-top:6px">${esc(d.resolution.slice(0, 600))}</div>` : ""}
            </div>`).join("") || `<p class="muted">none</p>`}</div>
          <h2 style="margin-top:16px">Tasks</h2>
          <div class="list">${(report.tasks || []).map((t) => `
            <div class="list-item"><div class="title">${esc(t.title)} <span class="pill">${esc(t.status)}</span></div>
              <div class="meta">${esc(t.assignee)} · ${esc((t.description || "").slice(0, 140))}</div></div>`).join("")}</div>
        </div>
        <div>
          <h2>Deliverable</h2>
          <pre class="codebox">${esc(((report.artifacts || [])[0] || {}).content || "no artifact yet")}</pre>
          <h2 style="margin-top:14px">Usage</h2>
          <div class="muted">tokens in ${report.usage.tokens_in} · out ${report.usage.tokens_out} · $${report.usage.cost_usd}</div>
        </div>
      </div>
    </div>`);
  window.scrollTo({ top: 0, behavior: "smooth" });
}

/* ----------------------------------------------------------------- knowledge */
async function loadKnowledge() {
  const data = await api("/api/knowledge");
  $("#kb-stats").textContent = `${data.documents.length} docs · ${data.stats.chunks} chunks · ${data.stats.embedder}`;
  $("#kb-docs").innerHTML = data.documents.map((d) => `
    <div class="list-item">
      <div class="title">${esc(d.title)}</div>
      <div class="meta">${esc(d.scope)} · ${d.chunks} chunks · ${d.size} chars · ${esc(d.kind)}</div>
      <div class="meta">${esc(d.preview).slice(0, 160)}</div>
    </div>`).join("") || `<p class="muted">No knowledge yet. Upload a document or load the shipped seeds.</p>`;
}

$("#kb-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = new FormData(e.target);
  await api("/api/knowledge/text", {
    method: "POST",
    body: JSON.stringify({ title: form.get("title"), text: form.get("text"), scope: form.get("scope") }),
  });
  toast("Ingested");
  e.target.reset();
  loadKnowledge();
});

$("#kb-upload")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = new FormData(e.target);
  await fetch("/api/knowledge/upload", { method: "POST", body: form });
  toast("Uploaded");
  loadKnowledge();
});

$("#kb-seed")?.addEventListener("click", async () => {
  const res = await api("/api/knowledge/seed", { method: "POST" });
  toast(`Loaded ${res.ingested} seed documents`);
  loadKnowledge();
});

$("#kb-search-btn")?.addEventListener("click", async () => {
  const q = $("#kb-query").value.trim();
  if (!q) return;
  const res = await api(`/api/knowledge/search?q=${encodeURIComponent(q)}&top_k=6`);
  $("#kb-results").innerHTML = res.hits.map((h) => `
    <div class="list-item"><div class="title">${esc(h.title)} · ${h.score}</div>
      <div class="meta">${esc(h.snippet)}</div></div>`).join("") || `<p class="muted">No hits.</p>`;
});

/* ----------------------------------------------------------------- decisions */
async function loadDecisions() {
  const { decisions } = await api("/api/decisions");
  $("#decisions-box").innerHTML = decisions.map((d) => `
    <div class="card">
      <div class="card-head"><h2>${esc(d.topic)}</h2>
        <span class="pill ${d.status === "decided" ? "ok" : d.status === "awaiting_founder" ? "warn" : ""}">${esc(d.status)}</span></div>
      ${d.conflict ? `<span class="pill bad">conflict recorded</span>` : ""}
      <div class="list" style="margin-top:10px">${Object.entries(d.stances || {}).map(([agent, s]) => `
        <div class="list-item"><div class="title">${esc(agent)} — <b>${esc(s.stance)}</b></div>
          <div class="meta">${esc((s.rationale || "").slice(0, 320))}</div></div>`).join("")}</div>
      ${d.resolution ? `<div class="list-item" style="margin-top:10px;border-color:#3b4b70">
        <div class="title">CEO resolution</div><div class="meta">${esc(d.resolution).slice(0, 700)}</div></div>` : ""}
    </div>`).join("") || `<p class="muted">No decisions yet.</p>`;
}

/* ----------------------------------------------------------------- evolution */
async function loadEvolution() {
  const [agentsRes, records] = await Promise.all([api("/api/agents?include_retired=true"), api("/api/evolution")]);
  const agents = agentsRes;
  const byAgent = {};
  (records.records || []).forEach((r) => { (byAgent[r.agent_id] = byAgent[r.agent_id] || []).push(r); });
  $("#evolution-box").innerHTML = agents.agents.map((a) => {
    const history = byAgent[a.agent_id] || [];
    return `<div class="card">
      <div class="agent-top"><div class="agent-emoji">${esc(a.emoji)}</div>
        <div><div class="agent-name">${esc(a.name)}</div><div class="agent-role">v${a.version} · score ${a.metrics.score || 0}/10</div></div></div>
      <div class="chips">${(a.learned_notes || []).slice(-3).map((n) => `<span class="chip">${esc(n.slice(0, 70))}</span>`).join("") || `<span class="chip">no lessons yet</span>`}</div>
      <div class="list" style="margin-top:10px">${history.slice(0, 3).map((h) => `
        <div class="list-item"><div class="title">v${h.from_version} → v${h.to_version}</div>
          <div class="meta">${esc(h.reason)}</div>
          <div class="meta">${(h.lessons || []).map(esc).join("<br>")}</div></div>`).join("")}</div>
    </div>`;
  }).join("");
}

/* --------------------------------------------------------------- openagents */
async function loadOpenAgents() {
  const status = await api("/api/openagents/status");
  $("#oa-status").textContent = status.reachable ? "connected" : "offline";
  $("#oa-status").className = "pill " + (status.reachable ? "ok" : "warn");
  $("#oa-info").innerHTML = `
    <div class="list-item"><div class="title">Endpoint</div><div class="meta">${esc(status.base_url)}</div></div>
    <div class="list-item"><div class="title">Network</div><div class="meta">${esc(JSON.stringify(status.network || {}, null, 2)).slice(0, 400)}</div></div>
    ${status.error ? `<div class="list-item"><div class="title">Error</div><div class="meta">${esc(status.error)}</div></div>` : ""}`;
}

$("#oa-sync")?.addEventListener("click", async () => {
  const res = await api("/api/openagents/sync", { method: "POST" });
  toast(res.synced ? "Synced to OpenAgents" : `Not synced: ${res.reason || "see log"}`, !res.synced);
  loadOpenAgents();
});

$("#oa-bundle")?.addEventListener("click", async () => {
  const bundle = await api("/api/openagents/bundle");
  $("#oa-bundle-out").textContent = bundle.network_yaml + "\n\n" +
    Object.entries(bundle.agent_files).map(([n, c]) => `### ${n}\n${c}`).join("\n");
});

/* ------------------------------------------------------------------- events */
function connectStream() {
  const source = new EventSource("/api/stream");
  source.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data);
      if (!data.type) data.type = data.event_type;   // SDK naming compatibility
      if (!data.event_id && data.id) data.event_id = data.id;
      if (state.seenEvents.has(data.event_id)) return;
      state.seenEvents.add(data.event_id);
      $("#conn-status").textContent = "live";
      if (state.view === "dashboard") {
        const feed = $("#live-feed");
        feed.insertAdjacentHTML("afterbegin", `
          <div class="feed-item">
            <div><div class="t">${time(data.created_at)}</div><div class="type">${esc(data.type)}</div></div>
            <div class="msg">${esc(data.message || "")}</div>
          </div>`);
        if (feed.children.length > 60) feed.lastElementChild.remove();
        if (["agent.evolved", "project.finished", "project.failed"].includes(data.type)) {
          setTimeout(() => loadDashboard().catch(() => {}), 400);
        }
      }
      if (state.view === "workspace" && state.currentRoomProject && data.project_id === state.currentRoomProject &&
          ["agent.turn", "room.message", "quality.review", "agent.handoff"].includes(data.type)) {
        openRoom(state.currentRoomProject, true);
      }
      if (["project.finished", "project.staffed"].includes(data.type) && state.view === "dashboard") loadDashboard();
    } catch (e) { /* ignore malformed frames */ }
  };
  source.onerror = () => {
    $("#conn-status").textContent = "reconnecting…";
    source.close();
    setTimeout(connectStream, 3000);
  };
}

/* -------------------------------------------------------------------- setup */
$("#new-project-btn")?.addEventListener("click", async () => {
  const goal = prompt("What should the company do? (e.g. 'Design a new online business')");
  if (!goal) return;
  toast("CEO is assembling a team…");
  const res = await api("/api/projects", { method: "POST", body: JSON.stringify({ goal, run: true }) });
  toast(`Project created: ${res.project.name}`);
  setView("workspace");
  await loadRooms();
  openRoom(res.project.project_id, true);
});

$("#refresh-btn")?.addEventListener("click", () => { loadView(state.view); toast("Refreshed"); });
$$(".nav-item").forEach((btn) => btn.addEventListener("click", () => setView(btn.dataset.view)));

(async function init() {
  try {
    const cfg = await api("/api/config");
    $("#provider-badge").textContent = `${cfg.provider}/${cfg.model}`;
  } catch (e) { /* offline */ }
  await loadAgents();
  await loadDashboard();
  connectStream();
  setInterval(() => { if (state.view === "dashboard") loadDashboard(); }, 8000);
})();

/* ---------------------------------------------------------- studio embedding */
document.addEventListener("click", (event) => {
  const btn = event.target.closest("#oa-studio-load");
  if (!btn) return;
  const frame = $("#oa-studio-frame");
  const state = $("#oa-studio-state");
  const url = localStorage.getItem("oaStudioUrl") || "http://localhost:8050";
  frame.src = url;
  frame.style.display = "block";
  state.textContent = "embedded: " + url;
  state.className = "pill ok";
  frame.onerror = () => {
    state.textContent = "Studio unreachable - start it or open in a new tab";
    state.className = "pill warn";
  };
});
