/* Founder console. All visible counts and conversations come from the API. */
'use strict';
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => Array.from(root.querySelectorAll(s));
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number = n => new Intl.NumberFormat('fa-IR').format(Number(n || 0));
const clock = ts => ts ? new Date(ts * 1000).toLocaleTimeString('fa-IR', {hour:'2-digit', minute:'2-digit'}) : '';
const svg = name => `<svg aria-hidden="true"><use href="#i-${name}"></use></svg>`;
const avatar = (name, seed=name) => {
  const colors=[['#eeeaff','#6b5bd1'],['#e6f5ff','#4f91c4'],['#e8f8f2','#3aa47e'],['#fff0e5','#c98755'],['#fcecf1','#c16c84']];
  const hash=[...String(seed || '')].reduce((v,ch)=>v+ch.codePointAt(0),0), [bg,fg]=colors[hash%colors.length];
  const initial=([...String(name || '✦').trim()][0] || '✦').toUpperCase();
  return `<span class="avatar" style="background:${bg};color:${fg}">${esc(initial)}</span>`;
};
const state = {view:'dashboard', agents:[], projects:[], usage:{}, projectId:null, proposal:null, config:null,
               token:sessionStorage.getItem('company_session') || '', source:null, streamTimer:null, refreshTimer:null};
const views = {
  dashboard:'نمای کلی', company:'تعریف شرکت', workspace:'اتاق گفتگو', agents:'اعضای تیم', projects:'پروژه‌ها',
  knowledge:'پایگاه دانش', quality:'اهداف و ارزیابی', integrations:'اتصال اپلیکیشن‌ها', models:'مدل‌های هوش مصنوعی', openagents:'OpenAgents'
};
const statuses = {active:'فعال',paused:'متوقف',retired:'بازنشسته',draft:'پیش‌نویس',planning:'در حال برنامه‌ریزی',running:'در حال اجرا',review:'در حال بررسی',awaiting_approval:'منتظر تأیید',completed:'تکمیل‌شده',cancelled:'لغوشده',failed:'نیازمند بررسی',pending:'در انتظار',in_progress:'در حال انجام',waiting_for_review:'در انتظار بررسی',needs_revision:'نیازمند اصلاح',approved:'تأییدشده',approve:'تأیید',invalid_or_missing:'نامعتبر یا ثبت‌نشده',decided:'تصمیم‌گیری‌شده',request_changes:'نیازمند اصلاح'};
const statusLabel = s => statuses[s] || s || '—';
const statusClass = s => ['active','completed','approved','approve','decided'].includes(s) ? 'good' : ['failed','cancelled','retired','needs_revision','request_changes'].includes(s) ? 'bad' : 'warn';
const statusPill = s => `<span class="status-pill ${statusClass(s)}">${esc(statusLabel(s))}</span>`;
const costSummary = usage => `هزینهٔ تخمینی شناخته‌شده: $${Number(usage?.cost_usd || 0).toFixed(6)}${usage?.unknown_cost_calls ? `؛ هزینهٔ ${number(usage.unknown_cost_calls)} فراخوانی نامشخص است` : ''}${usage?.incomplete_calls ? `؛ اطلاعات مصرف ${number(usage.incomplete_calls)} فراخوانی ناقص یا نامشخص است` : ''}`;

function toast(message, error=false) {
  const el = $('#toast'); el.textContent = String(message); el.className = 'show' + (error ? ' error' : '');
  clearTimeout(el.timer); el.timer = setTimeout(() => el.className = '', 4300);
}
function errorMessage(data, fallback) {
  if (typeof data?.detail === 'string') return data.detail;
  if (Array.isArray(data?.detail)) return data.detail.map(x => x.msg).join('، ');
  return data?.error || fallback;
}
async function api(path, options={}) {
  const headers = new Headers(options.headers || {});
  if (state.token && !headers.has('X-Founder-Token')) headers.set('X-Founder-Token', state.token);
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type','application/json');
  const res = await fetch(path, {...options, headers});
  const text = await res.text(); let data;
  try { data = text ? JSON.parse(text) : {}; } catch { data = {raw:text}; }
  if (!res.ok) {
    const message = errorMessage(data, `خطای ${res.status}`);
    if (res.status === 403 && state.config?.requires_founder_token && !state.token) showLogin();
    throw new Error(message);
  }
  return data;
}
const json = value => JSON.stringify(value);
function handleError(err) { console.error(err); toast(err?.message || 'ارتباط با سرور برقرار نشد', true); }
function openDialog(title, body) {
  $('#dialog-content').innerHTML = `<div class="dialog-head"><h2>${esc(title)}</h2><button class="close-dialog" type="button" data-close-dialog aria-label="بستن">${svg('close')}</button></div><div class="dialog-body">${body}</div>`;
  const dialog = $('#dialog'); if (!dialog.open) dialog.showModal();
}
function closeDialog() { if ($('#dialog').open) $('#dialog').close(); }
function empty(icon, title, detail, action='', text='') {
  return `<div class="empty-state compact"><div class="empty-icon">${svg(icon)}</div><b>${esc(title)}</b><p>${esc(detail)}</p>${action ? `<button class="link-btn" data-action="${esc(action)}">${esc(text)} ←</button>` : ''}</div>`;
}
function updateModelBadge() {
  if (!state.config) return;
  const badge=$('#model-badge'); badge.classList.toggle('real', !state.config.simulated);
  $('#model-label').textContent=state.config.simulated ? 'مدل آزمایشی' : `مدل تنظیم‌شده · ${state.config.provider}`;
}
function modelNotice(simulated) {
  return simulated ? '<div class="info-banner warning">'+svg('alert')+'<span>حالت آزمایشی فعال است؛ خروجی‌ها شبیه‌سازی‌شده‌اند و تحلیل مدل واقعی نیستند. برای کار واقعی، ابتدا مدل را متصل و تست کنید.</span></div>' : '';
}

async function setView(view) {
  if (!views[view]) return;
  state.view = view; $('#sidebar').classList.remove('open');
  $$('.nav-item').forEach(x => x.classList.toggle('active', x.dataset.view === view));
  $$('.view').forEach(x => x.classList.toggle('active', x.id === 'view-' + view));
  $('#view-title').textContent = views[view]; $('#breadcrumb').textContent = views[view];
  try { await loadView(view); } catch (e) { handleError(e); }
}
async function loadView(view=state.view) {
  const loaders = {dashboard:loadDashboard, company:loadCompany, workspace:loadRooms, agents:loadAgents,
    projects:loadProjects, knowledge:loadKnowledge, quality:loadQuality, integrations:loadIntegrations,
    models:loadModels, openagents:loadOpenAgents};
  return loaders[view]?.();
}
async function loadAgentData() {
  const [a,u] = await Promise.all([api('/api/agents?include_retired=true'), api('/api/usage/agents')]);
  state.agents = a.agents || []; state.usage = u.agents || {}; return state.agents;
}

/* Dashboard */
const eventTitles = {'project.created':'درخواست جدید ثبت شد','project.started':'پروژه آغاز شد','project.plan':'برنامه مدیرعامل آماده شد',
 'project.staffed':'تیم پروژه انتخاب شد','agent.turn':'یکی از اعضا در گفتگو مشارکت کرد','agent.handoff':'درخواست بین اعضای تیم',
 'room.message':'پیام جدید در اتاق','room.created':'اتاق گفتگو ساخته شد','collaboration.round':'دور جدید گفتگو',
 'collaboration.critique':'بررسی و نقد همکار','quality.review':'بررسی کیفیت خروجی','artifact.updated':'خروجی پروژه به‌روز شد',
 'decision.resolved':'یک تصمیم جمع‌بندی شد','project.finished':'کار پروژه به پایان رسید','project.failed':'پروژه نیاز به بررسی دارد',
 'agent.evolved':'عضوی از تیم به‌روزرسانی شد','knowledge.ingested':'سند جدید به دانش اضافه شد','company.configured':'شرکت تنظیم شد'};
async function loadDashboard() {
  const data = await api('/api/dashboard'); const c = data.counts || {}; state.usage = data.agent_usage || {}; state.projects = data.projects || [];
  const metrics = [
    ['users','lilac','ایجنت‌های فعال',number(c.active_agents),`${number(c.agents)} عضو در تیم`],
    ['folder','blue','پروژه‌های در حال اجرا',number(c.running_projects),`${number(c.projects)} پروژه در مجموع`],
    ['chat','mint','پیام‌های تیم',number(c.messages),'در اتاق‌های گفتگو'],
    ['bolt','peach','توکن مصرف‌شده',number((data.usage?.tokens_in || 0)+(data.usage?.tokens_out || 0)),'برآورد یا گزارش ارائه‌دهنده']
  ];
  $('#metrics').innerHTML = metrics.map(([icon,color,label,value,foot]) => `<div class="metric"><div class="metric-top"><span class="metric-icon ${color}">${svg(icon)}</span><span class="metric-chip">شرکت شما</span></div><h3>${esc(label)}</h3><div class="metric-value">${value}</div><div class="metric-foot">${esc(foot)}</div></div>`).join('');
  const events = data.events || []; $('#events-count').textContent = `${number(events.length)} رویداد`;
  $('#activity-feed').innerHTML = events.slice(0,6).map(e => `<div class="activity-item"><div class="activity-icon">${svg(e.type?.includes('project')?'folder':e.type?.includes('quality')?'target':'spark')}</div><div class="activity-text"><b>${esc(eventTitles[e.type] || e.type || 'رویداد')}</b><small>${esc((e.message || '').slice(0,180))}</small></div><span class="activity-time">${clock(e.created_at)}</span></div>`).join('') || empty('spark','هنوز فعالیتی ثبت نشده','با تعریف شرکت یا ثبت یک درخواست، فعالیت تیم از اینجا دیده می‌شود.','company','شروع کنید');
  const agents = (data.agents || []).filter(a => a.status !== 'retired');
  $('#team-overview').innerHTML = agents.slice(0,6).map(a => `<div class="team-member">${avatar(a.name,a.agent_id)}<div class="member-meta"><b>${esc(a.name)}</b><small>${esc(a.role)}</small></div><label class="switch" title="${a.status === 'active' ? 'متوقف کردن' : 'فعال کردن'}"><input type="checkbox" data-toggle-agent="${esc(a.agent_id)}" ${a.status === 'active' ? 'checked' : ''} aria-label="تغییر وضعیت ${esc(a.name)}"><span></span></label></div>`).join('') || empty('users','عضوی یافت نشد','اعضای شرکت را از بخش تیم اضافه کنید.');
  $('#recent-projects').innerHTML = state.projects.length ? `<div class="table-wrap"><table><thead><tr><th>پروژه</th><th>وضعیت</th><th>اعضا</th><th>نوبت‌ها</th><th></th></tr></thead><tbody>${state.projects.slice(0,5).map(p=>`<tr><td><span class="table-title">${esc(p.name || p.goal.slice(0,40))}</span><span class="table-sub">${esc(p.goal.slice(0,75))}</span></td><td>${statusPill(p.status)}</td><td>${number((p.team || []).length)} عضو</td><td>${number(p.usage?.turns)}</td><td><button class="link-btn" data-room="${esc(p.project_id)}">اتاق گفتگو ←</button></td></tr>`).join('')}</tbody></table></div>` : empty('folder','پروژه‌ای وجود ندارد','درخواست خود را ثبت کنید تا مدیرعامل برنامه‌ریزی را آغاز کند.','new-project','ثبت درخواست');
}
async function changeAgentStatus(id, on) {
  await api(`/api/agents/${encodeURIComponent(id)}/${on?'resume':'pause'}`, {method:'POST'});
  toast(on ? 'عضو تیم فعال شد' : 'عضو تیم متوقف شد؛ نوبت در حال اجرا ممکن است به پایان برسد.');
  await loadView();
}

/* Company proposal */
async function loadCompany() {
  const org = await api('/api/company');
  if (!$('#company-description').value && org.company?.mission && org.company.name !== 'AI Company OS') $('#company-description').value = org.company.mission;
  if (state.proposal) renderProposal();
}
$('#company-form').addEventListener('submit', async e => {
  e.preventDefault(); const button = $('#propose-btn'); button.disabled = true; button.textContent = 'مدیرعامل در حال تحلیل است...';
  try { const result = await api('/api/company/propose',{method:'POST',body:json({description:$('#company-description').value.trim()})}); state.proposal = result; renderProposal(); $('#proposal-result').scrollIntoView({behavior:'smooth'}); }
  catch(err){ handleError(err); } finally { button.disabled=false; button.innerHTML=svg('spark')+' تحلیل و پیشنهاد نقش‌ها'; }
});
function renderProposal() {
  const {proposal:p, simulated, provider, model} = state.proposal;
  $('#proposal-result').innerHTML = `<div class="panel proposal-panel"><div class="panel-heading"><div><h3>پیشنهاد مدیرعامل</h3><p>${esc(provider)} / ${esc(model)} · نقش‌ها را پیش از ساخت بررسی و انتخاب کنید</p></div><span class="number-badge">۰۲</span></div>${modelNotice(simulated)}<p class="hint" style="margin:12px 0">${esc(p.analysis || '')}</p><form id="apply-proposal" class="form-stack"><div class="form-row"><label>نام شرکت<input name="name" required value="${esc(p.name)}"></label><label>ماموریت شرکت<input name="mission" required value="${esc(p.mission)}"></label></div><label>نقش‌های پیشنهادی برای ساخت</label><div class="proposal-grid">${p.roles.map((r,i)=>`<label class="proposal-role"><input type="checkbox" data-proposal-role="${i}" checked><span><b>${esc(r.role || r.name)}</b><p>${esc(r.department || 'عمومی')} · ${esc(r.mission || '')}</p></span></label>`).join('')}</div><div><b>ترتیب پیشنهادی کار</b><div class="tags">${(p.workflow || []).map((v,i)=>`<span class="tag">${number(i+1)}. ${esc(typeof v === 'string' ? v : v.title || v.description || JSON.stringify(v))}</span>`).join('')}</div></div><div><b>اهداف پیشنهادی</b><div class="tags">${(p.goals || []).map(g=>`<span class="tag">${esc(typeof g === 'string' ? g : g.name || JSON.stringify(g))}</span>`).join('')}</div></div><div class="button-row"><button class="primary-btn" type="submit">تأیید و ساخت نقش‌های انتخابی</button><button class="secondary-btn" type="button" data-action="new-project">ثبت درخواست جداگانه</button></div><p class="hint">ساخت نقش فقط با تأیید شما انجام می‌شود. بعداً می‌توانید جزئیات هر نقش را ویرایش کنید.</p></form></div>`;
  $('#apply-proposal').addEventListener('submit', async e => {
    e.preventDefault(); const form=e.currentTarget, selected=$$('[data-proposal-role]:checked',form).map(x=>p.roles[Number(x.dataset.proposalRole)]);
    const submit=$('button[type=submit]',form); submit.disabled=true;
    try { const result=await api('/api/company/apply-proposal',{method:'POST',body:json({name:form.elements.namedItem('name').value,mission:form.elements.namedItem('mission').value,roles:selected})});
      state.proposal=null; $('#proposal-result').innerHTML=''; toast(`${number(result.agents.length)} نقش ساخته شد`); await loadAgentData();
      showProjectDialog({goal:$('#company-description').value, team:result.agents.map(a=>a.agent_id), goals:(p.goals||[]).map(g=>typeof g==='string'?g:g.name).filter(Boolean)});
    } catch(err){handleError(err);} finally {submit.disabled=false;}
  });
}

/* Projects and workspace */
function showProjectDialog(initial={}) {
  const candidates=state.agents.filter(a=>a.status==='active'&&!a.is_ceo);
  openDialog('درخواست جدید برای شرکت', `<form id="project-form" class="dialog-form"><label>نام پروژه (اختیاری)<input name="name" placeholder="مثلاً طراحی محصول جدید"></label><label>هدف و شرح درخواست<textarea name="goal" rows="5" required minlength="3" placeholder="از تیم چه نتیجه‌ای می‌خواهید؟">${esc(initial.goal||'')}</textarea></label><label>معیارهای موفقیت (هر خط یک معیار)<textarea name="goals" rows="3" placeholder="مثلاً هر ادعا منبع داشته باشد">${esc((initial.goals||[]).join('\n'))}</textarea></label><label>اعضای مدنظر (اختیاری)</label><div class="check-grid">${candidates.map(a=>`<label><input type="checkbox" name="team" value="${esc(a.agent_id)}" ${(initial.team||[]).includes(a.agent_id)?'checked':''}>${esc(a.name)} · ${esc(a.role)}</label>`).join('')}</div><p class="hint">اگر عضوی انتخاب نکنید مدیرعامل تیم را پیشنهاد می‌دهد. نقش‌های کنترل کیفیت و مالی فعال نیز به تیم اضافه می‌شوند.</p>${state.config?.openagents?.workspace_agents_enabled?'<label>محیط اجرا<select name="execution_mode"><option value="local">موتور محلی شرکت</option><option value="workspace_agents_preview">عامل‌های Workspace رسمی · آزمایشی</option></select></label><p class="hint">حالت آزمایشی از رشته و پیام‌های واقعی Workspace استفاده می‌کند؛ این حالت هنوز آزمون پذیرش کامل را تضمین نمی‌کند.</p>':''}${state.config?.simulated ? modelNotice(true):''}<div class="button-row"><button class="primary-btn" type="submit">شروع جلسه و پروژه</button><button class="secondary-btn" type="button" data-close-dialog>انصراف</button></div></form>`);
  $('#project-form').addEventListener('submit', async e => {
    e.preventDefault(); const f=e.currentTarget, btn=$('button[type=submit]',f); btn.disabled=true;
    try {const payload={name:f.elements.namedItem('name').value.trim()||null,goal:f.elements.namedItem('goal').value.trim(),goals:f.elements.namedItem('goals').value.split('\n').map(x=>x.trim()).filter(Boolean),team:$$('input[name=team]:checked',f).map(x=>x.value),execution_mode:f.elements.namedItem('execution_mode')?.value||'local',run:true};
      const result=await api('/api/projects',{method:'POST',body:json(payload)}); closeDialog(); state.projectId=result.project.project_id; toast('درخواست ثبت شد؛ مدیرعامل در حال برنامه‌ریزی است.'); await setView('workspace');
    } catch(err){handleError(err);} finally {btn.disabled=false;}
  });
}
async function loadProjects(){const data=await api('/api/projects');state.projects=data.projects||[];renderProjects();}
function renderProjects(){
  $('#project-grid').innerHTML=state.projects.map(p=>`<div class="project-card"><div class="panel-heading"><div><h3>${esc(p.name||p.goal.slice(0,45))}</h3><p>${esc(p.project_id)}</p></div>${statusPill(p.status)}</div><p class="project-goal">${esc(p.goal.slice(0,230))}</p><div class="project-meta"><span>${number((p.team||[]).length)} عضو</span><span>${number(p.usage?.turns)} نوبت</span><span>${number(p.usage?.tokens)} توکن</span></div><div class="button-row"><button class="secondary-btn" data-room="${esc(p.project_id)}">اتاق گفتگو</button><button class="link-btn" data-report="${esc(p.project_id)}">مشاهده گزارش ←</button>${['running','planning'].includes(p.status)?`<button class="link-btn" data-cancel="${esc(p.project_id)}">توقف</button>`:''}</div></div>`).join('')||empty('folder','هنوز پروژه‌ای ندارید','درخواست جدیدی برای مدیرعامل ثبت کنید.','new-project','درخواست جدید');
}
async function loadRooms(){
  const [p]=await Promise.all([api('/api/projects'),state.agents.length?Promise.resolve():loadAgentData()]); state.projects=p.projects||[];
  if (!state.projectId && state.projects.length) state.projectId=state.projects[0].project_id;
  $('#room-list').innerHTML=state.projects.map(project=>`<button class="room-button ${state.projectId===project.project_id?'selected':''}" data-room="${esc(project.project_id)}"><b>${esc(project.name||project.goal.slice(0,35))}</b><small>${esc(statusLabel(project.status))} · ${number((project.team||[]).length)} عضو</small></button>`).join('')||empty('chat','اتاقی وجود ندارد','ابتدا درخواست جدید بسازید.','new-project','شروع');
  if(state.projectId) await renderRoom(state.projectId);
}
async function openRoom(id){state.projectId=id;if(state.view!=='workspace') await setView('workspace');else await loadRooms();}
async function renderRoom(id){
  const project=state.projects.find(p=>p.project_id===id) || (await api(`/api/projects/${encodeURIComponent(id)}`)).project;
  const {messages}=await api(`/api/projects/${encodeURIComponent(id)}/messages?limit=1000`); if(state.projectId!==id)return;
  $('#room-title').textContent=project.name||project.goal.slice(0,45); $('#room-meta').textContent=`${statusLabel(project.status)} · ${number((project.team||[]).length)} عضو · گفتگوهای پروژه`;
  $('#room-report').hidden=false; $('#composer-input').disabled=false; $('#composer button').disabled=false;
  const byAgent=Object.fromEntries(state.agents.map(a=>[a.agent_id,a]));const byMessage=Object.fromEntries(messages.map(m=>[m.message_id,m]));
  const box=$('#room-messages'); const nearBottom=box.scrollHeight-box.scrollTop-box.clientHeight<140;
  box.innerHTML=messages.map(m=>{const a=byAgent[m.sender_id], name=m.sender_kind==='human'?'شما':m.sender_kind==='external'?m.sender_id:a?.name||m.sender_id, role=m.sender_kind==='external'?'پیام بیرونی Workspace':a?.role||(m.sender_kind==='system'?'سیستم':'');
    const parent=m.reply_to && byMessage[m.reply_to];const cites=m.metadata?.citations||[], apps=m.metadata?.app_sources||[];
    return `<div class="message ${esc(m.sender_kind)}">${avatar(name,m.sender_id)}<div class="message-content"><div class="message-head"><b>${esc(name)}</b><span>${esc(role)}</span><span> · ${clock(m.created_at)}</span><span class="tag">${esc(m.intent)}</span>${m.metadata?.provider==='mock'?'<span class="status-pill warn">آزمایشی</span>':''}</div>${parent?`<div class="message-reply">در پاسخ به ${esc(byAgent[parent.sender_id]?.name||parent.sender_id)}: ${esc((parent.text||'').slice(0,90))}</div>`:''}<div class="message-body" dir="auto">${esc(m.text)}</div>${cites.length||apps.length?`<div class="message-meta">${cites.length?`📎 ${number(cites.length)} منبع دانش`:''} ${apps.length?` · ${number(apps.filter(x=>x.ok).length)} منبع متصل`:''}</div>`:''}</div></div>`;
  }).join('') || empty('clock','در انتظار آغاز جلسه','مدیرعامل در حال آماده‌سازی اتاق و برنامه است.');
  if(nearBottom || messages.length<3) box.scrollTop=box.scrollHeight;
}
$('#composer').addEventListener('submit', async e=>{e.preventDefault();const input=$('#composer-input'),text=input.value.trim();if(!text||!state.projectId)return;
  const id=state.projectId;input.value='';const mentions=[...text.matchAll(/@([a-z0-9_]+)/gi)].map(x=>x[1].toLowerCase());
  try{await api(`/api/projects/${encodeURIComponent(id)}/messages`,{method:'POST',body:json({text,mentions})});await renderRoom(id);}catch(err){input.value=text;handleError(err);}
});
async function showReport(id){
  const report=await api(`/api/projects/${encodeURIComponent(id)}/report`),p=report.project;
  const evals=report.evaluations||[];
  openDialog(`گزارش پروژه · ${p.name||p.goal.slice(0,30)}`,`<div class="report-block"><h3>وضعیت پروژه ${statusPill(p.status)}</h3><p class="hint">${esc(p.stop_reason||'در حال اجرا')} · ${number(report.usage?.tokens_in+report.usage?.tokens_out)} توکن<br>${esc(costSummary(report.usage))}</p></div><div class="report-block"><h3>برنامه و وظایف</h3>${(report.tasks||[]).map(t=>`<div class="report-line"><b>${esc(t.title)}</b> · ${esc(t.assignee)} <span style="float:left">${statusPill(t.status)}</span></div>`).join('')||'<p class="hint">هنوز وظیفه‌ای ثبت نشده است.</p>'}</div><div class="report-block"><h3>معیارهای موفقیت و ارزیابی</h3>${evals.map(renderEvaluation).join('')||'<p class="hint">هنوز ارزیابی ثبت نشده است.</p>'}</div><div class="report-block"><h3>خروجی اصلی</h3><div class="report-text" dir="auto">${esc((report.artifacts||[])[0]?.content||'هنوز خروجی ثبت نشده است.')}</div></div><div class="report-block"><h3>جمع‌بندی مدیرعامل</h3><div class="report-text" dir="auto">${esc(p.summary||'هنوز جمع‌بندی ثبت نشده است.')}</div></div>`);
}

/* Agent management */
async function loadAgents(){await loadAgentData();renderAgents();}
function renderAgents(){const q=$('#agent-search').value.trim().toLowerCase(), agents=state.agents.filter(a=>[a.name,a.role,a.agent_id,a.department].join(' ').toLowerCase().includes(q));
  $('#agent-count').textContent=`${number(agents.length)} عضو`;
  $('#agent-grid').innerHTML=agents.map(a=>{const usage=state.usage[a.agent_id]||{};const tokens=(usage.tokens_in||0)+(usage.tokens_out||0);
    return `<div class="agent-card"><div class="agent-card-head">${avatar(a.name,a.agent_id)}<div class="member-meta"><b>${esc(a.name)} ${a.is_ceo?'✦':''}</b><small>${esc(a.role)}</small></div><label class="switch" title="روشن یا خاموش"><input type="checkbox" data-toggle-agent="${esc(a.agent_id)}" ${a.status==='active'?'checked':''} aria-label="تغییر وضعیت ${esc(a.name)}"><span></span></label></div><p class="agent-description" dir="auto">${esc(a.mission||'')}</p><div class="agent-stats"><div><small>مدل</small><b dir="auto">${esc(a.model.provider==='inherit'?'مدل مشترک':a.model.model)}</b></div><div><small>توکن مصرفی</small><b>${number(tokens)}</b></div></div><div class="creativity"><div class="creativity-label"><span>میزان خلاقیت</span><b id="creativity-${esc(a.agent_id)}">${number(Math.round(a.creativity*100))}٪</b></div><input type="range" min="0" max="100" step="5" value="${Math.round(a.creativity*100)}" data-creativity="${esc(a.agent_id)}" aria-label="خلاقیت ${esc(a.name)}"></div><div class="agent-card-foot">${statusPill(a.status)}<button class="link-btn" data-agent="${esc(a.agent_id)}">تنظیمات عضو ←</button></div></div>`;
  }).join('')||empty('users','عضوی پیدا نشد','نام یا نقش دیگری جست‌وجو کنید.');
}
$('#agent-search').addEventListener('input',renderAgents);
function showCreateAgent(){openDialog('افزودن عضو به شرکت',`<form id="create-agent-form" class="dialog-form"><div class="form-row"><label>نام<input name="name" required placeholder="نام ایجنت"></label><label>نقش<input name="role" required placeholder="مثلاً مدیر فروش"></label></div><div class="form-row"><label>بخش<input name="department" value="General"></label><label>شناسه لاتین (اختیاری)<input name="agent_id" dir="ltr" placeholder="sales_lead"></label></div><label>ماموریت<textarea name="mission" rows="3" placeholder="این نقش مسئول چه چیزی است؟"></textarea></label><label>دستورالعمل تخصصی<textarea name="instruction" rows="3" placeholder="انتظارات و شیوه کار"></textarea></label><div class="button-row"><button class="primary-btn" type="submit">ساخت عضو</button><button class="secondary-btn" type="button" data-close-dialog>انصراف</button></div></form>`);
  $('#create-agent-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f);b.disabled=true;try{const body=Object.fromEntries(new FormData(f)); if(!body.agent_id)delete body.agent_id;if(!body.instruction)delete body.instruction;await api('/api/agents',{method:'POST',body:json(body)});closeDialog();toast('عضو جدید به تیم اضافه شد');await loadAgents();}catch(err){handleError(err);}finally{b.disabled=false;}});
}
async function showAgent(id){
  const {agent:a,usage,evolution}=await api(`/api/agents/${encodeURIComponent(id)}`);const total=(usage.tokens_in||0)+(usage.tokens_out||0);
  const options=[['inherit','مدل مشترک'],['mock','آزمایشی / Mock'],['ollama','Ollama محلی'],['openai-compatible','سازگار با OpenAI'],['openai','OpenAI'],['anthropic','Anthropic']];
  if(!options.some(x=>x[0]===a.model.provider))options.push([a.model.provider,a.model.provider]);
  openDialog(`تنظیمات ${a.name}`,`<form id="agent-form" class="dialog-form"><div class="form-row"><label>نام<input name="name" required value="${esc(a.name)}"></label><label>نقش<input name="role" required value="${esc(a.role)}"></label></div><label>بخش<input name="department" value="${esc(a.department)}"></label><label>ماموریت<textarea name="mission" rows="3">${esc(a.mission)}</textarea></label><label>دستورالعمل<textarea name="instruction" rows="4">${esc(a.instruction)}</textarea></label><label>حوزه‌های دانش، با کاما جدا کنید<input name="scopes" value="${esc((a.knowledge_scopes||[]).join(', '))}" dir="ltr"></label><label>اهداف اختصاصی (هر خط: هدف | وزن | حداقل امتیاز از ۱۰)<textarea name="goals" rows="3">${esc((a.goals||[]).map(g=>`${g.name || g.metric || ''} | ${g.weight || 1} | ${g.threshold ?? 7}`).join('\n'))}</textarea></label><div class="dialog-section"><h3>مدل و خلاقیت اختصاصی</h3><div class="form-row"><label>ارائه‌دهنده<select name="provider">${options.map(([v,l])=>`<option value="${esc(v)}" ${a.model.provider===v?'selected':''}>${esc(l)}</option>`).join('')}</select></label><label>نام مدل<input name="model" dir="ltr" value="${esc(a.model.model==='inherit'?'':a.model.model)}" placeholder="inherit"></label></div><div class="form-row"><label>آدرس پایه<input name="base_url" dir="ltr" value="${esc(a.model.base_url||'')}" placeholder="آدرس سرور"></label><label>خلاقیت (۰ تا ۱۰۰)<input name="creativity" type="number" min="0" max="100" value="${Math.round(a.creativity*100)}"></label></div><div class="form-row"><label>Temperature اختصاصی (۰ تا ۲)<input name="temperature" type="number" min="0" max="2" step="0.01" value="${esc(a.model.temperature ?? '')}" placeholder="بر اساس خلاقیت"></label><label>حداکثر توکن پاسخ<input name="max_tokens" type="number" min="1" max="131072" step="1" value="${esc(a.model.max_tokens ?? '')}" placeholder="تنظیم مشترک"></label></div><p class="hint">در صورت خالی‌بودن Temperature، از تنظیم مشترک یا میزان خلاقیت استفاده می‌شود. تغییر لغزندهٔ خلاقیت، Temperature اختصاصی را پاک می‌کند.</p><label>کلید مستقل API (اختیاری)<input name="api_key" type="password" autocomplete="new-password" placeholder="برای حفظ کلید فعلی خالی بگذارید"></label><label class="inline-check"><input name="clear_api_key" type="checkbox"> حذف کلید مستقل؛ استفاده از کلید مشترک فقط برای همان مقصد</label><p class="hint">اگر ارائه‌دهنده یا آدرس را تغییر دهید، کلید ذخیره‌شده را برای مقصد جدید دوباره وارد کنید.</p><p class="hint">توکن مصرفی این عضو: ${number(total)} · ${number(usage.calls)} فراخوانی · ${esc(costSummary(usage))} · نسخه ${number(a.version)} · ${number((evolution||[]).length)} تغییر ثبت‌شده</p><p class="hint">ذخیره کلید نیازمند فعال بودن ورود مدیر است. ابزارهای دلخواه تنها در صورت داشتن اتصال یا پیاده‌سازی واقعی قابل استفاده‌اند.</p></div><div class="button-row"><button class="primary-btn" type="submit">ذخیره تغییرات</button><button class="secondary-btn" type="button" data-test-agent="${esc(id)}">تست مدل ذخیره‌شده</button></div><div id="agent-test-result"></div></form>`);
  $('#agent-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f);b.disabled=true;
    try{const goals=f.elements.namedItem('goals').value.split('\n').map(x=>x.trim()).filter(Boolean).map(line=>{const [name,weight,threshold]=line.split('|').map(x=>x.trim());return {name,weight:weight?Number(weight):1,threshold:threshold?Number(threshold):7};});
      await api(`/api/agents/${encodeURIComponent(id)}`,{method:'PATCH',body:json({name:f.elements.namedItem('name').value,role:f.elements.namedItem('role').value,department:f.elements.namedItem('department').value,mission:f.elements.namedItem('mission').value,instruction:f.elements.namedItem('instruction').value,knowledge_scopes:f.elements.namedItem('scopes').value.split(',').map(x=>x.trim()).filter(Boolean)})});
      const temperature=f.elements.namedItem('temperature').value, maxTokens=f.elements.namedItem('max_tokens').value;
      const cfg={provider:f.elements.namedItem('provider').value,model:f.elements.namedItem('model').value.trim()||'inherit',base_url:f.elements.namedItem('base_url').value.trim()||null,creativity:Number(f.elements.namedItem('creativity').value)/100,temperature:temperature===''?null:Number(temperature),max_tokens:maxTokens===''?null:Number(maxTokens),goals};
      if(f.elements.namedItem('api_key').value)cfg.api_key=f.elements.namedItem('api_key').value;if(f.elements.namedItem('clear_api_key').checked)cfg.clear_api_key=true;
      await api(`/api/agents/${encodeURIComponent(id)}/settings`,{method:'PATCH',body:json(cfg)}); closeDialog();toast('تنظیمات عضو ذخیره شد');await loadAgents();
    }catch(err){handleError(err);}finally{b.disabled=false;}
  });
}

/* Knowledge */
async function loadKnowledge(){
  const [data]=await Promise.all([api('/api/knowledge'),state.agents.length?Promise.resolve():loadAgentData()]);
  const sel=$('#knowledge-scope'), current=sel.value;sel.innerHTML='<option value="shared">مشترک برای همه اعضا</option>'+state.agents.filter(a=>a.status!=='retired').map(a=>`<option value="agent:${esc(a.agent_id)}">خصوصی · ${esc(a.name)} (${esc(a.role)})</option>`).join('');if([...sel.options].some(o=>o.value===current))sel.value=current;
  $('#knowledge-stats').textContent=`${number(data.stats.documents)} سند · ${number(data.stats.chunks)} بخش · ${data.stats.embedder}`;
  $('#knowledge-docs').innerHTML=(data.documents||[]).slice(0,200).map(d=>`<div class="document-row"><b>${esc(d.title)}</b><p>${esc(d.scope)} · ${number(d.chunks)} بخش · ${number(d.size)} نویسه</p><p dir="auto">${esc((d.preview||'').slice(0,160))}</p></div>`).join('')||empty('book','هنوز سندی وجود ندارد','فایل یا متن به دانش شرکت اضافه کنید.');
  if(data.documents.length>200)$('#knowledge-docs').insertAdjacentHTML('beforeend',`<p class="hint">${number(data.documents.length)} سند ذخیره شده؛ ۲۰۰ مورد اول نمایش داده می‌شود. از جست‌وجو برای همه اسناد استفاده کنید.</p>`);
}
$('#knowledge-upload').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,files=[...f.elements.namedItem('files').files],scope=$('#knowledge-scope').value,btn=$('button[type=submit]',f);if(!files.length)return;btn.disabled=true;let done=0,failed=0;
  try{for(const file of files){const form=new FormData();form.append('file',file);form.append('scope',scope);try{await api('/api/knowledge/upload',{method:'POST',body:form});done++;}catch(err){failed++;console.error(err);}$('#upload-progress').textContent=`${number(done+failed)} از ${number(files.length)} پردازش شد · ${number(failed)} خطا`;}
    toast(`${number(done)} سند ذخیره شد${failed?`؛ ${number(failed)} خطا`:''}`,!!failed);f.elements.namedItem('files').value='';await loadKnowledge();}catch(err){handleError(err);}finally{btn.disabled=false;}
});
$('#knowledge-text').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget;try{await api('/api/knowledge/text',{method:'POST',body:json({title:f.elements.namedItem('title').value,text:f.elements.namedItem('text').value,scope:$('#knowledge-scope').value})});f.reset();toast('سند ذخیره شد');await loadKnowledge();}catch(err){handleError(err);}});
$('#knowledge-search-form').addEventListener('submit',async e=>{e.preventDefault();const q=$('#knowledge-query').value.trim();if(!q)return;try{const data=await api(`/api/knowledge/search?q=${encodeURIComponent(q)}&top_k=8`);$('#knowledge-results').innerHTML='<p class="hint" style="margin:8px 0">نتایج جست‌وجو</p>'+((data.hits||[]).map(h=>`<div class="document-row"><b>${esc(h.title)} · ${esc(h.scope)}</b><p dir="auto">${esc(h.snippet)}</p></div>`).join('')||'<p class="hint">نتیجه‌ای یافت نشد.</p>');}catch(err){handleError(err);}});

/* Quality, apps, models */
function renderEvaluation(e){
  const reasons=Array.isArray(e.gate_reasons)?e.gate_reasons:[];
  return `<div class="stack-item"><div class="row-between"><b>${esc(e.agent_id)} · ${e.overall===null?'ارزیابی ناقص':number(e.overall)+' از ۱۰'}</b>${statusPill(e.verdict)}</div><p>${e.simulated?'ارزیابی آزمایشی (نه بررسی واقعی) · ':''}${esc(e.reviewer)} · ${clock(e.created_at)}</p>${e.model_verdict?`<p>نظر مدل QA: ${statusPill(e.model_verdict)} · نتیجهٔ کنترل سیستم در بالا نمایش داده شده است.</p>`:''}${reasons.length?`<p>دلایل کنترل سیستم (نه بازبینی مستقل):</p><ul dir="auto">${reasons.map(r=>`<li>${esc(r)}</li>`).join('')}</ul>`:''}${(e.scores||[]).map(s=>`<div class="criterion"><span class="score">${s.score===null?'بدون امتیاز':number(s.score)+' / ۱۰'}</span><b>${esc(s.name)}</b><span>وزن ${number(s.weight)} · حداقل ${number(s.threshold)} · ${esc(s.evidence||'شواهد ثبت نشده')}</span></div>`).join('')}<p dir="auto">${esc(e.feedback||'')}</p></div>`;
}
async function loadQuality(){const [ev,ap,de]=await Promise.all([api('/api/evaluations'),api('/api/approvals?status=pending'),api('/api/decisions')]);
  $('#evaluation-list').innerHTML=(ev.evaluations||[]).map(renderEvaluation).join('')||empty('target','هنوز ارزیابی‌ای ثبت نشده','پس از تولید خروجی، کنترل کیفیت آن را نسبت به معیارها بررسی می‌کند.');
  $('#approval-list').innerHTML=(ap.approvals||[]).map(a=>`<div class="stack-item"><b>${esc(a.action)} · ${esc(a.requested_by)}</b><p>${esc(a.summary)}</p><div class="button-row"><button class="secondary-btn" data-approval="${esc(a.approval_id)}" data-approve="true">تأیید</button><button class="secondary-btn danger-btn" data-approval="${esc(a.approval_id)}" data-approve="false">رد</button></div></div>`).join('')||empty('check','درخواستی منتظر شما نیست','تأییدهای لازم اینجا نمایش داده می‌شوند.');
  $('#decision-list').innerHTML=(de.decisions||[]).slice(0,20).map(d=>`<div class="stack-item"><div class="row-between"><b>${esc(d.topic)}</b>${statusPill(d.status)}</div><p>${d.conflict?'اختلاف نظر ثبت شده · ':''}${esc((d.resolution||'').slice(0,250))}</p></div>`).join('')||empty('target','تصمیمی ثبت نشده','تصمیم‌های پروژه اینجا دیده می‌شوند.');
}
async function loadIntegrations(){const [res]=await Promise.all([api('/api/integrations'),state.agents.length?Promise.resolve():loadAgentData()]);
  $('#integration-agents').innerHTML=state.agents.filter(a=>a.status!=='retired').map(a=>`<label><input type="checkbox" name="allowed_agents" value="${esc(a.agent_id)}">${esc(a.name)} · ${esc(a.role)}</label>`).join('');
  $('#integration-list').innerHTML=(res.integrations||[]).map(a=>`<div class="stack-item"><div class="row-between"><b>${esc(a.name)}</b>${statusPill(a.enabled?'active':'paused')}</div><p dir="ltr">${esc(a.url)}</p><p>${esc(a.description)} · ${number((a.allowed_agents||[]).length)} عضو مجاز ${a.has_key?'· دارای کلید':''}</p><div class="button-row"><button class="secondary-btn" data-test-app="${esc(a.app_id)}">تست اتصال</button><button class="secondary-btn danger-btn" data-delete-app="${esc(a.app_id)}">حذف</button></div><div id="app-result-${esc(a.app_id)}"></div></div>`).join('')||empty('link','اتصالی وجود ندارد','یک منبع قابل خواندن اضافه و اعضای مجاز را مشخص کنید.');
}
$('#integration-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f);b.disabled=true;try{const body={name:f.elements.namedItem('name').value,url:f.elements.namedItem('url').value,description:f.elements.namedItem('description').value,allowed_agents:$$('input[name=allowed_agents]:checked',f).map(x=>x.value)};if(f.elements.namedItem('api_key').value)body.api_key=f.elements.namedItem('api_key').value;await api('/api/integrations',{method:'POST',body:json(body)});f.reset();toast('اتصال اضافه شد');await loadIntegrations();}catch(err){handleError(err);}finally{b.disabled=false;}});
// Do not let an in-flight reload overwrite edits or apply an older response
// after a newer one. The form remains unavailable through the save/reload cycle.
let modelLoadVersion=0, modelLoading=false, modelSaving=false;
function updateModelFormBusy(){const f=$('#model-form'),busy=modelLoading||modelSaving;
  f.setAttribute('aria-busy',String(busy)); $$('input,select,button',f).forEach(el=>el.disabled=busy);
}
async function loadModels(){const version=++modelLoadVersion, f=$('#model-form');modelLoading=true;updateModelFormBusy();
  try{const data=await api('/api/model/shared');if(version!==modelLoadVersion)return;const cfg=data.effective;
    if(![...f.elements.namedItem('provider').options].some(o=>o.value===cfg.provider))f.elements.namedItem('provider').add(new Option(cfg.provider,cfg.provider));f.elements.namedItem('provider').value=cfg.provider;f.elements.namedItem('model').value=cfg.model;f.elements.namedItem('base_url').value=cfg.base_url||'';f.elements.namedItem('temperature').value=data.configured.temperature??'';f.elements.namedItem('max_tokens').value=data.configured.max_tokens??'';f.elements.namedItem('api_key').value='';f.elements.namedItem('clear_api_key').checked=false;
    $('#model-warning').innerHTML=modelNotice(data.simulated)+(!data.authentication_enabled?`<div class="info-banner warning">${svg('alert')}<span>ورود مدیر فعال نیست؛ برای امنیت، ذخیره کلید API غیرفعال است. در راه‌اندازی شخصی COMPANY_REQUIRE_FOUNDER_TOKEN را فعال کنید.</span></div>`:'');
    $('#model-test-result').innerHTML=`<p class="hint">${data.has_shared_key?'کلید مشترک تنظیم شده است.':'کلید مشترکی ذخیره نشده است.'}</p>`;
  }catch(err){if(version===modelLoadVersion)throw err;}
  finally{if(version===modelLoadVersion){modelLoading=false;updateModelFormBusy();}}
}
$('#model-provider').addEventListener('change',e=>{const f=$('#model-form');if(e.target.value==='ollama'){f.elements.namedItem('base_url').value='http://127.0.0.1:11434/v1';if(!f.elements.namedItem('model').value||f.elements.namedItem('model').value==='company-mock-1')f.elements.namedItem('model').value='llama3.1:8b';}else if(e.target.value==='mock'){f.elements.namedItem('model').value='company-mock-1';f.elements.namedItem('base_url').value='';}});
$('#model-form').addEventListener('submit',async e=>{e.preventDefault();if(modelLoading||modelSaving)return;const f=e.currentTarget;modelSaving=true;updateModelFormBusy();try{const temperature=f.elements.namedItem('temperature').value,maxTokens=f.elements.namedItem('max_tokens').value;const body={provider:f.elements.namedItem('provider').value,model:f.elements.namedItem('model').value,base_url:f.elements.namedItem('base_url').value||null,temperature:temperature===''?null:Number(temperature),max_tokens:maxTokens===''?null:Number(maxTokens),clear_api_key:f.elements.namedItem('clear_api_key').checked};if(f.elements.namedItem('api_key').value)body.api_key=f.elements.namedItem('api_key').value;await api('/api/model/shared',{method:'PUT',body:json(body)});f.elements.namedItem('api_key').value='';state.config=await api('/api/config');updateModelBadge();toast('مدل مشترک ذخیره شد');await loadModels();}catch(err){handleError(err);}finally{modelSaving=false;updateModelFormBusy();}});
async function testModel(agentId=null,target='#model-test-result'){const el=$(target);if(el)el.innerHTML='<p class="hint">در حال بررسی اتصال...</p>';try{const data=await api('/api/model/test',{method:'POST',body:json({agent_id:agentId})});if(el)el.innerHTML=`<div class="info-banner ${data.ok?'':'warning'}">${svg(data.ok?'check':'alert')}<span>${data.ok?(data.simulated?'موتور آزمایشی پاسخ داد؛ این مدل واقعی نیست.':'اتصال مدل موفق بود.'):'اتصال ناموفق: '+esc(data.error)} ${data.ok?`<br><span dir="auto">${esc(data.response)}</span>`:''}</span></div>`;}catch(err){if(el)el.textContent=err.message;handleError(err);}}
$('#test-model').addEventListener('click',()=>testModel());
async function loadOpenAgents(){const [status,ws]=await Promise.all([api('/api/openagents/status'),api('/api/openagents/workspace/status')]);$('#oa-status').textContent=status.reachable?'شبکه در دسترس است':'در دسترس نیست';$('#oa-status').className='status-pill '+(status.reachable?'good':'warn');$('#oa-info').innerHTML=`<div class="stack-item"><b>آدرس سمت سرور</b><p dir="ltr">${esc(status.base_url)}</p>${status.error?`<p dir="ltr">${esc(status.error)}</p>`:''}${status.reachable?`<p>${number(status.network?.agent_count||0)} ایجنت به شبکه OpenAgents متصل است. اعضای تعریف‌شده در شرکت لزوماً فرآیندهای متصل به شبکه نیستند.</p>`:''}</div>`;$('#ws-status').textContent=!ws.enabled?'غیرفعال':ws.reachable?'در دسترس':'اتصال ناموفق';$('#ws-status').className='status-pill '+(ws.reachable?'good':'warn');$('#ws-info').innerHTML=`<div class="stack-item"><p>${ws.enabled&&ws.configured?'همگام‌سازی دوره‌ای پروژه‌ها تنظیم شده است.':'برای اتصال، تنظیمات Workspace را در سرور فعال کنید.'}</p>${ws.error?`<p dir="ltr">${esc(ws.error)}</p>`:''}${ws.mirror?.last_error?`<p dir="ltr">${esc(ws.mirror.last_error)}</p>`:''}${ws.mirror?.last_result?`<p>آخرین رشته: <span dir="ltr">${esc(ws.mirror.last_result.channel)}</span></p>`:''}<p>${ws.autonomous_workspace_agents?'عامل‌های Workspace در حالت آزمایشی آماده‌اند.':'اجرای عامل‌های Workspace غیرفعال یا تنظیم‌نشده است.'} ${number((ws.running_agent_projects||[]).length)} پروژهٔ در حال اجرا</p>${ws.agents_enabled&&ws.agents_error?`<p dir="ltr">${esc(ws.agents_error)}</p>`:''}</div>`;}
$('#ws-sync').addEventListener('click',async()=>{if(!state.projectId){toast('ابتدا یک پروژه را در اتاق گفتگو انتخاب کنید.',true);return;}try{const r=await api(`/api/projects/${encodeURIComponent(state.projectId)}/workspace/sync`,{method:'POST'});toast(`رونوشت: ${number(r.exported)} پیام و ${number(r.files)} فایل ارسال شد.`);await loadOpenAgents();}catch(err){handleError(err);}});
$('#oa-sync').addEventListener('click',async()=>{try{const r=await api('/api/openagents/sync',{method:'POST'});toast(r.synced?'همگام‌سازی انجام شد':`همگام نشد: ${r.reason||'شبکه را بررسی کنید'}`,!r.synced);await loadOpenAgents();}catch(err){handleError(err);}});
$('#oa-bundle').addEventListener('click',async()=>{try{const b=await api('/api/openagents/bundle');const out=$('#oa-output');out.hidden=false;out.textContent=b.network_yaml+'\n\n'+Object.entries(b.agent_files||{}).map(([n,c])=>`### ${n}\n${c}`).join('\n');}catch(err){handleError(err);}});

/* Delegation, live stream and authentication */
document.addEventListener('input',e=>{const range=e.target.closest('[data-creativity]');if(range){const label=document.getElementById('creativity-'+range.dataset.creativity);if(label)label.textContent=number(range.value)+'٪';}});
document.addEventListener('change',async e=>{const toggle=e.target.closest('[data-toggle-agent]');if(toggle){const on=toggle.checked;toggle.disabled=true;try{await changeAgentStatus(toggle.dataset.toggleAgent,on);}catch(err){toggle.checked=!on;handleError(err);}finally{toggle.disabled=false;}return;}
  const range=e.target.closest('[data-creativity]');if(range){try{await api(`/api/agents/${encodeURIComponent(range.dataset.creativity)}/settings`,{method:'PATCH',body:json({creativity:Number(range.value)/100})});toast('میزان خلاقیت ذخیره شد');}catch(err){handleError(err);await loadAgents();}}
});
document.addEventListener('click',async e=>{const nav=e.target.closest('[data-view]');if(nav){await setView(nav.dataset.view);return;}if(e.target.closest('[data-close-dialog]')){closeDialog();return;}
  const action=e.target.closest('[data-action]')?.dataset.action;if(action){if(action==='new-project'){if(!state.agents.length)await loadAgentData();showProjectDialog();}else await setView(action);return;}
  const room=e.target.closest('[data-room]')?.dataset.room;if(room){await openRoom(room);return;}
  const report=e.target.closest('[data-report]')?.dataset.report;if(report){try{await showReport(report);}catch(err){handleError(err);}return;}
  const agent=e.target.closest('[data-agent]')?.dataset.agent;if(agent){try{await showAgent(agent);}catch(err){handleError(err);}return;}
  const testAgent=e.target.closest('[data-test-agent]')?.dataset.testAgent;if(testAgent){await testModel(testAgent,'#agent-test-result');return;}
  const cancel=e.target.closest('[data-cancel]')?.dataset.cancel;if(cancel&&confirm('این پروژه متوقف شود؟')){try{await api(`/api/projects/${encodeURIComponent(cancel)}/cancel`,{method:'POST'});toast('پروژه متوقف شد');await loadProjects();}catch(err){handleError(err);}return;}
  const approval=e.target.closest('[data-approval]');if(approval){try{await api(`/api/approvals/${encodeURIComponent(approval.dataset.approval)}/decision`,{method:'POST',body:json({approve:approval.dataset.approve==='true'})});toast('تصمیم شما ثبت شد');await loadQuality();}catch(err){handleError(err);}return;}
  const testApp=e.target.closest('[data-test-app]')?.dataset.testApp;if(testApp){const el=document.getElementById('app-result-'+testApp);el.textContent='در حال بررسی...';try{const r=await api(`/api/integrations/${encodeURIComponent(testApp)}/test`,{method:'POST'});el.innerHTML=`<p class="hint" dir="auto">${r.ok?'اتصال موفق: '+esc(r.text.slice(0,300)):'اتصال ناموفق: '+esc(r.error)}</p>`;}catch(err){handleError(err);}return;}
  const deleteApp=e.target.closest('[data-delete-app]')?.dataset.deleteApp;if(deleteApp&&confirm('این اتصال حذف شود؟')){try{await api(`/api/integrations/${encodeURIComponent(deleteApp)}`,{method:'DELETE'});toast('اتصال حذف شد');await loadIntegrations();}catch(err){handleError(err);}}
});
$('#new-project-btn').addEventListener('click',async()=>{try{if(!state.agents.length)await loadAgentData();showProjectDialog();}catch(err){handleError(err);}});
$('#create-agent-btn').addEventListener('click',showCreateAgent);
$('#room-report').addEventListener('click',()=>state.projectId&&showReport(state.projectId).catch(handleError));
$('#refresh-btn').addEventListener('click',()=>loadView().then(()=>toast('اطلاعات تازه شد')).catch(handleError));
$('#mobile-menu').addEventListener('click',()=>$('#sidebar').classList.toggle('open'));
$('#login-btn').addEventListener('click',showLogin);
function showLogin(){openDialog('ورود مدیر شرکت',`<form id="login-form" class="dialog-form"><p class="hint">توکن مدیر را که هنگام راه‌اندازی برنامه تنظیم کرده‌اید وارد کنید. آن را در گفتگو ارسال نکنید.</p><label>توکن مدیر<input name="token" type="password" autocomplete="current-password" required></label><button class="primary-btn" type="submit">ورود</button></form>`);
  $('#login-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget;try{const result=await api('/api/auth/session',{method:'POST',headers:{'X-Founder-Token':f.elements.namedItem('token').value},body:json({hours:12})});state.token=result.token;sessionStorage.setItem('company_session',result.token);f.elements.namedItem('token').value='';closeDialog();toast('ورود انجام شد');await loadAgentData();await loadView();connectStream();}catch(err){handleError(err);}});
}
function onEvent(e){if(!e.type)return;clearTimeout(state.refreshTimer);state.refreshTimer=setTimeout(()=>{if(state.view==='dashboard')loadDashboard().catch(()=>{});else if(state.view==='workspace'&&state.projectId&&e.project_id===state.projectId)loadRooms().catch(()=>{});},500);}
async function connectStream(){
  if(state.source)state.source.abort();const controller=new AbortController();state.source=controller;
  try{const headers={};if(state.token)headers['X-Founder-Token']=state.token;const response=await fetch('/api/stream',{headers,signal:controller.signal});if(!response.ok)throw new Error('stream');
    $('#connection-label').textContent='اتصال زنده';$('#connection-dot').classList.remove('offline');const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='';
    while(true){const {done,value}=await reader.read();if(done)break;buffer+=decoder.decode(value,{stream:true});let index;while((index=buffer.indexOf('\n\n'))>=0){const frame=buffer.slice(0,index);buffer=buffer.slice(index+2);const line=frame.split('\n').find(l=>l.startsWith('data:'));if(line){try{onEvent(JSON.parse(line.slice(5).trim()));}catch{}}}}
  }catch(err){if(err.name==='AbortError')return;$('#connection-label').textContent='اتصال مجدد...';$('#connection-dot').classList.add('offline');}
  if(state.source===controller)state.streamTimer=setTimeout(connectStream,3500);
}
(async function init(){
  $('#today').textContent=new Date().toLocaleDateString('fa-IR',{weekday:'long',day:'numeric',month:'long'});
  try{state.config=await api('/api/config');updateModelBadge();if(state.config.requires_founder_token&&!state.token){showLogin();return;}await loadAgentData();await loadDashboard();connectStream();}
  catch(err){handleError(err);if(state.config?.requires_founder_token)showLogin();}
})();
