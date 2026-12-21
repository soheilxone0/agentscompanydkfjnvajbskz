/* Founder console. All visible counts and conversations come from the API. */
'use strict';
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => Array.from(root.querySelectorAll(s));
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeHttpsUrl = value => {
  try { const url = new URL(String(value ?? '')); return url.protocol === 'https:' ? url.href : ''; }
  catch { return ''; }
};
const citationHtml = citation => {
  const url = safeHttpsUrl(citation?.url);
  return `<p class="hint" dir="auto">${esc(citation?.title)}${citation?.page?` · صفحه ${number(citation.page)}`:''} · ${esc(citation?.chunk_id)}${url?`<br><a href="${esc(url)}" target="_blank" rel="noopener noreferrer" dir="ltr">${esc(url)} ↗</a>`:''}</p>`;
};
// Technical identifiers stay intact in the API; only system-generated status
// text uses the product's own terminology in the founder-facing console.
const platformText = value => String(value ?? '').replace(/openagents/gi, 'شبکهٔ همکاری');
const number = n => new Intl.NumberFormat('fa-IR').format(Number(n || 0));
const clock = ts => ts ? new Date(ts * 1000).toLocaleTimeString('fa-IR', {hour:'2-digit', minute:'2-digit'}) : '';
const svg = name => `<svg aria-hidden="true"><use href="#i-${name}"></use></svg>`;
const avatar = (name, seed=name) => {
  const colors=[['#eeeaff','#6b5bd1'],['#e6f5ff','#4f91c4'],['#e8f8f2','#3aa47e'],['#fff0e5','#c98755'],['#fcecf1','#c16c84']];
  const hash=[...String(seed || '')].reduce((v,ch)=>v+ch.codePointAt(0),0), [bg,fg]=colors[hash%colors.length];
  const initial=([...String(name || '✦').trim()][0] || '✦').toUpperCase();
  return `<span class="avatar" style="background:${bg};color:${fg}">${esc(initial)}</span>`;
};
const state = {view:'dashboard', agents:[], projects:[], usage:{}, projectId:null, roomId:null, rooms:[], proposal:null, config:null,
               providers:[], nativeApps:[], nativeEnabled:false, nativeJobs:[], installer:null,
               token:sessionStorage.getItem('company_session') || '', source:null, streamTimer:null, refreshTimer:null, activityTimer:null, activityVersion:0, activityLive:false, activityTarget:'', activityProjectId:null};
let resourceTimer=null, resourceHydrated=false, resourceSaving=false, resourceLoadVersion=0, resourceStatus=null;
let roomLoadVersion=0, projectsLoadVersion=0;
const views = {
  dashboard:'نمای کلی', company:'تعریف شرکت', workspace:'اتاق گفتگو', agents:'اعضای تیم', projects:'پروژه‌ها',
  knowledge:'پایگاه دانش', media:'استودیوی رسانه', memory:'نقشهٔ حافظهٔ مشترک', quality:'اهداف و ارزیابی', integrations:'برنامه‌ها و ابزارها', models:'مدل‌های هوش مصنوعی', usage:'مصرف و هزینه‌ها', network:'زیرساخت همکاری'
};
const statuses = {active:'فعال',paused:'متوقف',retired:'بازنشسته',draft:'پیش‌نویس',planning:'در حال برنامه‌ریزی',running:'در حال اجرا',review:'در حال بررسی',awaiting_approval:'منتظر تأیید',completed:'تکمیل‌شده',cancelled:'لغوشده',failed:'نیازمند بررسی',pending:'در انتظار',in_progress:'در حال انجام',waiting_for_review:'در انتظار بررسی',needs_revision:'نیازمند اصلاح',approved:'تأییدشده',approve:'تأیید',invalid_or_missing:'نامعتبر یا ثبت‌نشده',decided:'تصمیم‌گیری‌شده',request_changes:'نیازمند اصلاح',prepared:'آمادهٔ تأیید',interrupted:'ناتمام (توقف سرور)',cancelled:'لغوشده'};
const statusLabel = s => statuses[s] || s || '—';
const statusClass = s => ['active','completed','approved','approve','decided'].includes(s) ? 'good' : ['failed','cancelled','retired','needs_revision','request_changes','interrupted'].includes(s) ? 'bad' : 'warn';
const statusPill = s => `<span class="status-pill ${statusClass(s)}">${esc(statusLabel(s))}</span>`;
const canCancelProject = p => !!p && ['draft','planning','running','paused','review','awaiting_approval'].includes(p.status);
const projectPauseButton = p => p?.status==='paused'
  ? `<button type="button" class="secondary-btn" data-project-resume="${esc(p.project_id)}">ادامهٔ پروژه</button>`
  : ['planning','running'].includes(p?.status)
    ? `<button type="button" class="secondary-btn" data-project-pause="${esc(p.project_id)}">توقف موقت</button>` : '';
const cancelProjectButton = p => canCancelProject(p) ? `<button type="button" class="cancel-project-btn" data-cancel="${esc(p.project_id)}">لغو پروژه</button>` : '';
const projectControlButtons = p => `${projectPauseButton(p)}${cancelProjectButton(p)}`;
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
    const error = new Error(message);
    error.status = res.status;
    error.code = typeof data?.code === 'string' ? data.code : '';
    error.phase = typeof data?.phase === 'string' ? data.phase : '';
    error.upstreamStatus = Number.isInteger(data?.upstream_status) ? data.upstream_status : null;
    error.diagnostics = data?.diagnostics && typeof data.diagnostics === 'object' ? data.diagnostics : null;
    throw error;
  }
  return data;
}
const json = value => JSON.stringify(value);
function handleError(err) { console.error(err); toast(err?.message || 'ارتباط با سرور برقرار نشد', true); }
function documentErrorMessage(err) {
  const message=String(err?.message||'');
  // A lost response or server failure can occur after the document/project was
  // committed. Never claim nothing was saved and encourage a duplicate send.
  if (!Number.isInteger(err?.status)||err.status>=500) return 'نتیجهٔ ارسال نامشخص است؛ ممکن است سند یا پروژه ذخیره شده باشد. پیش از ارسال دوباره فهرست پروژه‌ها و دانش را بررسی کنید.';
  // The extractor's wording ("No readable content in …") and the
  // create_project guard both mean the same thing to the founder.
  if (/no extractable text|at least 10 extractable characters|no readable content|no text layer|scanned/i.test(message)) {
    const ocr=/OCR status:\s*(none|off)/i.test(message)||/OCR (is )?(unavailable|not configured)/i.test(message);
    return 'متن قابل‌استخراج کافی پیدا نشد و سند ذخیره نشد. '+ (ocr
      ? 'روی این سرور OCR فعال نیست؛ برای فایل اسکن یا تصویر، Tesseract را نصب کنید یا یک مدل بینایی در تنظیمات OCR بگذارید.'
      : 'اگر فایل اسکن یا تصویر است، از خوانده‌شدن متن آن مطمئن شوید.');
  }
  if (/Could not parse PDF/i.test(message)) return 'خواندن ساختار PDF ناموفق بود و سند ذخیره نشد. بازشدن فایل و رمزدار نبودن آن را بررسی کنید.';
  if (/size limit|character limit|exceeds the configured/i.test(message)) return 'اندازهٔ فایل یا متن استخراج‌شده از سقف مجاز بیشتر است؛ سند ذخیره نشد.';
  if (/UTF-8/i.test(message)) return 'فایل متنی باید UTF-8 باشد؛ سند ذخیره نشد.';
  return 'سند پردازش نشد: '+(message.slice(0,240)||'خطای نامشخص');
}
function pdfCoverage(doc) {
  if (!Number.isInteger(doc?.pages)) return '';
  const missing=(Array.isArray(doc.pages_without_text)?doc.pages_without_text:[]).filter(n=>Number.isInteger(n)&&n>0&&n<=doc.pages);
  const list=missing.slice(0,30).map(number).join('، ')+(missing.length>30?'، …':'');
  return `${number(doc.pages-missing.length)} از ${number(doc.pages)} صفحه دارای متن قابل‌استخراج است؛ ${number(missing.length)} صفحه بدون متن${list?' (صفحه‌های '+list+')':''}.`;
}
function uploadResultsHtml(results, total) {
  const failed=results.filter(r=>!r.ok).length;
  return `<p>${number(results.length)} از ${number(total)} پردازش شد · ${number(failed)} خطا. نمایه‌سازی به معنی مطالعهٔ مدل نیست.</p>`+
    results.map(r=>`<p class="upload-result ${r.ok?'':'upload-error'}"><b dir="auto">${esc(r.name)}</b> · ${esc(r.message)}</p>`).join('');
}
async function uploadKnowledgeFiles(files,scope,onProgress) {
  const results=[];
  for(const file of files){
    const form=new FormData();form.append('file',file);form.append('scope',scope);
    try{
      const {document:doc}=await api('/api/knowledge/upload',{method:'POST',body:form});
      const coverage=pdfCoverage(doc);
      results.push({name:file.name,ok:true,message:`ذخیره و نمایه شد · ${number(doc.chunks)} بخش · ${number(doc.size)} نویسه${coverage?' · '+coverage+' متن موجود نیز ممکن است ناقص یا ناخوانا باشد؛ OCR انجام نمی‌شود.':''}`});
    }catch(err){results.push({name:file.name,ok:false,message:documentErrorMessage(err)});}
    onProgress(uploadResultsHtml(results,files.length));
  }
  return {results,html:uploadResultsHtml(results,files.length)};
}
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
  if(view!=='integrations')clearTimeout(nativeJobsTimer);
  if(view!=='usage'){clearTimeout(resourceTimer);resourceHydrated=false;resourceLoadVersion++;}
  if(state.view!==view)stopActivity();
  state.view = view; $('#sidebar').classList.remove('open');
  $$('.nav-item').forEach(x => x.classList.toggle('active', x.dataset.view === view));
  $$('.view').forEach(x => x.classList.toggle('active', x.id === 'view-' + view));
  $('#view-title').textContent = views[view]; $('#breadcrumb').textContent = views[view];
  try { await loadView(view); } catch (e) { handleError(e); }
}
async function loadView(view=state.view) {
  const loaders = {dashboard:loadDashboard, company:loadCompany, workspace:loadRooms, agents:loadAgents,
    projects:loadProjects, knowledge:loadKnowledge, media:loadMedia, memory:loadMemory, quality:loadQuality, integrations:loadIntegrations,
    models:loadModels, usage:loadUsage, network:loadNetwork};
  return loaders[view]?.();
}
async function loadAgentData() {
  const [a,u] = await Promise.all([api('/api/agents?include_retired=true'), api('/api/usage/agents')]);
  state.agents = a.agents || []; state.usage = u.agents || {}; return state.agents;
}


/* ------------------------------------------------------------------ media */
let mediaJobsTimer=null, mediaConfig=null;
const mediaStatusLabels={prepared:'آمادهٔ تأیید',running:'در حال ساخت',completed:'تکمیل‌شده',failed:'ناموفق',interrupted:'متوقف‌شده',cancelled:'لغوشده'};
function mediaFileUrl(job){
  const file=(job.files||[])[0]; if(!file) return '';
  return `/api/media/jobs/${encodeURIComponent(job.job_id)}/file/${encodeURIComponent(file)}`;
}
function mediaPreview(job){
  // Blob fetch, not an <img src>: the founder token travels in a header, so a
  // plain image URL would 403 when authentication is enabled.
  return `<div class="media-preview" data-media-preview="${esc(job.job_id)}"><span class="hint">در حال بارگذاری پیش‌نمایش…</span></div>`;
}
async function loadMediaPreview(jobId){
  const box=document.querySelector(`[data-media-preview="${CSS.escape(jobId)}"]`);
  if(!box) return;
  const jobs=window.__mediaJobs||[], job=jobs.find(j=>j.job_id===jobId); if(!job) return;
  const file=(job.files||[])[0]; if(!file) return;
  try{
    const headers={}; if(state.token) headers['X-Founder-Token']=state.token;
    const response=await fetch(`/api/media/jobs/${encodeURIComponent(jobId)}/file/${encodeURIComponent(file)}`,{headers});
    if(!response.ok) throw new Error(`خطای دریافت فایل ${response.status}`);
    const blob=await response.blob(), url=URL.createObjectURL(blob);
    box.innerHTML = job.kind==='video'
      ? `<video src="${url}" controls autoplay muted loop playsinline></video>`
      : `<img src="${url}" alt="${esc(job.spec?.prompt||'تصویر تولیدشده')}" loading="lazy">`;
  }catch(err){ box.innerHTML=`<span class="hint">${esc(err.message)}</span>`; }
}
function renderMediaJobs(data){
  const jobs=Array.isArray(data?.jobs)?data.jobs:[]; window.__mediaJobs=jobs;
  $('#media-count').textContent = jobs.length ? `${number(jobs.length)} کار رسانه` : 'هنوز کاری ثبت نشده';
  $('#media-jobs').innerHTML = jobs.map(job=>{
    const spec=job.spec||{}, running=job.status==='running';
    const canStart=job.status==='prepared' && mediaConfig?.enabled;
    return `<div class="document-row" data-media-job="${esc(job.job_id)}">
      <div><b>${job.kind==='video'?'ویدیو':'تصویر'} · ${esc(spec.title||spec.prompt||'')}</b>
      <p>${statusPill(job.status)} ${running?'<span class="hint">در حال ساخت…</span>':''}
      ${job.simulated?' · <span class="hint">مدل آزمایشی (شبیه‌سازی)</span>':''}
      ${Number.isFinite(job.elapsed_seconds)?` · ${number(job.elapsed_seconds)} ثانیه`:''}</p>
      <p dir="auto" class="hint">${esc((spec.prompt||'').slice(0,220))}</p>
      ${job.error?`<p class="hint" dir="auto">${esc(job.error)}</p>`:''}
      ${job.status==='completed'?mediaPreview(job)+`<button type="button" class="secondary-btn" data-media-download="${esc(job.job_id)}">دانلود ${esc((job.files||[])[0]||'')}</button>`:''}
      ${canStart?`<button type="button" class="primary-btn" data-media-start="${esc(job.job_id)}">تأیید و شروع ساخت</button>`:''}
      ${job.kind==='video'&&job.status==='completed'?`<p class="hint">خروجی ویدیو WebP متحرک است؛ برای MP4 به ffmpeg جداگانه نیاز دارید.</p>`:''}
      ${running?`<button type="button" class="secondary-btn" data-media-cancel="${esc(job.job_id)}">توقف این ساخت</button>`:''}
      </div></div>`;
  }).join('') || '<p class="hint">هنوز کاری ساخته نشده است.</p>';
  jobs.filter(j=>j.status==='completed'&&(j.files||[]).length).slice(0,6).forEach(j=>loadMediaPreview(j.job_id));
}
function refreshMediaAgents(){
  // Only members of the selected project can start media work, so the picker
  // must never offer someone the server will reject.
  const agents=window.__mediaAgents||[], projects=window.__mediaProjects||[];
  const projectId=$('#media-project').value;
  const project=projects.find(p=>p.project_id===projectId);
  const members=new Set(project?.team||[]);
  const eligible=agents.filter(a=>a.status==='active'&&(!projectId||members.has(a.agent_id)));
  $('#media-agent').innerHTML=eligible.map(a=>`<option value="${esc(a.agent_id)}">${esc(a.name)} · ${esc(a.role)}</option>`).join('')
    || '<option value="">عضو فعالی در این پروژه نیست</option>';
}
async function loadMediaJobs(){
  try { renderMediaJobs(await api('/api/media/jobs')); }
  catch(e){ $('#media-jobs').innerHTML=`<p class="hint">${esc(e.message)}</p>`; }
}
async function loadMedia(){
  const [status, config] = await Promise.all([api('/api/media'), api('/api/projects')]);
  mediaConfig = status.config || {};
  const enabled = !!status.enabled;
  const probeNote = enabled ? '' : ' · برای فعال‌سازی COMPANY_MEDIA_ENABLED=true و COMPANY_COMFYUI_BASE_URL را روی سرور تنظیم کنید';
  $('#media-status').innerHTML = enabled
    ? `استودیو فعال است · سرور: <b dir="ltr">${esc(mediaConfig.base_url||'—')}</b> · مدل تصویر: <span dir="ltr">${esc(mediaConfig.models?.image||'—')}</span>`
    : `استودیوی رسانه غیرفعال است${probeNote}`;
  const agents=(state.agents&&state.agents.length)?state.agents:await loadAgentData();
  window.__mediaAgents=agents;
  const projects=(config.projects||[]).filter(p=>p.status!=='cancelled');
  window.__mediaProjects=projects;
  $('#media-project').innerHTML=projects.map(p=>`<option value="${esc(p.project_id)}">${esc(p.name||p.project_id)}</option>`).join('')||'<option value="">ابتدا یک پروژه بسازید</option>';
  refreshMediaAgents();
  if(enabled){
    try{
      const probe=await api('/api/media/probe');
      $('#media-status').textContent = probe.ok
        ? `استودیو فعال و ComfyUI در دسترس است · نسخهٔ ${probe.comfyui_version||'?'} · دستگاه: ${(probe.devices||[]).map(d=>d.name).join(', ')||'—'}`
        : `استودیو فعال است اما ComfyUI پاسخ نداد: ${probe.error||'خطای نامشخص'}`;
    }catch(e){ /* keep the configuration line */ }
  }
  await loadMediaJobs();
  clearTimeout(mediaJobsTimer);
  if(state.view==='media') mediaJobsTimer=setTimeout(loadMediaJobs, 4000);
}
async function submitMediaProposal(form){
  const data=new FormData(form);
  const payload={ kind:data.get('kind'), agent_id:data.get('agent_id'), project_id:data.get('project_id'),
    brief:data.get('brief'), width:Number(data.get('width')||1024), height:Number(data.get('height')||1024),
    frames:Number(data.get('frames')||33) };
  if(!payload.project_id) throw new Error('ابتدا یک پروژه بسازید');
  const useModel=form.querySelector('[name=use_model]')?.checked;
  const path=useModel?'/api/media/jobs/propose':'/api/media/jobs';
  const body=useModel?{...payload,request:payload.brief}:payload;
  const result=await api(path,{method:'POST',body:JSON.stringify(body)});
  const spec=result.proposal||result.job?.spec||{};
  $('#media-proposal').innerHTML=`<div class="info-banner"><svg><use href="#i-check"/></svg><span>پیشنهاد ساخته شد و «آمادهٔ تأیید» است. پرامپت نهایی:</span></div>
    <p dir="auto" class="report-text">${esc(spec.prompt||'')}</p>
    ${spec.negative_prompt?`<p class="hint" dir="auto">پرهیز: ${esc(spec.negative_prompt)}</p>`:''}
    <p class="hint">هیچ اجرایی انجام نشده است؛ از فهرست کنار، دکمهٔ «تأیید و شروع ساخت» را بزنید.</p>`;
  await loadMediaJobs();
}
async function startMediaJob(jobId){
  const result=await api(`/api/media/jobs/${encodeURIComponent(jobId)}/start`,{method:'POST',body:JSON.stringify({confirmed:true})});
  toast('ساخت رسانه آغاز شد');
  await loadMediaJobs();
  return result;
}
document.addEventListener('click', async event=>{
  const dl=event.target.closest('[data-media-download]');
  if(dl){
    event.preventDefault(); dl.disabled=true;
    try{
      const job=(window.__mediaJobs||[]).find(j=>j.job_id===dl.dataset.mediaDownload);
      const file=(job?.files||[])[0]; if(!file) throw new Error('فایلی برای این کار ثبت نشده است');
      const headers={}; if(state.token) headers['X-Founder-Token']=state.token;
      const response=await fetch(`/api/media/jobs/${encodeURIComponent(job.job_id)}/file/${encodeURIComponent(file)}`,{headers});
      if(!response.ok) throw new Error(`خطای دریافت فایل ${response.status}`);
      const blob=await response.blob(), url=URL.createObjectURL(blob), link=document.createElement('a');
      link.href=url; link.download=file; document.body.append(link); link.click(); link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    }catch(err){ handleError(err); } finally{ dl.disabled=false; }
    return;
  }
  const stop=event.target.closest('[data-media-cancel]');
  if(stop){
    event.preventDefault();
    if(!confirm('این ساخت متوقف و برای همیشه لغو شود؟')) return;
    stop.disabled=true;
    try{
      await api(`/api/media/jobs/${encodeURIComponent(stop.dataset.mediaCancel)}/cancel`,{method:'POST',body:'{}'});
      toast('ساخت رسانه لغو شد'); await loadMediaJobs();
    }catch(e){ handleError(e); } finally{ stop.disabled=false; }
    return;
  }
  const start=event.target.closest('[data-media-start]');
  if(start){
    event.preventDefault(); start.disabled=true;
    try{ await startMediaJob(start.dataset.mediaStart); }
    catch(e){ handleError(e); } finally{ start.disabled=false; }
  }
});
document.addEventListener('change', event=>{
  if(event.target.id==='media-project') refreshMediaAgents();
});
document.addEventListener('submit', async event=>{
  if(event.target.id!=='media-form') return;
  event.preventDefault(); const button=event.target.querySelector('button[type=submit]');
  if(button) button.disabled=true;
  try{ await submitMediaProposal(event.target); }
  catch(e){ handleError(e); } finally{ if(button) button.disabled=false; }
});

/* Actual in-flight model calls and durable document coverage. The pulse is
   only shown for an observed call, never for an assumed working agent. */
const workKinds={readiness_answer:'آزمون آمادگی: پاسخ',readiness_review:'آزمون آمادگی: داوری',document_study:'مطالعهٔ متن سند',document_synthesis:'ترکیب یادداشت‌های سند',plan:'برنامه‌ریزی پروژه',workspace_plan:'برنامه‌ریزی Workspace',turn:'پاسخ و همکاری',deliverable:'تهیهٔ خروجی',synthesize:'جمع‌بندی پروژه',review:'بازبینی کیفیت',decide:'بررسی تصمیم',department_review:'بازبینی واحد',reflection:'بازنگری روش کار',ceo_practice_review:'بازبینی روش‌های تیم',company_proposal:'پیشنهاد ساختار شرکت',connection_test:'آزمون اتصال مدل',github_inspection:'بررسی مخزن',native_scene_proposal:'پیشنهاد صحنه',download_review:'بررسی دریافت'};

/* Live activity tracking: observed model calls and durable project status are
   shown separately, so a status is never mistaken for an in-flight request. */
function activityOrbit(status) {
  if (status === 'failed' || status === 'cancelled') return 'orbit-error';
  if (status === 'completed' || status === 'approved') return 'orbit-complete';
  if (status === 'active' || status === 'running') return 'orbit-pulse';
  if (status === 'paused' || status === 'draft') return 'orbit-idle';
  return 'orbit-warn';
}
function renderActivity(data, target) {
  const active = Array.isArray(data.active) ? data.active : [];
  const projects = Array.isArray(data.projects) ? data.projects : [];
  const calls = active.map(item => {
    const agent = state.agents.find(x => x.agent_id === item.agent_id) || {name:item.agent_id || 'سیستم', agent_id:item.agent_id};
    const kind = workKinds[item.kind] || workKinds[String(item.kind || '').replace(/^workspace_/, '')] || 'فراخوانی مدل';
    const project = projects.find(p => p.project_id === item.project_id);
    const where = project ? project.name : (String(item.project_id || '').startsWith('consult_') ? 'گفتگوی خصوصی' : (item.project_id || ''));
    const elapsed = item.started_at ? Math.max(0, Math.floor((data.sampled_at || Date.now()/1000) - Number(item.started_at))) : 0;
    return `<div class="live-person orbit-pulse"><span class="live-orbit" aria-hidden="true"></span>${avatar(agent.name,item.agent_id)}<div><b>${esc(agent.name)}</b><small>${esc(kind)}${where?' · '+esc(where):''} · ${number(elapsed)} ثانیه از شروع · <span class="status-pill good">درخواست مدل فعال</span></small></div></div>`;
  }).join('');
  const projectRows = projects.map(project => {
    const status = String(project.status || (project.running ? 'running' : 'pending'));
    const study = project.study && typeof project.study === 'object' ? project.study : null;
    const hasProgress = study && Number.isFinite(Number(study.total_chunks)) && Number(study.total_chunks) > 0;
    const stopped = status === 'failed' || status === 'cancelled';
    const statusText = status === 'failed' ? 'متوقف؛ نیازمند بررسی' : statusLabel(status);
    const phaseText = project.phase ? ` · ${project.phase === 'studying' ? 'مطالعهٔ سند' : project.phase === 'synthesizing' ? 'ترکیب یادداشت‌ها' : project.phase === 'ready_to_plan' ? 'آمادهٔ برنامه‌ریزی' : platformText(project.phase)}` : '';
    const studyText = study ? `${study.status === 'running' ? 'مطالعهٔ متن سند' : study.status === 'completed' ? 'مطالعهٔ سند تکمیل شد' : study.status === 'paused' ? 'مطالعهٔ سند متوقف شد' : study.status === 'failed' ? 'مطالعهٔ سند ناموفق بود' : 'وضعیت مطالعهٔ سند'}${hasProgress ? ` · ${number(study.cursor)} از ${number(study.total_chunks)} بخش` : ''}` : '';
    const reason = stopped && project.stop_reason ? `<small>${esc(platformText(project.stop_reason))}</small>` : '';
    const progress = hasProgress ? `<progress value="${Math.min(Number(study.cursor)||0,Number(study.total_chunks))}" max="${Number(study.total_chunks)}" aria-label="پیشرفت مطالعهٔ سند"></progress><div class="live-progress-label"><span>${number(study.cursor)} از ${number(study.total_chunks)} بخش</span><span>${number(study.batches)} دسته</span></div>` : '';
    return `<div class="live-project ${activityOrbit(status)}"><div class="live-project-head"><b>${esc(project.name || project.project_id)}</b><span><i class="live-orbit" aria-hidden="true"></i><span class="status-pill ${status === 'failed' || status === 'cancelled' ? 'bad' : status === 'completed' ? 'good' : 'warn'}">${esc(statusText)}</span><button type="button" class="link-btn" data-room="${esc(project.project_id)}">اتاق گفتگو</button></span></div><small>${esc(project.project_id)}${phaseText}${studyText ? ' · '+esc(studyText) : ''}</small>${reason}${progress}</div>`;
  }).join('');
  const empty = !calls && !projectRows;
  target.innerHTML = `<div class="live-heading"><h3>وضعیت زندهٔ شرکت</h3><span class="live-count">${number(calls ? active.length : 0)} فراخوانی فعال · ${number(projects.length)} وضعیت</span></div>${calls ? `<div class="live-people">${calls}</div>` : ''}${projectRows || (!calls ? `<div class="live-empty"><span class="live-orbit orbit-idle" aria-hidden="true"></span>${svg('spark')}<div><b>${empty ? 'هیچ فعالیت یا پروژهٔ جاری ثبت نشده است' : 'در حال انتظار درخواست مدل'}</b><small>وضعیت‌های پروژه و سند به‌صورت دوره‌ای تازه می‌شوند.</small></div></div>` : '')}<p class="live-footnote">فراخوانی فعال فقط هنگام مشاهدهٔ واقعی درخواست مدل نشان داده می‌شود؛ وضعیت پروژه جداگانه از ثبت پایدار سرور می‌آید.</p>`;
}
function startActivity() {
  const target = state.view === 'workspace' ? $('#workspace-live') : $('#dashboard-live');
  if (!target) return;
  const projectId = state.view === 'workspace' ? state.projectId : null;
  if (state.activityLive && state.activityTarget === target.id && state.activityProjectId === projectId) return;
  stopActivity();
  state.activityLive = true;
  state.activityTarget = target.id;
  state.activityProjectId = projectId;
  const poll = async () => {
    if (!state.activityLive || state.activityTarget !== target.id) return;
    const version = ++state.activityVersion;
    try {
      const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
      const data = await api('/api/activity' + query);
      if (version === state.activityVersion && state.activityLive) renderActivity(data, target);
    } catch (err) {
      if (version === state.activityVersion && state.activityLive) {
        target.innerHTML = `<div class="live-empty error"><span class="live-orbit orbit-error" aria-hidden="true"></span>${svg('alert')}<div><b>اتصال قطع شد</b><small>${esc(err?.message || 'تلاش مجدد در ۳ ثانیه')}</small></div></div>`;
      }
    }
    if (version === state.activityVersion && state.activityLive) state.activityTimer = setTimeout(poll, 3000);
  };
  poll();
}
function stopActivity() {
  state.activityLive = false;
  state.activityVersion++;
  if (state.activityTimer) clearTimeout(state.activityTimer);
  state.activityTimer = null;
  state.activityTarget = '';
  state.activityProjectId = null;
}

/* Dashboard */
const eventTitles = {'project.created':'درخواست جدید ثبت شد','project.started':'پروژه آغاز شد','project.plan':'برنامه مدیرعامل آماده شد',
 'project.staffed':'تیم پروژه انتخاب شد','agent.turn':'یکی از اعضا در گفتگو مشارکت کرد','agent.handoff':'درخواست بین اعضای تیم',
 'room.message':'پیام جدید در اتاق','room.created':'اتاق گفتگو ساخته شد','collaboration.round':'دور جدید گفتگو',
 'collaboration.critique':'بررسی و نقد همکار','quality.review':'بررسی کیفیت خروجی','artifact.updated':'خروجی پروژه به‌روز شد',
 'decision.resolved':'یک تصمیم جمع‌بندی شد','project.finished':'کار پروژه به پایان رسید','project.failed':'پروژه نیاز به بررسی دارد',
 'agent.evolved':'روش کار عضوی از تیم به‌روزرسانی شد','agent.evolution_rolled_back':'تغییر روش کار بازگردانده شد',
 'ceo.roles_defined':'مدیرعامل نقش‌های مجازی را مشخص کرد','knowledge.ingested':'سند جدید به دانش اضافه شد','company.configured':'شرکت تنظیم شد'};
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
  $('#activity-feed').innerHTML = events.slice(0,6).map(e => `<div class="activity-item"><div class="activity-icon">${svg(e.type?.includes('project')?'folder':e.type?.includes('quality')?'target':'spark')}</div><div class="activity-text"><b>${esc(eventTitles[e.type] || e.type || 'رویداد')}</b><small>${esc(platformText((e.message || '').slice(0,180)))}</small></div><span class="activity-time">${clock(e.created_at)}</span></div>`).join('') || empty('spark','هنوز فعالیتی ثبت نشده','با تعریف شرکت یا ثبت یک درخواست، فعالیت تیم از اینجا دیده می‌شود.','company','شروع کنید');
  const agents = (data.agents || []).filter(a => a.status !== 'retired');
  $('#team-overview').innerHTML = agents.slice(0,6).map(a => `<div class="team-member">${avatar(a.name,a.agent_id)}<div class="member-meta"><b>${esc(a.name)}</b><small>${esc(a.role)}</small></div><label class="switch" title="${a.status === 'active' ? 'متوقف کردن' : 'فعال کردن'}"><input type="checkbox" data-toggle-agent="${esc(a.agent_id)}" ${a.status === 'active' ? 'checked' : ''} aria-label="تغییر وضعیت ${esc(a.name)}"><span></span></label></div>`).join('') || empty('users','عضوی یافت نشد','اعضای شرکت را از بخش تیم اضافه کنید.');
  $('#recent-projects').innerHTML = state.projects.length ? `<div class="table-wrap"><table><thead><tr><th>پروژه</th><th>وضعیت</th><th>اعضا</th><th>نوبت‌ها</th><th></th></tr></thead><tbody>${state.projects.slice(0,5).map(p=>`<tr><td><span class="table-title">${esc(p.name || p.goal.slice(0,40))}</span><span class="table-sub">${esc(p.goal.slice(0,75))}</span></td><td>${statusPill(p.status)}</td><td>${number((p.team || []).length)} عضو</td><td>${number(p.usage?.turns)}</td><td><button class="link-btn" data-room="${esc(p.project_id)}">اتاق گفتگو ←</button></td></tr>`).join('')}</tbody></table></div>` : empty('folder','پروژه‌ای وجود ندارد','درخواست خود را ثبت کنید تا مدیرعامل برنامه‌ریزی را آغاز کند.','new-project','ثبت درخواست');
  startActivity();
}
async function changeAgentStatus(id, on) {
  await api(`/api/agents/${encodeURIComponent(id)}/${on?'resume':'pause'}`, {method:'POST'});
  toast(on ? 'عضو تیم فعال شد' : 'عضو تیم متوقف شد؛ نوبت در حال اجرا ممکن است به پایان برسد.');
  await loadView();
}

/* Company proposal */
async function loadCompany() {
  const org = await api('/api/company');
  if (!$('#company-description').value && org.company?.mission && !['AI Company OS','Ravinqa'].includes(org.company.name)) $('#company-description').value = org.company.mission;
  $('#ceo-intake-status').innerHTML=`<div class="info-banner">${svg('alert')}<span>این ارسال از مسیر واحدهای ترتیبی در موتور محلی استفاده می‌کند، نه عامل‌های آزمایشی Workspace. پس از آزمون آمادگی، همهٔ بخش‌های متن استخراج‌شده به‌ترتیب به مدل فرستاده و یادداشت‌ها برای برنامه‌ریزی خلاصه می‌شوند؛ این کار چندین فراخوانی، زمان و احتمالاً هزینه دارد و ممکن است با بودجه متوقف شود. PDF فقط از لایهٔ متن استخراج می‌شود و OCR داخلی ندارد؛ پوشش به معنی فهم کامل نیست.</span></div>`+(state.config?.simulated?modelNotice(true):'');
  if (state.proposal) renderProposal();
}
$('#ceo-document-form').addEventListener('submit', async e => {
  e.preventDefault(); const form=e.currentTarget, button=$('#ceo-document-submit');
  button.disabled=true; button.textContent='در حال ارسال و آماده‌سازی سند...';
  try {
    const result=await api('/api/ceo/document',{method:'POST',body:new FormData(form)});
    state.projectId=result.project.project_id;state.roomId=null;
    if(result.run?.status==='failed'){
      $('#ceo-intake-status').innerHTML=`<div class="info-banner warning">${svg('alert')}<span>سند ذخیره شد اما پروژه شروع نشد. پیش از ارسال دوباره گزارش پروژهٔ ذخیره‌شده را بررسی کنید. <button type="button" class="link-btn" data-report="${esc(state.projectId)}">گزارش سند و پروژه ←</button></span></div>`;
      toast('سند ذخیره شد اما پروژه شروع نشد؛ گزارش را ببینید.',true);return;
    }
    form.reset();
    const missing=result.document.pages_without_text||[];
    toast(missing.length?`سند نمایه شد؛ ${number(missing.length)} صفحه بدون متن است. گزارش سند را ببینید.`:'سند ذخیره شد؛ مطالعهٔ بخش‌ها پس از آزمون آمادگی آغاز می‌شود.',!!missing.length);
    await setView('workspace');
  } catch(err){const message=documentErrorMessage(err);$('#ceo-intake-status').innerHTML=`<div class="info-banner warning">${svg('alert')}<span>${esc(message)}</span></div>`;toast(message,true);} finally {button.disabled=false;button.innerHTML=svg('send')+' ارسال به مدیرعامل و شروع کار';}
});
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
    try { const result=await api('/api/company/apply-proposal',{method:'POST',body:json({name:form.elements.namedItem('name').value,mission:form.elements.namedItem('mission').value,roles:selected,workflow:(p.workflow||[]).map(v=>typeof v==='string'?v:(v.title||v.description||'')).filter(Boolean)})});
      state.proposal=null; $('#proposal-result').innerHTML=''; toast(`${number(result.agents.length)} نقش ساخته شد`); await loadAgentData();
      showProjectDialog({goal:$('#company-description').value, team:result.agents.map(a=>a.agent_id), goals:(p.goals||[]).map(g=>typeof g==='string'?g:g.name).filter(Boolean)});
    } catch(err){handleError(err);} finally {submit.disabled=false;}
  });
}

/* Projects and workspace */
function showProjectDialog(initial={}) {
  const candidates=state.agents.filter(a=>a.status==='active'&&!a.is_ceo);
  openDialog('درخواست جدید برای شرکت', `<form id="project-form" class="dialog-form"><label>نام پروژه (اختیاری)<input name="name" placeholder="مثلاً طراحی محصول جدید"></label><label>هدف و شرح درخواست<textarea name="goal" rows="5" required minlength="3" placeholder="از تیم چه نتیجه‌ای می‌خواهید؟">${esc(initial.goal||'')}</textarea></label><label>معیارهای موفقیت (هر خط یک معیار)<textarea name="goals" rows="3" placeholder="مثلاً هر ادعا منبع داشته باشد">${esc((initial.goals||[]).join('\n'))}</textarea></label><label>اعضای مدنظر (اختیاری)</label><div class="check-grid">${candidates.map(a=>`<label><input type="checkbox" name="team" value="${esc(a.agent_id)}" ${(initial.team||[]).includes(a.agent_id)?'checked':''}>${esc(a.name)} · ${esc(a.role)}</label>`).join('')}</div><p class="hint">اگر عضوی انتخاب نکنید مدیرعامل تیم را پیشنهاد می‌دهد. نقش‌های کنترل کیفیت و مالی فعال نیز به تیم اضافه می‌شوند.</p><label>روش همکاری<select name="workflow_mode"><option value="departmental">واحدهای ترتیبی با بازبینی مدیران · موتور محلی</option><option value="flat">جلسهٔ مشترک قدیمی</option></select></label><p class="hint">واحدهای ترتیبی فقط در موتور محلی فعال‌اند؛ بازبینی مدل تضمین صحت نیست.</p>${state.config?.openagents?.workspace_agents_enabled?'<label>محیط اجرا<select name="execution_mode"><option value="local">موتور محلی شرکت</option><option value="workspace_agents_preview">عامل‌های Workspace رسمی · آزمایشی</option></select></label><p class="hint">حالت آزمایشی از رشته و پیام‌های واقعی Workspace استفاده می‌کند؛ این حالت هنوز آزمون پذیرش کامل را تضمین نمی‌کند.</p>':''}${state.config?.simulated ? modelNotice(true):''}<div class="button-row"><button class="primary-btn" type="submit">شروع جلسه و پروژه</button><button class="secondary-btn" type="button" data-close-dialog>انصراف</button></div></form>`);
  const executionSelect=$('#project-form select[name=execution_mode]'), workflowSelect=$('#project-form select[name=workflow_mode]');
  if(executionSelect)executionSelect.addEventListener('change',()=>{const workspace=executionSelect.value==='workspace_agents_preview';workflowSelect.querySelector('option[value=departmental]').disabled=workspace;if(workspace)workflowSelect.value='flat';});
  $('#project-form').addEventListener('submit', async e => {
    e.preventDefault(); const f=e.currentTarget, btn=$('button[type=submit]',f); btn.disabled=true;
    try {const payload={name:f.elements.namedItem('name').value.trim()||null,goal:f.elements.namedItem('goal').value.trim(),goals:f.elements.namedItem('goals').value.split('\n').map(x=>x.trim()).filter(Boolean),team:$$('input[name=team]:checked',f).map(x=>x.value),execution_mode:f.elements.namedItem('execution_mode')?.value||'local',workflow_mode:f.elements.namedItem('workflow_mode').value,run:true};
      const result=await api('/api/projects',{method:'POST',body:json(payload)}); closeDialog(); state.projectId=result.project.project_id;state.roomId=null; toast('درخواست ثبت شد؛ مدیرعامل در حال برنامه‌ریزی است.'); await setView('workspace');
    } catch(err){handleError(err);} finally {btn.disabled=false;}
  });
}
async function loadProjects(){const version=++projectsLoadVersion,data=await api('/api/projects');if(version!==projectsLoadVersion||state.view!=='projects')return;state.projects=data.projects||[];renderProjects();}
function renderProjects(){
  $('#project-grid').innerHTML=state.projects.map(p=>`<div class="project-card"><div class="panel-heading"><div><h3>${esc(p.name||p.goal.slice(0,45))}</h3><p>${esc(p.project_id)}</p></div>${statusPill(p.status)}</div><p class="project-goal">${esc(p.goal.slice(0,230))}</p><div class="project-meta"><span>${number((p.team||[]).length)} عضو</span><span>${number(p.usage?.turns)} نوبت</span><span>${number(p.usage?.tokens)} توکن</span></div><div class="button-row"><button class="secondary-btn" data-room="${esc(p.project_id)}">اتاق گفتگو</button><button class="link-btn" data-report="${esc(p.project_id)}">مشاهده گزارش ←</button>${projectControlButtons(p)}</div></div>`).join('')||empty('folder','هنوز پروژه‌ای ندارید','درخواست جدیدی برای مدیرعامل ثبت کنید.','new-project','درخواست جدید');
}
async function loadRooms(){
  const version=++roomLoadVersion;
  const [p]=await Promise.all([api('/api/projects'),state.agents.length?Promise.resolve():loadAgentData()]);
  if(version!==roomLoadVersion||state.view!=='workspace')return;
  state.projects=p.projects||[];
  if (!state.projects.some(x=>x.project_id===state.projectId)) state.projectId=state.projects[0]?.project_id||null;
  const project=state.projects.find(x=>x.project_id===state.projectId);
  const rooms=project?(await api(`/api/projects/${encodeURIComponent(project.project_id)}/rooms`)).rooms||[]:[];
  if(version!==roomLoadVersion||state.view!=='workspace'||state.projectId!==(project?.project_id||null))return;
  state.rooms=rooms;
  startActivity();
  if (!state.rooms.some(r=>r.room_id===state.roomId)) state.roomId=state.rooms.find(r=>r.room_id===project?.room_id)?.room_id||state.rooms[0]?.room_id||null;
  const stages=project?.metadata?.departmental?.stages||[];
  const ordered=[...state.rooms].sort((a,b)=>{
    const order=r=>r.kind==='board'?-1:stages.findIndex(s=>s.room_id===r.room_id);
    return order(a)-order(b);
  });
  $('#room-list').innerHTML=state.projects.map(item=>`<div class="room-group"><button class="room-button ${state.projectId===item.project_id?'selected':''}" data-room="${esc(item.project_id)}"><b>${esc(item.name||item.goal.slice(0,35))}</b><small>${esc(statusLabel(item.status))} · ${number((item.team||[]).length)} عضو</small></button>${state.projectId===item.project_id?ordered.map(room=>{const stage=stages.find(s=>s.room_id===room.room_id);return `<button class="room-button unit-room ${state.roomId===room.room_id?'selected':''}" data-unit-room="${esc(room.room_id)}"><b>${esc(room.kind==='board'?'اتاق مدیران':stage?`واحد ${stage.name}`:room.name)}</b><small>${esc(stage?statusLabel(stage.status):room.kind==='board'?'بحث و تأیید تحویل':'گفتگو')}</small></button>`;}).join(''):''}</div>`).join('')||empty('chat','اتاقی وجود ندارد','ابتدا درخواست جدید بسازید.','new-project','شروع');
  if(state.projectId) await renderRoom(state.projectId);
  else {
    $('#room-title').textContent='اتاقی انتخاب نشده';$('#room-meta').textContent='یک پروژه را از فهرست انتخاب کنید.';
    $('#room-report').hidden=true;$('#room-cancel').hidden=true;$('#room-pause').hidden=true;$('#room-intake').innerHTML='';$('#room-output').innerHTML='';
    $('#composer-input').disabled=true;$('#composer button').disabled=true;
    $('#room-messages').innerHTML=empty('chat','اتاقی وجود ندارد','ابتدا درخواست جدید بسازید.');
  }
}
async function openRoom(id){if(state.projectId!==id)state.roomId=null;state.projectId=id;if(state.view!=='workspace') await setView('workspace');else await loadRooms();}
async function renderRoom(id){
  const version=roomLoadVersion;
  const project=state.projects.find(p=>p.project_id===id) || (await api(`/api/projects/${encodeURIComponent(id)}`)).project;
  const roomId=state.roomId, selected=state.rooms.find(r=>r.room_id===roomId);
  const endpoint=roomId?`/api/projects/${encodeURIComponent(id)}/rooms/${encodeURIComponent(roomId)}/messages?limit=1000`:`/api/projects/${encodeURIComponent(id)}/messages?limit=1000`;
  const {messages}=await api(endpoint); if(version!==roomLoadVersion||state.view!=='workspace'||state.projectId!==id||state.roomId!==roomId)return;
  const stage=(project.metadata?.departmental?.stages||[]).find(s=>s.room_id===roomId);
  $('#room-title').textContent=selected?.kind==='board'?'اتاق مدیران · '+(project.name||'پروژه'):stage?'واحد '+stage.name:selected?.name||project.name||project.goal.slice(0,45);
  $('#room-meta').textContent=stage?`${statusLabel(stage.status)} · مدیر: ${stage.manager} · ${number((stage.members||[]).length)} عضو`:`${statusLabel(project.status)} · ${number((project.team||[]).length)} عضو · ${selected?.kind==='board'?'گفتگوی مدیران':'گفتگوی پروژه'}`;
  $('#room-output').innerHTML=stage?.artifact_id?`<div class="room-output-bar"><span>${stage.approved_artifact_id?'خروجی تأییدشدهٔ واحد':'پیش‌نویس واحد · هنوز تأیید نشده'}</span><button class="link-btn" data-stage-output="${esc(stage.artifact_id)}">دیدن خروجی ←</button></div>`:'';
  const intake=project.metadata?.ceo_intake, coverage=pdfCoverage(intake);
  $('#room-intake').innerHTML=intake?`<div class="room-intake-bar"><span>سند ثبت و نمایه شده است${coverage?' · '+esc(coverage):''} نمایه‌سازی به معنی مطالعهٔ مدل نیست.</span><button type="button" class="link-btn" data-report="${esc(id)}">گزارش و پیش‌نمایش متن ←</button></div>`:'';
  $('#room-report').hidden=false;
  const cancel=$('#room-cancel');cancel.hidden=!canCancelProject(project);cancel.dataset.cancel=id;
  const pause=$('#room-pause'),paused=project.status==='paused';
  pause.hidden=!(paused||['planning','running'].includes(project.status));
  pause.textContent=paused?'ادامهٔ پروژه':'توقف موقت';
  delete pause.dataset.projectPause;delete pause.dataset.projectResume;
  pause.dataset[paused?'projectResume':'projectPause']=id;
  const cancelled=project.status==='cancelled';
  $('#composer-input').disabled=cancelled||paused;$('#composer button').disabled=cancelled||paused;
  $('#composer-hint').textContent=cancelled?'این پروژه برای همیشه لغو شده است و پیام جدید نمی‌پذیرد؛ برای ادامه پروژهٔ جدید بسازید.':paused?'پروژه موقتاً متوقف است؛ برای ادامه از دکمهٔ «ادامهٔ پروژه» استفاده کنید.':'بدون خطاب، مدیر واحد پاسخ می‌دهد؛ برای خطاب به اعضای حاضر، شناسهٔ دقیق هر عضو را با @ بنویسید. هر پاسخ ممکن است فراخوانی مدل و هزینه داشته باشد و تابع بودجه است. پیام شما تأیید بازبینی را تغییر نمی‌دهد.';
  const byAgent=Object.fromEntries(state.agents.map(a=>[a.agent_id,a]));const byMessage=Object.fromEntries(messages.map(m=>[m.message_id,m]));
  const box=$('#room-messages'); const nearBottom=box.scrollHeight-box.scrollTop-box.clientHeight<140;
  box.innerHTML=messages.map(m=>{const a=byAgent[m.sender_id], name=m.sender_kind==='human'?'شما':m.sender_kind==='external'?m.sender_id:a?.name||m.sender_id, role=m.sender_kind==='external'?'پیام بیرونی Workspace':a?.role||(m.sender_kind==='system'?'سیستم':'');
    const parent=m.reply_to && byMessage[m.reply_to];const cites=m.metadata?.citations||[], apps=m.metadata?.app_sources||[];
    return `<div class="message ${esc(m.sender_kind)}">${avatar(name,m.sender_id)}<div class="message-content"><div class="message-head"><b>${esc(name)}</b><span>${esc(role)}</span><span> · ${clock(m.created_at)}</span><span class="tag">${esc(m.intent)}</span>${m.metadata?.provider==='mock'?'<span class="status-pill warn">آزمایشی</span>':''}</div>${parent?`<div class="message-reply">در پاسخ به ${esc(byAgent[parent.sender_id]?.name||parent.sender_id)}: ${esc((parent.text||'').slice(0,90))}</div>`:''}<div class="message-body" dir="auto">${esc(m.text)}</div>${cites.length?`<details class="message-meta"><summary>📎 ${number(cites.length)} منبع بازیابی‌شده</summary>${cites.map(c=>`<p dir="auto">${esc(c.title)}${c.page?` · صفحه ${number(c.page)}`:''} · ${esc(c.chunk_id)}<br>${esc(c.snippet||'')}</p>`).join('')}</details>`:''}${apps.length?`<div class="message-meta">${number(apps.filter(x=>x.ok).length)} منبع متصل</div>`:''}</div></div>`;
  }).join('') || empty('clock','در انتظار آغاز جلسه','مدیرعامل در حال آماده‌سازی اتاق و برنامه است.');
  if(nearBottom || messages.length<3) box.scrollTop=box.scrollHeight;
}
$('#composer').addEventListener('submit', async e=>{e.preventDefault();const input=$('#composer-input'),text=input.value.trim();if(!text||!state.projectId)return;
  const id=state.projectId, roomId=state.roomId;input.value='';const mentions=[...text.matchAll(/@([a-zA-Z0-9_-]+)/g)].map(x=>x[1]);
  const endpoint=roomId?`/api/projects/${encodeURIComponent(id)}/rooms/${encodeURIComponent(roomId)}/messages`:`/api/projects/${encodeURIComponent(id)}/messages`;
  try{await api(endpoint,{method:'POST',body:json({text,mentions})});await renderRoom(id);}catch(err){input.value=text;handleError(err);}
});
async function showStageOutput(projectId,artifactId){
  const item=await api(`/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(artifactId)}`);
  openDialog(item.title||'خروجی واحد',`<div class="report-block"><p class="hint">نویسنده: ${esc(item.author)} · نسخه ${number(item.version)} · تأیید مدل به معنی اثبات صحت نیست.</p><div class="report-text" dir="auto">${esc(item.content||'')}</div>${(item.citations||[]).map(citationHtml).join('')}</div>`);
}
let studyTimer=null;
const studyLabels={not_started:'هنوز آغاز نشده',ready:'آماده',running:'در حال ارسال',paused:'متوقف‌شده؛ قابل ادامه',interrupted:'قطع‌شده؛ قابل ادامه',completed:'همهٔ بخش‌های متنی ارسال شدند',complete_with_gaps:'بخش‌های متنی ارسال شدند؛ صفحهٔ بدون متن وجود دارد',invalidated:'نسخهٔ قدیمی؛ غیرقابل ادامه'};
async function createDocumentStudy(docId,agentId,projectId=null){
  const payload={doc_id:docId,agent_id:agentId};if(projectId)payload.project_id=projectId;
  const result=await api('/api/document-studies',{method:'POST',body:json(payload)});
  await showDocumentStudy(result.study.study_id);
}
async function showDocumentStudy(id){
  clearTimeout(studyTimer);
  const {study:s}=await api(`/api/document-studies/${encodeURIComponent(id)}`);
  const complete=['completed','complete_with_gaps'].includes(s.status), max=Math.max(0,Number(state.config?.budgets?.max_turns??80));
  const canAdvance=!complete&&s.status!=='running'&&s.status!=='invalidated'&&s.index_current!==false&&max>0;
  openDialog(`مطالعهٔ مرحله‌ای · ${s.title}`,`<div id="study-view" data-study-id="${esc(id)}"><div class="info-banner warning">${svg('alert')}<span>هر دسته یک فراخوانی مدل و احتمالاً هزینه دارد. پوشش نشان می‌دهد بخش‌های متن ارسال شده‌اند؛ فهم، صحت و به‌روز بودن را ثابت نمی‌کند. OCR انجام نمی‌شود.</span></div><div class="dialog-section"><h3>${esc(studyLabels[s.status]||s.status)}</h3><p class="hint">عضو: ${esc(s.agent_id)} · ${number(s.cursor)} از ${number(s.total_chunks)} بخش ارسال‌شده · ${number(s.batches)} دسته${s.pages!==null&&s.pages!==undefined?` · ${number(s.pages)} صفحه`:''}</p><progress max="${Math.max(1,Number(s.total_chunks))}" value="${Number(s.cursor)}"></progress>${(s.pages_without_text||[]).length?`<p class="hint">${number(s.pages_without_text.length)} صفحه متن قابل استخراج ندارد و ممکن است به OCR نیاز داشته باشد.</p>`:''}${s.last_error?`<p class="hint" dir="auto">${esc(s.last_error)}</p>`:''}${s.index_current===false?'<p class="hint">نسخهٔ نمایه تغییر کرده یا حذف شده است؛ این سابقه قابل ادامه نیست. برای نسخهٔ موجود یک مطالعهٔ جدید بسازید.</p>':''}${!complete&&max===0?'<p class="hint">بودجهٔ فراخوانی در تنظیمات سرور صفر است.</p>':''}${s.status==='running'?(s.run_owner==='project'?'<p class="hint">این مطالعه در اختیار پروژه است؛ برای توقف از گزارش پروژه اقدام کنید.</p>':'<button type="button" class="secondary-btn" id="study-cancel">توقف این نوبت</button>'):''}${canAdvance?`<form id="study-advance-form" class="form-stack"><label>حداکثر فراخوانی در این نوبت<input type="number" name="max_calls" min="1" max="${max}" value="${Math.min(8,max)}" required></label><button type="submit" class="primary-btn">شروع یا ادامهٔ مطالعه</button></form>`:''}</div><section class="dialog-section"><h3>یادداشت‌های ثبت‌شده</h3>${(s.results||[]).map(b=>`<details class="department-report"><summary>دسته ${number(b.batch_index+1)} · ${number(b.end_chunk-b.start_chunk)} بخش${b.pages?.length?` · صفحه‌های ${esc(b.pages.map(number).join('، '))}`:''}${b.simulated?' · آزمایشی':''}</summary><div class="report-text" dir="auto">${esc(b.summary)}</div><p class="hint" dir="auto">${esc((b.chunk_ids||[]).join(', '))}</p></details>`).join('')||'<p class="hint">هنوز دسته‌ای ارسال نشده است.</p>'}</section></div>`);
  if(s.status==='running')studyTimer=setTimeout(()=>{if($('#dialog').open&&$('#study-view')?.dataset.studyId===id)showDocumentStudy(id).catch(handleError);},1200);
  const form=$('#study-advance-form');if(form)form.addEventListener('submit',async e=>{e.preventDefault();const calls=Number(form.elements.namedItem('max_calls').value);if(!confirm(`حداکثر ${number(calls)} فراخوانی مدل برای مطالعهٔ سند انجام شود؟ هزینه و زمان به ارائه‌دهنده بستگی دارد.`))return;const button=$('button[type=submit]',form);button.disabled=true;try{await api(`/api/document-studies/${encodeURIComponent(id)}/advance`,{method:'POST',body:json({max_calls:calls})});await showDocumentStudy(id);}catch(err){handleError(err);}finally{button.disabled=false;}});
  const cancel=$('#study-cancel');if(cancel)cancel.addEventListener('click',async()=>{cancel.disabled=true;try{await api(`/api/document-studies/${encodeURIComponent(id)}/cancel`,{method:'POST'});await showDocumentStudy(id);}catch(err){handleError(err);}finally{cancel.disabled=false;}});
}
async function showReport(id){
  const report=await api(`/api/projects/${encodeURIComponent(id)}/report`),p=report.project;
  const evals=report.evaluations||[], staffing=p.metadata?.ceo_staffing, reflection=p.metadata?.reflection;
  const roleRows=(staffing?.selected_proposals||[]).map(role=>{const id=staffing.role_mappings?.[role.key], label=!id?'مسدود':(staffing.created||[]).includes(id)?'جدید':'استفادهٔ مجدد';
    return `<div class="report-line"><b>${esc(role.role)}</b> · ${esc(label)}${id?' · '+esc(id):''}<p class="hint" dir="auto">${esc(role.mission||'')}</p></div>`;}).join('');
  const staffingBlock=staffing?`<div class="report-block"><h3>نقش‌های تصمیم‌گرفته‌شده توسط مدیرعامل</h3><p class="hint" dir="auto">${staffing.simulated?'برنامه‌ریزی آزمایشی · ':''}${esc(staffing.provider||'')} · ${esc(staffing.model||'')}<br>ایجاد: ${esc((staffing.created||[]).join('، ')||'هیچ')} · استفادهٔ مجدد: ${esc((staffing.reused||[]).join('، ')||'هیچ')}<br>تیم پیشنهادی مدیرعامل: ${esc((p.metadata?.ceo_proposed_team||[]).join('، ')||'هیچ')}<br>افزوده‌شده با سیاست: ${esc((p.metadata?.team_supplemented_by_policy||[]).join('، ')||'هیچ')}</p>${roleRows}${(staffing.blocked||[]).map(x=>`<p class="hint">${esc(x.key)}: ${esc(x.reason)}</p>`).join('')}</div>`:'';
  const updates=(report.evolution||[]).map(r=>`<div class="report-line"><b>${esc(r.agent_id)}</b> · ${r.mechanism==='ceo_review'?'توسط مدیرعامل':'بازنگری خود عضو'} · ${r.simulated?'آزمایشی · ':''}${r.status==='rolled_back'?'بازگردانده شد':'اعمال‌شده'}<p class="hint" dir="auto">${esc(r.provider||'')} · ${esc(r.model||'')}<br>${esc((r.strategy_changes||[]).map(practiceChangeText).join('؛ '))}</p><button type="button" class="link-btn" data-agent="${esc(r.agent_id)}">مشاهدهٔ تاریخچه و بازگردانی ←</button></div>`).join('');
  const attempts=(report.reflection_attempts||[]).map(x=>`<p class="hint" dir="auto">${esc(x.agent_id)} · ${esc(x.status)} ${esc(x.reason||'')}</p>`).join('');
  const reflectionBlock=reflection?`<div class="report-block"><h3>بازنگری اعضا</h3><p class="hint">${reflection.enabled?'فعال':'غیرفعال'} · ${number((reflection.attempted||[]).length)} تلاش · ${number((reflection.updated||[]).length)} تغییر · این تغییرها اثبات بهبود نیستند.</p>${updates}${attempts}${(reflection.skipped||[]).map(x=>`<p class="hint">${esc(x.agent_id)}: ${esc(x.reason)}</p>`).join('')}</div>`:'';
  const management=report.management_attempt||reflection?.management;
  const managementBlock=management?`<div class="report-block"><h3>بازبینی مدیرعامل برای بهبود روش کار</h3><p class="hint">وضعیت: ${esc(management.status)} · اعضای بررسی‌شده: ${esc((management.targets||[]).join('، ')||'هیچ')} · تغییرها فقط از فهرست محدود انتخاب می‌شوند و قابل بازگشت‌اند. ${management.simulated?'آزمایشی.':''} <span dir="auto">${esc(management.reason||'')}</span>${(management.omitted_targets||[]).length?`<br>به‌دلیل سقف پیام بررسی نشدند: ${esc(management.omitted_targets.join('، '))}`:''}</p></div>`:'';
  const assessmentRows=Object.entries(report.readiness||{}).map(([aid,r])=>`<div class="report-line"><b>${esc(aid)}</b> · ${esc(readinessLabels[r?.status]||r?.status||'نامشخص')} · ${r?.score===null||r?.score===undefined?'بدون امتیاز':number(r.score)+' از ۱۰'}${r?.simulated?' · آزمایشی':''} <button type="button" class="link-btn" data-agent="${esc(aid)}">پاسخ‌ها و منابع ←</button></div>`).join('');
  const pendingAttempts=(report.readiness_attempts||[]).filter(r=>!(report.readiness||{})[r.agent_id]||r.status!=='passed').map(r=>`<div class="readiness-attempt"><p class="hint" dir="auto">${esc(r.agent_id)} · ${esc(readinessLabels[r.status]||r.status)} · ${esc(r.reason||'')}</p>${readinessDiagnostic(r)}<button type="button" class="link-btn" data-agent="${esc(r.agent_id)}">جزئیات و آزمون مجدد ←</button></div>`).join('');
  const currentCeo=report.ceo_current_readiness,latestCeo=currentCeo?.latest;
  const currentCeoBlock=currentCeo?`<div class="readiness-attempt"><b>وضعیت فعلی مدیرعامل: ${esc(readinessLabels[currentCeo.status]||currentCeo.status)}</b><p class="hint" dir="auto">${esc(latestCeo?.reason||'')}</p>${latestCeo?readinessDiagnostic(latestCeo):''}<button type="button" class="link-btn" data-agent="${esc(latestCeo?.agent_id||'ceo')}">جزئیات و آزمون مجدد ←</button></div>`:'';
  const readinessBlock=`<div class="report-block"><h3>آمادگی اعضا پیش از کار</h3><p class="hint">این‌ها آزمون‌های به‌کاررفته هنگام پروژه‌اند، نه لزوماً وضعیت فعلی؛ وضعیت فعلی در صفحهٔ هر عضو دیده می‌شود. داوری مدل گواهی تخصص مستقل نیست و تغییر تنظیمات یا روش کار ممکن است آزمون جدید بخواهد.</p>${currentCeoBlock}${assessmentRows||'<p class="hint">هنوز نتیجه‌ای به پروژه پیوند نشده است.</p>'}${pendingAttempts}</div>`;
  const memberIds=[...new Set([...(p.team||[]),...Object.keys(report.agent_usage||{})])];
  const membersBlock=`<div class="report-block"><h3>مصرف و خروجی هر عضو در این پروژه</h3><p class="hint">فراخوانی‌های آزمون و بازنگری نیز در توکن همان پروژه حساب می‌شوند؛ مصرف ناقص یا هزینهٔ نامعلوم ممکن است ثبت کامل نشده باشد.</p>${memberIds.map(aid=>{const u=(report.agent_usage||{})[aid]||{}, out=(report.outputs_by_agent||{})[aid]||{};return `<details class="department-report"><summary>${esc(aid)} · ${number((u.tokens_in||0)+(u.tokens_out||0))} توکن · ${number(out.count)} پیام</summary><p class="hint">ورودی ${number(u.tokens_in)} · خروجی ${number(u.tokens_out)} · ${number(u.calls)} فراخوانی · ${esc(costSummary(u))}${out.truncated?' · فقط ۲۰ پیام اخیر نمایش داده شده است':''}</p>${(out.messages||[]).map(m=>`<div class="report-text" dir="auto">${esc(m.text||'')}</div>`).join('')||'<p class="hint">پیامی ثبت نشده است.</p>'}<p class="hint">شناسهٔ خروجی‌ها: ${esc((out.artifact_ids||[]).join('، ')||'هیچ')}</p><button type="button" class="link-btn" data-agent-desk="${esc(aid)}">فضای عضو ←</button></details>`;}).join('')||'<p class="hint">هنوز عضوی مشارکت نکرده است.</p>'}</div>`;
  const n=report.network||{};
  const networkBlock=`<div class="report-block"><h3>حجم ثبت‌شدهٔ این پروژه</h3><p class="hint">${n.transfers?`${megabytes((n.sent_bytes||0)+(n.received_bytes||0))} MB · ارسال ${megabytes(n.sent_bytes)} MB · دریافت ${megabytes(n.received_bytes)} MB · ${number(n.partial_transfers)} انتقال ناقص`:'انتقال منتسب‌شده‌ای ثبت نشده؛ مصرف واقعی ممکن است نامعلوم باشد.'} فقط بدنهٔ HTTP اندازه‌گیری‌شده و منتسب به پروژه است، نه کل مصرف شبکه؛ جزئیات در تنظیمات مصرف.</p></div>`;
  const workflowBlock=`<div class="report-block"><h3>ترتیب گردش کار</h3>${(p.workflow||[]).map((w,i)=>`<div class="report-line"><b>${number(w.order||i+1)}. ${esc(w.title||w.name||w.key)}</b> · مسئول ${esc(w.owner||w.manager||'نامشخص')} · ${esc(statusLabel(w.status))}${w.description?`<p class="hint" dir="auto">${esc(w.description)}</p>`:''}</div>`).join('')||'<p class="hint">هنوز گردش کاری ثبت نشده است.</p>'}</div>`;
  const main=(report.artifacts||[]).find(a=>a.key==='main_deliverable');
  const department=p.metadata?.departmental;
  const departmentBlock=department?`<div class="report-block"><h3>واحدها، خروجی‌ها و بازبینی مدیران</h3><p class="hint">تحویل هر واحد تنها پس از بازبینی کیفیت، مدیر واحد و مدیران انجام می‌شود. نظر مدل، بررسی مستقل یا اثبات تحقق هدف نیست.</p>${(department.stages||[]).map(s=>{const art=(report.artifacts||[]).find(a=>a.artifact_id===(s.approved_artifact_id||s.artifact_id));return `<details class="department-report"><summary>${esc(s.name)} · ${esc(statusLabel(s.status))} · مدیر ${esc(s.manager)}</summary><p class="hint">تعیین مدیر: ${esc(s.manager_assignment)} · گزارش مدیر به ${esc(s.manager_reports_to)} · کنترل کیفیت ${esc((s.quality_reviewers||[s.quality_reviewer]).join('، '))} · بازبینی هیئت: ${s.board_review_assignment==='peer_fallback'?'همکار جایگزین':s.board_review_assignment==='manager'?'مدیر مستقل':s.board_review_assignment==='strategy_peer_reused'?'بازاستفاده از تأیید همکار راهبردی':'در انتظار'} · ${number(s.attempts)} تلاش · نویسنده ${esc(s.producer)}</p>${(s.reviews||[]).map(r=>`<p class="hint" dir="auto">${esc(r.lane)} · ${esc(r.reviewer)} · ${esc(r.verdict)}${r.simulated?' · آزمایشی':''}<br>${esc((r.required_changes||[]).join('؛ ')||(r.findings||[]).join('؛ '))}</p>`).join('')}<div class="report-text" dir="auto">${esc(art?.content||'هنوز خروجی ثبت نشده است.')}</div></details>`;}).join('')}</div>`:'';
  const intake=p.metadata?.ceo_intake, extracted=(report.artifacts||[]).find(a=>a.key==='founder_document')?.content;
  const planning=(report.usage?.records||[]).filter(u=>u.agent_id==='ceo'&&['plan','workspace_plan'].includes(u.kind));
  const planNote=planning.some(u=>u.status==='completed')?'برای برنامه‌ریزی مدیرعامل پاسخ ثبت شده است؛ این به معنی درستی یا فهم کامل سند نیست.':planning.length?'تلاش برنامه‌ریزی ثبت شده، ولی پاسخ موفق ثبت نشده است؛ هزینه یا وضعیت درخواست ممکن است نامشخص باشد.':report.usage?.records_truncated?'سوابق مصرف کوتاه شده‌اند؛ از این فهرست نمی‌توان شروع برنامه‌ریزی را مشخص کرد.':'در سوابق مصرف موجود، فراخوانی برنامه‌ریزی مدیرعامل ثبت نشده است؛ ثبت مصرف ممکن است ناقص باشد.';
  const study=report.founder_document_study, processing=p.metadata?.ceo_document_processing||{}, resume=report.document_resume;
  const phaseLabels={studying:'مطالعهٔ دسته‌ها',synthesizing:'ترکیب یادداشت‌های همهٔ دسته‌ها',ready_to_plan:'آمادهٔ برنامه‌ریزی',planning_call:'فراخوانی برنامه‌ریزی',planned:'برنامه ثبت شد',resume_requested:'ادامه درخواست شد'};
  const resumeReason=resume?.reason||'';
  const resumeHint=/readiness/i.test(resumeReason)?'پیش از ادامه، جزئیات آمادگی مدیرعامل را باز کنید و پس از بررسی، آزمون را صریحاً تکرار کنید.':/planning|staffing|agent work/i.test(resumeReason)?'برنامه‌ریزی یا کار اعضا قبلاً آغاز شده؛ برای جلوگیری از تکرار نامطمئن، این پروژه قابل ادامه از این مرحله نیست.':/running/i.test(resumeReason)?'کار یا آزمون هنوز در حال اجراست؛ پس از پایان، گزارش را تازه کنید.':resumeReason;
  const intakeBlock=intake?`<div class="report-block intake-report"><h3>سند مؤسس · استخراج و پردازش</h3><p class="hint">${number(intake.characters)} نویسهٔ استخراج‌شده. ${esc(pdfCoverage(intake))} ${Number.isInteger(intake.pages)?'PDF فقط از لایهٔ متن خوانده می‌شود؛ OCR داخلی ندارد. متن موجود نیز ممکن است ناقص، به‌هم‌ریخته یا فاقد تصویر و جدول باشد.':''}</p><p class="hint">${intake.initial_context_excerpt?'هدف اولیه هنوز فقط گزیدهٔ ابتدا و انتهاست؛ در اجرای جدید، دسته‌های کل متن استخراج‌شده جداگانه به مدل فرستاده می‌شوند.':'هدف اولیه متن استخراج‌شده است و در اجرای جدید بخش‌ها نیز جداگانه بررسی می‌شوند.'} نمایه‌سازی به معنی خواندن یا فهم سند توسط مدل نیست. پروژه‌های قدیمی ممکن است پیش از این سازوکار اجرا شده باشند. ${esc(planNote)}</p>${study?`<p class="hint" id="founder-study-progress">${esc(studyLabels[study.status]||study.status)} · ${number(study.cursor)} از ${number(study.total_chunks)} بخش نمایه‌شده با پاسخ غیرخالی و بدون قطعِ گزارش‌شده ثبت شده · ${number(study.batches)} دسته${processing.phase?' · '+esc(phaseLabels[processing.phase]||processing.phase):''}</p><progress aria-label="پوشش متن سند" max="${Math.max(1,Number(study.total_chunks)||0)}" value="${Number(study.cursor)||0}"></progress><p class="hint">پوشش فقط ارسال بخش‌های متن و ثبت پاسخ را نشان می‌دهد، نه درستی استخراج یا فهم. یادداشت‌ها در چند مرحله خلاصه می‌شوند و ممکن است جزئیات از دست برود. هر فراخوانی زمان و هزینه دارد؛ محدودیت فایل، مدل و بودجه همچنان برقرار است.</p>${study.last_error?`<p class="hint" dir="auto">${esc(study.last_error)}</p>`:''}${study.index_current===false?'<p class="hint">نسخهٔ نمایه تغییر کرده یا حذف شده است؛ این سابقه برای برنامه‌ریزی معتبر نیست.</p>':''}`:''}${processing.digest?`<details class="department-report"><summary>یادداشت ترکیبی ارسالی برای برنامه‌ریزی</summary><p class="hint">خلاصهٔ مدل از یادداشت‌هاست و جای متن کامل یا بازبینی انسانی را نمی‌گیرد.</p><div class="report-text" dir="auto">${esc(processing.digest)}</div></details>`:''}${typeof extracted==='string'?`<details class="department-report" id="full-extracted-details"><summary>مشاهدهٔ تمام متن استخراج‌شده · ${number(extracted.length)} نویسه</summary><p class="hint">متن استخراج‌شده را با فایل اصلی مقایسه کنید؛ تصاویر یا صفحات اسکن‌شده ممکن است غایب باشند.</p><div class="report-text" id="full-extracted-text" dir="auto"></div></details><button type="button" class="link-btn" id="download-extracted">دریافت متن کامل استخراج‌شده ←</button>`:'<p class="hint">متن استخراج‌شده در این گزارش موجود نیست.</p>'}${p.status==='cancelled'?'<p class="hint">پروژه لغو شده و مطالعهٔ سند آن دیگر قابل شروع نیست.</p>':`<form id="project-study-form" class="form-stack"><label>مشاهدهٔ یادداشت‌های سند توسط<select name="agent_id">${[...new Set(['ceo',...(p.team||[])])].map(id=>`<option value="${esc(id)}">${esc(state.agents.find(a=>a.agent_id===id)?.name||id)} · ${esc(id)}</option>`).join('')}</select></label><button type="submit" class="secondary-btn">بررسی پوشش و یادداشت‌ها</button></form>`}${resume?(resume.available?`<form id="resume-document-form" class="form-stack"><label class="inline-check"><input type="checkbox" name="use_current_budget"> استفاده از بودجهٔ پیش‌فرض فعلی پروژه به‌جای بودجهٔ ذخیره‌شده</label><label class="inline-check"><input type="checkbox" name="auto_retry"> اجازهٔ حداکثر ۲ تلاش مجدد خودکار برای خطاهای موقت همین نوبت</label><button type="submit" class="primary-btn">ادامهٔ سند و پروژهٔ ذخیره‌شده</button><p class="hint">هر نوبت بودجهٔ مستقل دارد. دسته‌های موفق دوباره ارسال نمی‌شوند؛ آخرین درخواست نامطمئن ممکن است قبلاً هزینه داشته باشد. تلاش مجدد فقط با انتخاب جداگانه فعال است؛ پرداخت و احراز هویت تکرار نمی‌شود، اما timeout ممکن است پس از پردازش رخ دهد و هزینهٔ تکراری را نمی‌توان کاملاً منتفی دانست.</p></form>`:`<p class="hint">${esc(resumeHint)}</p>${/readiness/i.test(resumeReason)?`<button type="button" class="link-btn" data-agent="${esc(report.ceo_current_readiness?.latest?.agent_id||'ceo')}">جزئیات و آزمون مجدد مدیرعامل ←</button>`:''}`):''}<button type="button" class="link-btn" id="refresh-document-report">تازه‌کردن گزارش ←</button></div>`:'';
  openDialog(`گزارش پروژه · ${p.name||p.goal.slice(0,30)}`,`<div class="report-block"><h3>وضعیت پروژه ${statusPill(p.status)}</h3><p class="hint">${esc(p.stop_reason||'در حال اجرا')} · ${number(report.usage?.tokens_in+report.usage?.tokens_out)} توکن<br>${esc(costSummary(report.usage))}</p><p class="hint">این اعداد فقط مصرف ثبت‌شدهٔ پروژه‌اند؛ صفر توکن یا هزینهٔ شناخته‌شده اثبات رایگان بودن تماس قبلی یا آزمون خارج از پروژه نیست.</p>${projectControlButtons(p)}</div>${intakeBlock}${staffingBlock}${readinessBlock}${workflowBlock}${departmentBlock}${membersBlock}${networkBlock}${managementBlock}${reflectionBlock}<div class="report-block"><h3>برنامه و وظایف</h3>${(report.tasks||[]).map(t=>`<div class="report-line"><b>${esc(t.title)}</b> · ${esc(t.assignee)} <span style="float:left">${statusPill(t.status)}</span></div>`).join('')||'<p class="hint">هنوز وظیفه‌ای ثبت نشده است.</p>'}</div><div class="report-block"><h3>معیارهای موفقیت و ارزیابی</h3>${evals.map(renderEvaluation).join('')||'<p class="hint">هنوز ارزیابی ثبت نشده است.</p>'}</div><div class="report-block"><h3>خروجی اصلی</h3><div class="report-text" dir="auto">${esc(main?.content||'هنوز خروجی ثبت نشده است.')}</div>${(main?.citations||[]).map(citationHtml).join('')}</div><div class="report-block"><h3>جمع‌بندی مدیرعامل</h3><div class="report-text" dir="auto">${esc(p.summary||'هنوز جمع‌بندی ثبت نشده است.')}</div></div>`);
  if(intake?.document_id&&$('#project-study-form'))$('#project-study-form').addEventListener('submit',async e=>{e.preventDefault();try{await createDocumentStudy(intake.document_id,e.currentTarget.elements.namedItem('agent_id').value,id);}catch(err){handleError(err);}});
  const full=$('#full-extracted-details');if(full)full.addEventListener('toggle',()=>{$('#full-extracted-text').textContent=full.open?extracted:'';});
  const download=$('#download-extracted');if(download)download.addEventListener('click',()=>{const url=URL.createObjectURL(new Blob([extracted],{type:'text/plain;charset=utf-8'})),link=document.createElement('a');link.href=url;link.download=(intake.filename||'founder-document')+'-extracted.txt';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
  const refresh=$('#refresh-document-report');if(refresh)refresh.addEventListener('click',()=>showReport(id).catch(handleError));
  const resumeForm=$('#resume-document-form');if(resumeForm)resumeForm.addEventListener('submit',async e=>{e.preventDefault();const useCurrent=!!resumeForm.elements.namedItem('use_current_budget').checked,autoRetry=!!resumeForm.elements.namedItem('auto_retry').checked;if(!confirm(`ادامهٔ همین پروژه با بودجهٔ یک نوبت جدید آغاز شود؟ ${useCurrent?'بودجهٔ فعلی تنظیمات جایگزین بودجهٔ ذخیره‌شده می‌شود. ':''}${autoRetry?'حداکثر ۲ تلاش مجدد خطای موقت مجاز است؛ هزینهٔ تکراری ناشی از timeout منتفی نیست. ':''}دسته‌های موفق تکرار نمی‌شوند؛ درخواست نامطمئن قبلی ممکن است هزینه داشته و تکرار شود.`))return;const button=$('button[type=submit]',resumeForm);button.disabled=true;try{await api(`/api/projects/${encodeURIComponent(id)}/resume-document`,{method:'POST',body:json(autoRetry?{use_current_budget:useCurrent,auto_retry:true}:{use_current_budget:useCurrent})});toast('ادامهٔ پروژه آغاز شد');await showReport(id);}catch(err){handleError(err);button.disabled=false;}});
}

/* Agent management */
async function loadAgents(){await loadAgentData();renderAgents();
  const org=await api('/api/organization');const byId=Object.fromEntries(state.agents.map(a=>[a.agent_id,a]));
  $('#organization-chart').innerHTML=Object.entries(org.departments||{}).map(([department,members])=>`<div class="org-group"><b>${esc(department)}</b>${members.map(m=>`<p>${esc(m.name)} · ${esc(m.role)} <span>← گزارش به ${esc(m.reports_to==='founder'?'مؤسس':(byId[m.reports_to]?.name||m.reports_to||'مؤسس'))}</span></p>`).join('')}</div>`).join('')||'<p class="hint">چارتی ثبت نشده است.</p>';
}
function renderAgents(){const q=$('#agent-search').value.trim().toLowerCase(), agents=state.agents.filter(a=>[a.name,a.role,a.agent_id,a.department].join(' ').toLowerCase().includes(q));
  $('#agent-count').textContent=`${number(agents.length)} عضو`;
  $('#agent-grid').innerHTML=agents.map(a=>{const usage=state.usage[a.agent_id]||{};const tokens=(usage.tokens_in||0)+(usage.tokens_out||0);
    return `<div class="agent-card"><div class="agent-card-head">${avatar(a.name,a.agent_id)}<div class="member-meta"><b>${esc(a.name)} ${a.is_ceo?'✦':''}</b><small>${esc(a.role)}</small></div><label class="switch" title="روشن یا خاموش"><input type="checkbox" data-toggle-agent="${esc(a.agent_id)}" ${a.status==='active'?'checked':''} aria-label="تغییر وضعیت ${esc(a.name)}"><span></span></label></div><p class="agent-description" dir="auto">${esc(a.mission||'')}</p><div class="agent-stats"><div><small>مدل</small><b dir="auto">${esc(a.model.provider==='inherit'?'مدل مشترک':a.model.model)}</b></div><div><small>توکن مصرفی</small><b>${number(tokens)}</b></div></div><div class="creativity"><div class="creativity-label"><span>میزان خلاقیت</span><b id="creativity-${esc(a.agent_id)}">${number(Math.round(a.creativity*100))}٪</b></div><input type="range" min="0" max="100" step="5" value="${Math.round(a.creativity*100)}" data-creativity="${esc(a.agent_id)}" aria-label="خلاقیت ${esc(a.name)}"></div><div class="agent-card-foot">${statusPill(a.status)}<button class="link-btn" data-agent-desk="${esc(a.agent_id)}">دانش و گفتگوی خصوصی</button><button class="link-btn" data-agent="${esc(a.agent_id)}">تنظیمات ←</button></div></div>`;
  }).join('')||empty('users','عضوی پیدا نشد','نام یا نقش دیگری جست‌وجو کنید.');
}
$('#agent-search').addEventListener('input',renderAgents);
function showCreateAgent(){openDialog('افزودن عضو به شرکت',`<form id="create-agent-form" class="dialog-form"><div class="form-row"><label>نام<input name="name" required placeholder="نام ایجنت"></label><label>نقش<input name="role" required placeholder="مثلاً مدیر فروش"></label></div><div class="form-row"><label>بخش<input name="department" value="General"></label><label>شناسه لاتین (اختیاری)<input name="agent_id" dir="ltr" placeholder="sales_lead"></label></div><label>ماموریت<textarea name="mission" rows="3" placeholder="این نقش مسئول چه چیزی است؟"></textarea></label><label>دستورالعمل تخصصی<textarea name="instruction" rows="3" placeholder="انتظارات و شیوه کار"></textarea><label>ورک‌فلوی این عضو (هر خط یک مرحله)<textarea name="workflow" rows="3" dir="auto" placeholder="۱. بررسی درخواست&#10;۲. جمع‌آوری شواهد&#10;۳. نوشتن خروجی"></textarea></label></label><div class="button-row"><button class="primary-btn" type="submit">ساخت عضو</button><button class="secondary-btn" type="button" data-close-dialog>انصراف</button></div></form>`);
  $('#create-agent-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f);b.disabled=true;try{const body=Object.fromEntries(new FormData(f)); if(!body.agent_id)delete body.agent_id;if(!body.instruction)delete body.instruction;body.workflow=(body.workflow||'').split('\n').map(x=>x.trim()).filter(Boolean);await api('/api/agents',{method:'POST',body:json(body)});closeDialog();toast('عضو جدید به تیم اضافه شد');await loadAgents();}catch(err){handleError(err);}finally{b.disabled=false;}});
}
const readinessLabels={not_assessed:'هنوز ارزیابی نشده',passed:'حد آستانه را گذرانده',failed:'آستانه را نگذرانده',error:'خطای آزمون',interrupted:'آزمون ناتمام',deferred:'بودجه برای آزمون کافی نبود',running:'در حال آزمون',stale:'نیازمند آزمون مجدد پس از تغییر',inactive:'عضو غیرفعال'};
function arenaFundingHint(code){
  const details={paid_credits_required:'اعتبار Router به‌تنهایی برای مدل مستقیم کافی نیست.',out_of_credits:'ارائه‌دهنده اعتبار واجد شرایطی برای این درخواست گزارش نکرده است.',insufficient_credits_for_request:'اعتبار آزاد ممکن است برای این درخواست کافی نباشد یا در درخواست دیگری رزرو شده باشد.',insufficient_credits:'ارائه‌دهنده اعتبار واجد شرایطی برای این درخواست گزارش نکرده است.'};
  const detail=Object.prototype.hasOwnProperty.call(details,code)?details[code]:'';
  return `HTTP 402 برای تنظیم Arena: ${detail||'رد مالی درخواست؛ کد دقیق در پاسخ قابل تشخیص نبود.'} دریافت فهرست مدل جدا از اجرای مدل است. در صورتحساب و مصرف Workspace، اعتبار مجاز مدل انتخابی را بررسی کنید؛ مدل‌های مستقیم به اعتبار پرداختی یا تبلیغاتی all-models نیاز دارند. تا رفع مشکل تکرار نکنید.${detail?' کد: '+code:''}`;
}
function readinessDiagnostic(r){
  const stages={starting:'آغاز آزمون',resource_wait:'انتظار ظرفیت منابع',source_retrieval:'بازیابی منابع آزمون',answer_model:'پاسخ مدل به سناریوها',review_model:'داوری پاسخ‌های آزمون'};
  const parts=[];
  if(stages[r.stage])parts.push('مرحله: '+stages[r.stage]+(r.stage_question_id?' · '+r.stage_question_id:'')+'.');
  if(Number.isFinite(r.stage_timeout_seconds)&&r.failure_kind==='timeout')parts.push(`مهلت این مرحله ${number(Math.ceil(r.stage_timeout_seconds))} ثانیه بود (${r.deadline_kind==='budget'?'محدود به زمان باقی‌ماندهٔ کل':r.deadline_kind==='hard_limit'?'سقف ایمنی مرحله':'مهلت فراخوانی مدل'}).`);
  if(Number.isFinite(r.stage_output_tokens))parts.push(`سقف خروجی ارسالی این مرحله ${number(r.stage_output_tokens)} توکن بود${r.stage_output_limit_kind==='budget'?'؛ بودجهٔ باقی‌مانده آن را کمتر کرد':''}.`);
  if(Number.isFinite(r.stage_response_tokens_out))parts.push(`مصرف خروجی گزارش‌شده یا تخمینی: ${number(r.stage_response_tokens_out)} توکن${r.stage_response_estimated?' (تخمینی)':''}؛ متن قابل‌مشاهده ${number(r.stage_response_text_chars||0)} نویسه.`);
  if(r.failure_kind==='output_truncated'||/Readiness model output was truncated/i.test(r.reason||'')){
    parts.push('ارائه‌دهنده پایان خروجی را به‌علت طول گزارش کرده است؛ پاسخ ناقص پذیرفته نشد. سقف خروجی و بودجه را بررسی و پس از ذخیره با تأیید خود آزمون مجدد را اجرا کنید. افزایش سقف ممکن است هزینه داشته باشد و موفقیت را تضمین نمی‌کند.');
    if(!Number.isFinite(r.stage_output_tokens))parts.push('این گزارش قدیمی است و سقف خروجی ارسالی در آن ثبت نشده بود.');
  }
  const timeout=r.failure_kind==='timeout'||/timed out|ReadTimeout|ConnectTimeout/i.test(r.reason||'');
  if(timeout){
    if(r.stage==='source_retrieval')parts.push('تماس مدلِ آزمون هنوز آغاز نشده بود؛ فعالیت embedding ممکن است ادامه یابد.');
    else if(['answer_model','review_model'].includes(r.stage))parts.push('این مرحله شامل انتظار ظرفیت هم هست؛ ممکن است درخواست به مدل رسیده و هزینه داشته باشد.');
    else parts.push('در گزارش قدیمی مرحله مشخص نشده است؛ این پیام به‌تنهایی خرابی اتصال یا PDF را ثابت نمی‌کند.');
    parts.push('پیش از آزمون مجدد، تنظیمات و اتصال مدل و بودجهٔ زمان را بررسی کنید. تکرار خودکار انجام نمی‌شود.');
  }
  if(r.provider==='arena'&&/HTTP 402/.test(r.reason||''))parts.push(arenaFundingHint(r.provider_error_code));
  return parts.length?`<p class="hint readiness-diagnostic">${esc(parts.join(' '))}</p>`:'';
}
function renderReadiness(id,readinessState,history){
  readinessState=readinessState||{status:'not_assessed'};history=history||[];
  const records=history.slice(0,10).map((r,index)=>`<details class="department-report" ${index===0?'open':''}><summary>${esc(readinessLabels[r.status]||r.status)} · ${r.score===null||r.score===undefined?'امتیاز ثبت نشده':number(r.score)+' از ۱۰'} · آستانهٔ کل و سؤال اول ${number(r.threshold)} · حداقل هر سؤال ${number(r.minimum_question_score)}${r.simulated?' · آزمایشی':''}</summary><p class="hint" dir="auto">${esc(r.role||'')} · ${esc(r.provider||'')} / ${esc(r.model||'')} · داور ${esc(r.review_provider||'')} / ${esc(r.review_model||'')}<br>${esc(r.reason||'')}</p>${readinessDiagnostic(r)}${(r.questions||[]).map(q=>`<div class="report-line"><b dir="auto">${esc(q.id)} · ${esc(q.question)}</b><div class="report-text" dir="auto">${esc(q.answer||'پاسخی ثبت نشده')}</div><p class="hint" dir="auto">منابع پاسخ: ${esc((q.source_ids||[]).join('، ')||'هیچ')} · امتیاز: ${q.score===undefined?'ثبت نشده':number(q.score)+' از ۱۰'}<br>${esc(q.reason||'')} ${q.evidence_quote?' · نقل‌قول: '+esc(q.evidence_quote):''}</p></div>`).join('')}<p class="hint">منابعی که به آزمون داده شد:</p>${(r.sources||[]).map(s=>`<p class="hint" dir="auto">${esc(s.id)} · ${esc(s.title)} · ${esc(s.scope)} · ${esc(s.chunk_id)}${s.page?` · صفحه ${number(s.page)}`:''}<br>${esc(s.snippet||'')}</p>`).join('')||'<p class="hint">منبع قابل بازیابی یافت نشد؛ نداشتن منبع اثبات تخصص نیست.</p>'}</details>`).join('');
  return `<div class="dialog-section readiness-section"><h3>آزمون آمادگی تخصصی</h3><p class="hint">${esc(readinessLabels[readinessState.status]||readinessState.status)}. پیش از کار، آزمون اولیه یا آزمون منقضی‌شدهٔ قبلاً موفق ممکن است خودکار اجرا شود. پس از خطا، رد، قطع یا آزمون ناتمامی که مرحلهٔ مدل آن شروع شده، حتی با تغییر تنظیمات، تلاش مجدد فقط با تأیید شماست. پاسخ و داوری با مدل انجام می‌شود؛ داور مستقل نیست و قبولی تضمین تخصص یا صحت نیست. تغییر نقش، مدل، دستورالعمل، روش کار یا منبع آزمون می‌تواند آن را منقضی کند.</p>${records||'<p class="hint">هنوز آزمونی ثبت نشده است؛ هنگام اولین کار به‌صورت خودکار انجام می‌شود.</p>'}<label class="retry-timeout">مهلت هر فراخوانی فقط برای آزمون مجدد<select data-readiness-timeout><option value="">پیش‌فرض سرور</option><option value="90">۹۰ ثانیه</option><option value="180">۱۸۰ ثانیه</option><option value="300">۳۰۰ ثانیه</option></select></label><label class="inline-check"><input type="checkbox" data-readiness-split> آزمون جداگانهٔ هر سؤال و داوری آن (برای خروجی ناقص؛ حداکثر ۶ فراخوانی به‌جای ۲)</label><button type="button" class="secondary-btn" data-readiness-retry="${esc(id)}">اجرای آزمون مجدد</button><p class="hint">فقط با تأیید شما: آزمون معمول حداکثر ۲ و آزمون جداگانه حداکثر ۶ فراخوانی مدل و احتمال هزینه دارد. همان سه سؤال، منابع، آستانه و اعتبارسنجی برقرارند؛ موفقیت تضمین نیست. بودجهٔ کل توکن آزمون مستقیم ${state.config?.direct_budget_tokens?.readiness!=null?number(state.config.direct_budget_tokens.readiness)+' توکن':'طبق تنظیم سرور'} است و از بخش «مصرف و محدودیت‌ها» قابل تغییر است. زمان کل از سقف سرور (${state.config?.budgets?.max_seconds!=null?number(state.config.budgets.max_seconds)+' ثانیه':'مقدار تنظیم‌شده'}) بالاتر نمی‌رود؛ برای پروژه‌ها بودجهٔ خود پروژه محدودیت جداگانه دارد. آزمون ناموفق یا ناتمام اجازهٔ کار نمی‌دهد.</p></div>`;
}
const practiceTitles={separate_evidence:'تفکیک شواهد و فرض‌ها',verify_calculations:'بررسی محاسبات',address_feedback:'پاسخ دقیق به بازخورد',state_acceptance:'معیارهای پذیرش',record_uncertainty:'ثبت ابهام',name_owner:'تعیین مسئول اقدام',check_revision:'مقایسهٔ اصلاحات',flag_risks:'اعلام ریسک'};
function practiceChangeText(c){return `${c.action==='remove'?'حذف':'افزودن'}: ${practiceTitles[c.strategy_id]||c.strategy_id} · شاهد ${c.evidence_message_id}${c.rationale?' · دلیل: '+c.rationale:''}`;}
function renderEvolution(id,agent,records,attempts){
  const latest=records.find(r=>r.status==='applied')?.evolution_id;
  const practices=(agent.learning_strategies||[]).map(x=>practiceTitles[x]||x).join('، ')||'هنوز روشی انتخاب نشده است';
  const history=records.slice(0,10).map(r=>{const changes=(r.strategy_changes||[]).map(practiceChangeText).join('؛ ');
    const reversible=r.evolution_id===latest&&Array.isArray(r.before_state?.learning_strategies)&&Array.isArray(r.after_state?.learning_strategies);
    return `<div class="stack-item"><div class="row-between"><b>نسخه ${number(r.from_version)} ← ${number(r.to_version)} ${r.simulated?'· آزمایشی':''}</b><span class="tag">${r.status==='rolled_back'?'بازگردانده شد':'اعمال‌شده'}</span></div><p>${r.mechanism==='ceo_review'?'تغییر توسط مدیرعامل':'بازنگری خود عضو'} · عامل: ${esc(r.actor_id||id)}</p><p dir="auto">${esc(changes||'رکورد قدیمی؛ بازگشت خودکار امن در دسترس نیست.')}</p><p class="hint" dir="auto">${esc(r.project_id||'')} · ${esc(r.provider||'')} · ${esc(r.model||'')} · ${(r.evidence_message_ids||[]).map(esc).join('، ')}</p>${reversible?`<button type="button" class="secondary-btn" data-rollback-agent="${esc(id)}" data-rollback-id="${esc(r.evolution_id)}">بازگردانی آخرین تغییر</button>`:''}</div>`;
  }).join('')||'<p class="hint">هنوز تغییری ثبت نشده است.</p>';
  const recent=(attempts||[]).slice(0,5).map(x=>`<p class="hint" dir="auto">${esc(x.project_id)} · ${esc(x.status)} ${esc(x.reason||'')}</p>`).join('');
  return `<div class="dialog-section"><h3>بازنگری و تاریخچهٔ عضو</h3><p class="hint">روش‌های فعال: ${esc(practices)}. انتخاب روش تضمین بهبود نیست؛ بودجه و مشارکت هر پروژه محدودند.</p>${history}<p class="hint">تلاش‌های اخیر:</p>${recent||'<p class="hint">تلاشی ثبت نشده است.</p>'}</div>`;
}
async function loadProviderPresets(){if(!state.providers.length)state.providers=(await api('/api/model/presets')).providers||[];return state.providers;}
function providerOptions(current,inherit=false){const options=[...(inherit?[['inherit','مدل مشترک']]:[]),...state.providers.map(p=>[p.id,p.label])];if(current&&!options.some(x=>x[0]===current))options.push([current,current]);return options;}
function modelKeyRequirement(provider){const preset=state.providers.find(p=>p.id===provider);if(!preset)return{needsKey:true,label:''};const local=preset.needs_key==='no';return{needsKey:!local,label:preset.hint||(local?'این مدل روی همین کامپیوتر اجرا می‌شود؛ کلید API لازم نیست.':'کلید API این سرویس لازم است.')};}
function renderModelKeyHint(provider){const box=$('#model-key-hint');if(!box)return;const req=modelKeyRequirement(provider);const field=$('#model-key-field'),input=$('#model-form').elements.namedItem('api_key'),clear=$('#model-clear-key-label');
  box.innerHTML=`<div class="info-banner ${req.needsKey?'':'warning-hit'}">${svg(req.needsKey?'alert':'check')}<span><b>${req.needsKey?'کلید API لازم است':'کلید API لازم نیست'}</b> — ${esc(req.label)}</span></div>`;
  if(input){input.disabled=!req.needsKey;input.placeholder=req.needsKey?'کلید API همین ارائه‌دهنده':'برای مدل لوکال لازم نیست';if(!req.needsKey)input.value='';}
  if(field)field.classList.toggle('model-key-optional',!req.needsKey);
  if(clear&&clear.querySelector('input'))clear.querySelector('input').disabled=!req.needsKey;
}
function applyProviderPreset(form,provider){const preset=state.providers.find(p=>p.id===provider);if(!preset)return;form.elements.namedItem('base_url').value=preset.base_url||'';form.elements.namedItem('model').value=preset.model_hint||'';renderModelKeyHint(provider);}
async function detectLocalModels(button,target,providerSelect){if(button){button.disabled=true;}const el=$(target);if(el)el.innerHTML='<p class="hint">در حال جست‌وجوی سرور مدل روی همین کامپیوتر...</p>';
  try{const data=await api('/api/model/local');if(!data.found){if(el)el.innerHTML=`<div class="info-banner warning">${svg('alert')}<span><b>سرور مدل لوکال روی این کامپیوتر پیدا نشد.</b> اگر Ollama را نصب نکرده‌اید لازم نیست ادامه دهید؛ از راه «کلید API» استفاده کنید. اگر نصب دارید، مطمئن شوید اجرا شده است.<br>نصب: <span dir="ltr">ollama.com/download</span> — سپس در ترمینال: <span dir="ltr">ollama pull llama3.1:8b</span><br>اگر روی سرور دیگری است، آدرسش را دستی در «آدرس پایه» وارد کنید.</span></div>`;return;}
    const rows=data.servers.map(s=>`<div class="stack-item"><b>${esc(s.label)}</b><p dir="ltr">${esc(s.base_url)}</p><p>${number(s.model_count)} مدل نصب‌شده${s.models?.length?': ':''}<span dir="ltr">${esc((s.models||[]).slice(0,8).join('، '))}</span></p><button class="secondary-btn" type="button" data-use-local="${esc(s.base_url)}" data-local-provider="${esc(s.provider)}" data-local-model="${esc((s.models||[])[0]||'')}">استفاده از این سرور</button></div>`).join('');
    if(el)el.innerHTML=`<div class="info-banner">${svg('check')}<span><b>${data.servers.length} سرور مدل لوکال پیدا شد.</b> بدون کلید API و بدون اینترنت.</span></div>${rows}`;
  }catch(err){if(el)el.textContent=err.message;handleError(err);}finally{if(button)button.disabled=false;}}
document.addEventListener('click',e=>{const pick=e.target.closest('[data-use-local]');if(!pick)return;const form=$('#model-form');form.elements.namedItem('provider').value=pick.dataset.localProvider;form.elements.namedItem('base_url').value=pick.dataset.useLocal;if(pick.dataset.localModel)form.elements.namedItem('model').value=pick.dataset.localModel;renderModelKeyHint(pick.dataset.localProvider);const status=$('#model-local-status');if(status)status.innerHTML=`<div class="info-banner">${svg('check')}<span>سرور لوکال انتخاب شد. مرحلهٔ ۴ را بزنید و مدل را از فهرست انتخاب کنید.</span></div>`;if(typeof toast==='function')toast('سرور لوکال انتخاب شد');});
function discoveryErrorMessage(error){
  const text=String(error?.message||''), legacyHttp=text.match(/Model list returned HTTP (\d{3})/);
  let code=error?.code||'', upstream=error?.upstreamStatus;
  // Support the previous API's string-only errors as well.
  if(!code && legacyHttp){code='upstream_http';upstream=Number(legacyHttp[1]);}
  if(!code && text.includes('simulator'))code='simulator';
  if(!code && text.includes('timed out'))code='timeout';
  if(!code && text.includes('connection failed'))code='connection_error';
  let message='';
  if(code==='upstream_http' && Number.isInteger(upstream) && upstream>=100 && upstream<=599){
    const advice=upstream===401?'کلید API پذیرفته نشد؛ کلید API همان حساب و دامنه را بررسی کنید، نه توکن ورود مدیر.'
      :upstream===403?'دسترسی رد شد؛ مجوز حساب، دامنه و محدودیت شبکه را بررسی کنید.'
      :upstream===404?'نشانی فهرست پیدا نشد؛ آدرس پایه را بدون /models یا /chat/completions وارد کنید.'
      :upstream===429?'محدودیت درخواست فعال است؛ کمی بعد دوباره تلاش کنید.'
      :upstream>=300&&upstream<400?'هدایت برای محافظت از کلید دنبال نشد؛ آدرس پایهٔ دقیق همان حساب را وارد کنید.'
      :upstream>=500?'مقصد یا واسط خطای سرور داد؛ شبکه و وضعیت سرویس را بررسی و دوباره تلاش کنید.'
      :'درخواست فهرست پذیرفته نشد؛ آدرس و دسترسی حساب را بررسی کنید.';
    message=`HTTP ${upstream} از مقصد یا واسط دریافت شد. ${advice}`;
  }else if(code==='simulator')message='مدل آزمایشی فهرست واقعی ندارد؛ ارائه‌دهندهٔ واقعی را انتخاب کنید.';
  else if(code==='timeout')message=(error?.phase==='connect'?'زمان اتصال تمام شد.':error?.phase==='read'?'زمان انتظار پاسخ تمام شد.':error?.phase==='write'?'زمان ارسال درخواست تمام شد.':error?.phase==='pool'?'زمان انتظار برای اتصال آزاد تمام شد.':error?.phase==='overall'?'مهلت کلی درخواست تمام شد.':'زمان انتظار دریافت فهرست تمام شد.')+' از بخش «بررسی اتصال بدون کلید» مسیر مستقیم یا پراکسی محلی را امتحان کنید.';
  else if(code==='dns_error')message='نام دامنه پیدا نشد؛ آدرس، DNS و اتصال اینترنت را بررسی کنید.';
  else if(code==='tls_error')message='اتصال امن TLS برقرار نشد؛ ساعت سیستم، گواهی‌ها و پراکسی مورداعتماد را بررسی کنید.';
  else if(code==='proxy_error')message='ارتباط با پراکسی برقرار نشد؛ تنظیمات شبکه و پراکسی سیستم را بررسی کنید.';
  else if(code==='connection_error')message='راوینکا نتوانست به مقصد متصل شود؛ آدرس، اینترنت، VPN یا پراکسی را بررسی کنید.';
  else if(code==='response_too_large')message='فهرست دریافتی از سقف امن ۴ مگابایت بزرگ‌تر بود.';
  else if(code==='invalid_response')message='مقصد فهرست سازگار برنگرداند؛ آدرس پایه و رابط API این حساب را بررسی کنید.';
  else if(text.includes('not bound')||text.includes('credential is missing'))message='کلید ذخیره‌شده برای این مقصد در دسترس نیست؛ کلید این ارائه‌دهنده را دوباره وارد کنید.';
  else if(text.includes('model API key must'))message='کلید API نامعتبر است؛ فقط کلید یک‌خطی و بدون فاصلهٔ داخلی را وارد کنید.';
  else if(text.includes('requires an API key'))message='برای این ارائه‌دهنده کلید API را وارد کنید.';
  else if(text.includes('Set a model base URL')||text.includes('Model base URL must'))message='آدرس پایهٔ معتبر بدون رمز، پرس‌وجو یا قطعه وارد کنید.';
  else if(text.includes('Model network route must'))message='آدرس پراکسی باید محلی، دارای پورت و بدون نام کاربری یا رمز باشد؛ نمونه: http://127.0.0.1:7890.';
  else if(text.includes('Enable founder authentication'))message='برای دریافت فهرست، ورود مدیر باید فعال باشد.';
  else if(!error?.status)message='مرورگر به برنامه متصل نشد؛ پنجرهٔ راوینکا و اتصال محلی را بررسی کنید.';
  else message='دریافت فهرست ناموفق بود؛ آدرس، کلید و اتصال را بررسی کنید.';
  const known=['upstream_http','simulator','timeout','dns_error','tls_error','proxy_error','connection_error','response_too_large','invalid_response'];
  if(known.includes(code))message+=` شناسهٔ خطا: ${code}${code==='upstream_http'&&Number.isInteger(upstream)?'/'+upstream:code==='timeout'&&['connect','read','write','pool','overall'].includes(error?.phase)?'/'+error.phase:''}.`;
  if(error?.status===502)message+=' کد 502 در کنسول مرورگر پاسخ محلی راوینکاست و به‌تنهایی کد سرویس نیست.';
  return message+' اگر کمک خواستید، فقط دامنه و شناسهٔ خطا را بفرستید؛ کلید را نفرستید.';
}
function modelNetworkFields(agent=false){
  return `<details class="model-network"><summary>بررسی اتصال بدون کلید و تنظیم پراکسی</summary>
    <p class="hint">این بررسی به نشانی همین فرم، بدون کلید API یا نام مدل درخواست می‌فرستد. دریافت هر پاسخ HTTP فقط مسیر را نشان می‌دهد، نه اعتبار کلید یا دسترسی مدل.</p>
    <label>مسیر اتصال مدل<select name="network_mode">${agent?'<option value="inherit">استفاده از مسیر مشترک</option>':''}<option value="auto">خودکار · محیط و پراکسی دستی سیستم، نه PAC</option><option value="direct">مستقیم · بدون پراکسی برنامه</option><option value="proxy">پراکسی محلی HTTP یا SOCKS5</option></select></label>
    <label data-network-proxy-wrap hidden>آدرس پراکسی محلی<input name="network_proxy" dir="ltr" autocomplete="off" placeholder="http://127.0.0.1:7890 یا socks5://127.0.0.1:10808"></label>
    <p class="hint">پورت‌های بالا فقط نمونه‌اند؛ پورت واقعی را از برنامهٔ VPN یا پراکسی خود بردارید. فقط پراکسی محلی بدون نام کاربری و رمز پشتیبانی می‌شود. به پراکسی انتخاب‌شده اعتماد کنید. این مسیر برای دریافت فهرست و، پس از ذخیره، برای فراخوانی مدل به کار می‌رود.</p>
    <div class="button-row"><button type="button" class="secondary-btn" data-network-check>بررسی مرحله‌ای بدون کلید</button><button type="button" class="secondary-btn" data-browser-check>باز کردن همین API در مرورگر</button></div>
    <p class="hint">بازکردن API در مرورگر ممکن است کوکی‌های همان سایت را ارسال کند. محتوای صفحه یا تصویر آن را نفرستید؛ فقط بگویید صفحه باز می‌شود یا خطا می‌دهد.</p>
    <div class="hint network-status" data-network-status role="status" aria-live="polite">ابتدا ارائه‌دهنده و آدرس پایه را انتخاب کنید.</div>
    <div data-network-report-wrap hidden><label>گزارش قابل ارسال بدون کلید، نشانی یا متن پاسخ<textarea data-network-report readonly rows="7" dir="ltr"></textarea></label><button type="button" class="secondary-btn" data-network-copy>کپی گزارش</button><p class="hint" data-network-copy-status>در صورت نیاز این گزارش را انتخاب و کپی کنید.</p></div></details>`;
}
function selectedModelNetworkRoute(form){
  const mode=form.elements.namedItem('network_mode').value;
  return mode==='proxy'?form.elements.namedItem('network_proxy').value.trim():mode;
}
function safeNetworkReport(result,mode,source){
  const d=result?.diagnostics||{},dns=d.dns_probe||{},w=d.windows_proxy||{};
  const one=(value,choices)=>choices.includes(value)?value:'unknown';
  const status=value=>one(value,['ok','timeout','error','not_used','not_reached','not_required','forward_proxy','in_progress']);
  const httpStatus=value=>Number.isInteger(value)&&value>=100&&value<=599?value:null;
  return {version:1,source:one(source,['keyless_check','model_discovery']),route:one(mode,['auto','direct','proxy','inherit']),
    code:one(result?.code,['http_response','timeout','dns_error','tls_error','proxy_error','connection_error']),
    phase:one(result?.phase,['connect','read','write','pool','overall']),http_status:httpStatus(result?.upstream_status),
    diagnostics:{peer:one(d.peer,['destination','proxy']),dns_probe:{scope:one(dns.scope,['destination','proxy']),
      result:one(dns.result,['ok','timeout','error','ip_literal','not_observed']),
      families:Array.isArray(dns.families)?dns.families.filter(x=>x==='ipv4'||x==='ipv6'):[]},
      tcp:status(d.tcp),proxy:status(d.proxy),proxy_http_status:httpStatus(d.proxy_http_status),tls:status(d.tls),
      http:one(d.http,['response','timeout','error','not_reached','in_progress']),http_status:httpStatus(d.http_status),
      http_body:one(d.http_body,['ok','timeout','error','in_progress','not_observed']),
      failure_reason:one(d.failure_reason,['dns_failed','dns_temporary','certificate_not_yet_valid','certificate_expired',
        'certificate_hostname_mismatch','certificate_untrusted','certificate_invalid','tls_failure','connection_refused',
        'network_unreachable','host_unreachable','connection_denied','connection_reset','multiple_errors']),
      elapsed_ms:Number.isInteger(d.elapsed_ms)&&d.elapsed_ms>=0&&d.elapsed_ms<=3600000?d.elapsed_ms:null,
      trace_observed:d.trace_observed===true,
      windows_proxy:{platform:one(w.platform,['windows','other']),available:w.available===true,
        auto_detect:w.available===true&&typeof w.auto_detect==='boolean'?w.auto_detect:null,
        pac_configured:w.available===true&&typeof w.pac_configured==='boolean'?w.pac_configured:null,
        manual_proxy:w.available===true&&typeof w.manual_proxy==='boolean'?w.manual_proxy:null}}};
}
function networkReportText(report){
  const d=report.diagnostics,dns=d.dns_probe;
  const state={ok:'موفق',timeout:'مهلت تمام شد',error:'ناموفق',unknown:'نامشخص',not_reached:'به این مرحله نرسید',not_used:'استفاده نشد',not_required:'برای HTTP لازم نیست',forward_proxy:'پراکسی HTTP واسط',in_progress:'ناتمام',not_observed:'خوانده نشد'};
  const routes={auto:'خودکار',direct:'مستقیم',proxy:'پراکسی محلی',inherit:'مسیر مشترک',unknown:'نامشخص'};
  const peer=d.peer==='destination'?'همان مقصد انتخاب‌شده؛ VPN یا واسط شفاف همچنان ممکن است':d.peer==='proxy'?'پراکسی':'نامشخص';
  const resolution=dns.result==='ip_literal'?'آدرس عددی بود و DNS لازم نبود':dns.result==='not_observed'||dns.result==='unknown'?'بررسی نشد':`${state[dns.result]||'نامشخص'}${dns.families.length?' ('+dns.families.join(', ')+')':''}`;
  const httpStatus=report.http_status||d.http_status;
  let text=`گزارش ${report.source==='model_discovery'?'درخواست واقعی فهرست':'بررسی بدون کلید'} · مسیر انتخاب‌شده: ${routes[report.route]}.`;
  if(report.code!=='http_response')text+=` شناسه: ${report.code}${report.phase!=='unknown'?'/'+report.phase:''}.`;
  if(d.elapsed_ms!==null)text+=` مدت تقریبی: ${(d.elapsed_ms/1000).toFixed(1)} ثانیه.`;
  text+=`\nنخستین نقطهٔ اتصال برنامه: ${peer}.\nDNS مستقلِ ${dns.scope==='proxy'?'پراکسی':dns.scope==='destination'?'مقصد':'مسیر'}: ${resolution}. این آزمایش پس از درخواست است و لزوماً نتیجهٔ لحظهٔ خطا نیست.\nمرحلهٔ اتصال (DNS و TCP): ${state[d.tcp]||'نامشخص'} · پراکسی/تونل: ${state[d.proxy]||'نامشخص'}${d.proxy_http_status?' (HTTP '+d.proxy_http_status+')':''} · TLS مقصد: ${state[d.tls]||'نامشخص'}.\nHTTP: ${httpStatus?'پاسخ HTTP '+httpStatus+' از مقصد یا واسط':state[d.http]||'نامشخص'}.`;
  if(d.http_body==='timeout'||d.http_body==='error')text+=` بدنهٔ پاسخ: ${state[d.http_body]}.`;
  const reason={dns_failed:'خطای سیستم به شکست حل نام اشاره دارد؛ نشانی و DNS همان نقطهٔ اتصال را بررسی کنید.',dns_temporary:'خطای موقتی حل نام از سیستم دریافت شد؛ DNS و شبکه را بررسی کنید.',
    certificate_not_yet_valid:'گواهی هنوز معتبر نیست؛ ساعت سیستم و گواهی را بررسی کنید.',certificate_expired:'گواهی منقضی شده است؛ ساعت سیستم و گواهی را بررسی کنید.',
    certificate_hostname_mismatch:'نام گواهی با میزبان TLS مطابقت ندارد؛ نشانی و پراکسی را بررسی کنید.',certificate_untrusted:'گواهی برای برنامه قابل اعتماد نیست؛ گواهی، CA و پراکسی مورداعتماد را بررسی کنید. تأیید TLS را خاموش نکنید.',
    certificate_invalid:'اعتبارسنجی گواهی شکست خورد؛ ساعت، گواهی و پراکسی را بررسی کنید.',tls_failure:'برقراری TLS در مسیر شکست خورد؛ ساعت، گواهی و پراکسی را بررسی کنید.',
    connection_refused:'سیستم گزارش داد اتصال به نخستین نقطه رد شده است؛ نشانی و پورت آن را بررسی کنید. برای پراکسی محلی، از روشن بودن VPN/پراکسی مطمئن شوید.',
    network_unreachable:'سیستم شبکهٔ مقصد نخستین اتصال را در دسترس گزارش نکرد.',host_unreachable:'سیستم میزبان نخستین اتصال را در دسترس گزارش نکرد.',
    connection_denied:'سیستم اجازهٔ برقراری اتصال را نداد؛ مجوزها و سیاست شبکه را بررسی کنید.',connection_reset:'اتصال توسط یکی از طرف‌ها قطع شد؛ علت قطع مشخص نیست.',
    multiple_errors:'تلاش‌های اتصال خطاهای متفاوتی داشتند؛ یک علت واحد از این گزارش مشخص نیست.'};
  if(reason[d.failure_reason])text+='\n'+reason[d.failure_reason];
  else if(d.tcp==='timeout'&&dns.result==='ip_literal')text+='\nآدرس نخستین نقطه عددی است؛ TCP به آن در مهلت برقرار نشد.';
  else if(d.tcp==='timeout')text+='\nمهلت همان مرحله‌ای تمام شد که هم DNS و هم TCP را شامل می‌شود؛ از این گزارش به‌تنهایی نمی‌توان آن دو را قطعی جدا کرد.';
  else if(d.proxy==='timeout')text+='\nاتصال اولیه برقرار شد ولی مرحلهٔ پراکسی/تونل کامل نشد؛ تنظیمات و پورت پراکسی را بررسی کنید.';
  else if(d.tls==='timeout')text+='\nاتصال اولیه برقرار شد ولی دست‌دهی TLS مقصد در مهلت کامل نشد.';
  else if(d.http==='timeout')text+='\nپیش از دریافت هدر HTTP، مهلت ارسال یا انتظار پاسخ تمام شد.';
  if(d.proxy_http_status===407)text+='\nپراکسی برای تونل احراز هویت خواسته است؛ گزینهٔ پراکسی دستی برنامه فقط پراکسی محلیِ بدون رمز را می‌پذیرد.';
  if(d.windows_proxy.platform==='windows'){
    const w=d.windows_proxy;
    text+=w.available?`\nتنظیمات ویندوز: پراکسی دستی ${w.manual_proxy?'ثبت‌شده':'ثبت‌نشده'}، آدرس PAC ${w.pac_configured?'ثبت‌شده':'ثبت‌نشده'}، تشخیص خودکار ${w.auto_detect?'فعال':'غیرفعال'}.`: `\nخواندن تنظیمات پراکسی ویندوز ممکن نبود.`;
    if(w.pac_configured||w.auto_detect)text+=' حالت خودکار راوینکا PAC/WPAD را اجرا نمی‌کند؛ مرورگر ممکن است مسیر دیگری داشته باشد، اما این به‌تنهایی علت خطا را ثابت نمی‌کند.';
  }
  if(!d.trace_observed)text+='\nجزئیات مراحل از انتقال دریافت نشد؛ علت دقیق نامشخص است.';
  if(httpStatus)text+='\nدریافت پاسخ HTTP اعتبار کلید یا مدل را تأیید نمی‌کند؛ 401 در بررسی بدون کلید می‌تواند طبیعی باشد.';
  else text+='\nمرحلهٔ گزارش‌شده لزوماً مشخص نمی‌کند فایروال، VPN، DNS یا سرویس کدام مقصر است.';
  return text;
}
function setupModelNetwork(form,agentId){
  const mode=form.elements.namedItem('network_mode'),proxy=form.elements.namedItem('network_proxy');
  const wrap=$('[data-network-proxy-wrap]',form),status=$('[data-network-status]',form),button=$('[data-network-check]',form);
  const provider=form.elements.namedItem('provider'),url=form.elements.namedItem('base_url');
  const reportWrap=$('[data-network-report-wrap]',form),reportBox=$('[data-network-report]',form),copyStatus=$('[data-network-copy-status]',form);
  let version=0;
  function invalidate(){version++;status.classList.remove('discovery-error');status.textContent='برای بررسی مسیر فعلی، دکمهٔ بررسی مرحله‌ای بدون کلید را بزنید.';reportWrap.hidden=true;reportBox.value='';}
  function display(){const visible=mode.value==='proxy';wrap.hidden=!visible;proxy.required=visible;}
  function showReport(result,source){
    if(!result?.diagnostics)return;
    const report=safeNetworkReport(result,mode.value,source);
    status.textContent=networkReportText(report);status.classList.toggle('discovery-error',report.code!=='http_response');
    reportBox.value=JSON.stringify(report,null,2);reportWrap.hidden=false;
    copyStatus.textContent='در صورت نیاز این گزارش را انتخاب و کپی کنید.';
    form.querySelector('.model-network').open=true;
  }
  form.addEventListener('model-network-invalidate',invalidate);
  form.addEventListener('model-network-diagnostic-begin',event=>{
    event.detail.version=++version;reportWrap.hidden=true;reportBox.value='';
    status.classList.remove('discovery-error');status.textContent='گزارش قبلی پاک شد؛ درخواست فهرست در حال انجام است.';
  });
  form.addEventListener('model-network-diagnostic',event=>{
    if(event.detail.version===version)showReport(event.detail.result,'model_discovery');
  });
  form.addEventListener('model-network-diagnostic-finish',event=>{
    if(event.detail.version===version)status.textContent=event.detail.ok?'درخواست فهرست پایان یافت؛ برای بررسی بدون کلید دکمهٔ مربوط را بزنید.':'برای این خطا گزارش مرحله‌ای موجود نیست؛ بررسی بدون کلید را امتحان کنید.';
  });
  $('[data-network-copy]',form).addEventListener('click',async()=>{
    try{await navigator.clipboard.writeText(reportBox.value);copyStatus.textContent='گزارش کپی شد.';}
    catch{reportBox.focus();reportBox.select();copyStatus.textContent='متن گزارش انتخاب شد؛ با Ctrl+C کپی کنید.';}
  });
  $('[data-browser-check]',form).addEventListener('click',()=>{
    const base=url.value.trim();
    // A blank field can inherit a saved or environment URL. Do not guess the
    // effective endpoint and accidentally compare a different service.
    if(!base){status.textContent='برای مقایسهٔ دقیق، نشانی پایهٔ همین حساب را صریح در فرم وارد کنید.';return;}
    try{
      const target=new URL(base);
      if(!['http:','https:'].includes(target.protocol)||target.username||target.password||target.search||target.hash)throw new Error('invalid URL');
      target.pathname=target.pathname.replace(/\/+$/,'')+'/models';
      window.open(target.href,'_blank','noopener,noreferrer');
      status.textContent='صفحهٔ همین API در مرورگر باز شد. نتیجه را با گزارش برنامه مقایسه کنید؛ محتوای صفحه را نفرستید.';
    }catch{status.classList.add('discovery-error');status.textContent='نشانی پایه معتبر نیست؛ نشانی HTTP یا HTTPS بدون نام کاربری، رمز، query یا fragment وارد کنید.';}
  });
  function setRoute(route){
    route=route||'inherit';
    mode.value=['inherit','auto','direct'].includes(route)?(route==='inherit'&&!agentId?'auto':route):'proxy';
    proxy.value=mode.value==='proxy'?route:'';display();invalidate();
  }
  mode.addEventListener('change',()=>{display();invalidate();});proxy.addEventListener('input',invalidate);
  provider.addEventListener('change',invalidate);url.addEventListener('input',invalidate);
  button.addEventListener('click',async()=>{
    const current=++version,body={agent_id:agentId,provider:provider.value,base_url:url.value.trim()||null,network_route:selectedModelNetworkRoute(form)};
    reportWrap.hidden=true;reportBox.value='';
    status.classList.remove('discovery-error');status.textContent='در حال بررسی مسیر بدون ارسال کلید؛ ممکن است بیش از ۲۰ ثانیه طول بکشد...';
    try{const result=await api('/api/model/connection-check',{method:'POST',body:json(body)});
      if(current!==version||!form.isConnected)return;
      if(result.diagnostics)showReport(result,'keyless_check');
      else if(result.reached){status.textContent=`پاسخ HTTP ${result.upstream_status} از مقصد یا واسط دریافت شد. این بررسی بدون کلید بود و اعتبار کلید یا مدل را تأیید نمی‌کند.`;}
      else{status.classList.add('discovery-error');status.textContent=discoveryErrorMessage(result);}
    }catch(err){if(current!==version||!form.isConnected)return;status.classList.add('discovery-error');status.textContent=discoveryErrorMessage(err);}
  });
  display();
  return {setRoute,invalidate};
}
function setupModelDiscovery(form,agentId,button,select,status,freeOnly){
  const provider=form.elements.namedItem('provider'),url=form.elements.namedItem('base_url');
  const key=form.elements.namedItem('api_key'),clearKey=form.elements.namedItem('clear_api_key');
  const model=form.elements.namedItem('model');
  let version=0, selectedModel='', keyClearedForDestination=false;
  function invalidate(message='اطلاعات تغییر کرد؛ برای دیدن مدل‌های این مقصد، فهرست را دوباره بگیرید.'){
    version++;form.dispatchEvent(new Event('model-network-invalidate'));
    if(selectedModel && model.value===selectedModel)model.value='';
    selectedModel='';select.innerHTML='<option value="">ابتدا فهرست را دریافت کنید</option>';
    status.classList.remove('discovery-error');status.textContent=message;
  }
  function destinationChanged(){
    if(key.value){key.value='';keyClearedForDestination=true;}
    freeOnly.checked=false;
    // Keep the warning visible across every keystroke while editing the URL.
    invalidate(keyClearedForDestination?'مقصد تغییر کرد؛ کلید واردشده برای جلوگیری از ارسال اشتباه پاک شد. کلید مقصد جدید را دوباره وارد کنید.':undefined);
  }
  provider.addEventListener('change',destinationChanged);
  url.addEventListener('input',destinationChanged);
  key.addEventListener('input',()=>{if(key.value){clearKey.checked=false;keyClearedForDestination=false;}invalidate();});
  clearKey.addEventListener('change',()=>{if(clearKey.checked){key.value='';keyClearedForDestination=false;}invalidate();});
  form.elements.namedItem('network_mode').addEventListener('change',()=>invalidate());
  form.elements.namedItem('network_proxy').addEventListener('input',()=>invalidate());
  freeOnly.addEventListener('change',()=>invalidate());
  select.addEventListener('change',()=>{
    if(select.value){selectedModel=select.value;model.value=selectedModel;}
    else{if(selectedModel&&model.value===selectedModel)model.value='';selectedModel='';}
  });
  model.addEventListener('input',()=>{selectedModel='';select.value='';});
  button.addEventListener('click',async()=>{
    const current=++version;
    const body={agent_id:agentId,provider:provider.value,base_url:url.value.trim()||null,
      network_route:selectedModelNetworkRoute(form),clear_api_key:clearKey.checked,free_only:freeOnly.checked};
    if(key.value)body.api_key=key.value;
    const networkTicket={};form.dispatchEvent(new CustomEvent('model-network-diagnostic-begin',{detail:networkTicket}));
    if(selectedModel&&model.value===selectedModel)model.value='';selectedModel='';
    select.innerHTML='<option value="">در حال دریافت...</option>';status.classList.remove('discovery-error');
    status.textContent='در حال دریافت با ارائه‌دهنده و کلید همین فرم...';
    try{const data=await api('/api/model/discover',{method:'POST',body:json(body)});
      if(current!==version||!form.isConnected)return;
      // The backend may have corrected a pasted URL. Adopt the working
      // address so saving does not store the one that returned 404.
      let corrected='';
      if(data.corrected_base_url&&data.corrected_base_url!==url.value.trim()){
        url.value=data.corrected_base_url;corrected=data.corrected_base_url;
      }
      const models=data.models||[];
      select.innerHTML='<option value="">یک مدل انتخاب کنید</option>'+models.map(m=>`<option value="${esc(m.id)}">${esc(m.id)}${m.free_listed?' · قیمت فهرست‌شده صفر':''}</option>`).join('');
      status.innerHTML=(corrected?`<div class="info-banner">${svg('check')}<span>آدرسی که وارد کردید ۴۰۴ داد؛ آدرس درست <b dir="ltr">${esc(corrected)}</b> بود و خودکار جای آن گذاشته شد. همین را ذخیره کنید.</span></div>`:'')
        +`${number(models.length)} مدل پیدا شد${data.truncated||data.has_more?'؛ فهرست ممکن است کامل نباشد':''}. ${models.length?'مدل را انتخاب و تنظیمات را ذخیره کنید.':'دسترسی حساب و آدرس را بررسی کنید.'} ${body.free_only?'فیلتر قیمت صفر فقط فهرست رسمی OpenRouter را بررسی می‌کند؛ برای Arena و دیگر سرویس‌ها خاموش باشد.':'قیمت‌ها و سهمیه را در سایت ارائه‌دهنده بررسی کنید.'}`;
      form.dispatchEvent(new CustomEvent('model-network-diagnostic-finish',{detail:{...networkTicket,ok:true}}));
    }catch(err){if(current!==version||!form.isConnected)return;select.innerHTML='<option value="">فهرست در دسترس نیست</option>';
      status.classList.add('discovery-error');status.textContent=discoveryErrorMessage(err);
      if(err.diagnostics)form.dispatchEvent(new CustomEvent('model-network-diagnostic',{detail:{...networkTicket,result:{code:err.code,phase:err.phase,upstream_status:err.upstreamStatus,diagnostics:err.diagnostics}}}));
      else form.dispatchEvent(new CustomEvent('model-network-diagnostic-finish',{detail:{...networkTicket,ok:false}}));
      toast(status.textContent,true);}
  });
  return {invalidate};
}
async function showAgentDesk(id){
  const [detail,history,privateKnowledge,studyHistory]=await Promise.all([
    api(`/api/agents/${encodeURIComponent(id)}`),api(`/api/agents/${encodeURIComponent(id)}/consultation`),
    api(`/api/knowledge?scope=${encodeURIComponent('agent:'+id)}`),api(`/api/agents/${encodeURIComponent(id)}/document-studies`)]);
  const a=detail.agent, messages=history.messages||[], docs=privateKnowledge.documents||[], studies=studyHistory.studies||[], usage=detail.usage||{};
  openDialog(`فضای اختصاصی · ${a.name}`,`<div class="agent-desk">
    <div class="info-banner">${svg('alert')}<span>این گفتگو و دانش برای این عضو است. افزودن سند بازیابی را تغییر می‌دهد، وزن مدل را آموزش نمی‌دهد؛ تازگی و درستی منابع را شما باید بررسی کنید.</span></div>
    <section class="dialog-section"><h3>گفتگوی خصوصی با ${esc(a.name)}</h3><div class="private-chat" id="private-chat">${messages.map(m=>`<div class="private-message ${m.sender_kind==='human'?'human':'agent'}"><b>${m.sender_kind==='human'?'شما':esc(a.name)}</b><p dir="auto">${esc(m.text)}</p>${(m.metadata?.citations||[]).map(c=>`<small>${esc(c.title)}${c.page?` · صفحه ${number(c.page)}`:''} · ${esc(c.chunk_id)}</small>`).join('')}</div>`).join('')||'<p class="hint">هنوز گفتگویی ثبت نشده است.</p>'}</div>
    <form id="agent-consult-form" class="form-stack"><label>پرسش شما<textarea name="question" rows="2" required placeholder="از این عضو بپرسید..."></textarea></label><button class="primary-btn" type="submit">ارسال پیام خصوصی</button></form></section>
    <section class="dialog-section"><h3>دانش اختصاصی · ${number(docs.length)} سند</h3><p class="hint">تعداد ثابت تعیین نشده؛ اندازهٔ هر فایل، دیسک و زمان پردازش محدودند. اسناد مشترک نیز طبق سطح دسترسی در دسترس‌اند.</p>
    <form id="agent-files-form" class="form-stack"><label>افزودن چند فایل<input name="files" type="file" multiple required></label><button class="secondary-btn" type="submit">نمایه‌سازی فایل‌ها برای این عضو</button><div class="hint upload-results" id="agent-file-progress" role="status" aria-live="polite"></div></form>
    <form id="agent-text-form" class="form-stack"><label>عنوان متن<input name="title" required></label><label>متن<textarea name="text" rows="3" required></textarea></label><button class="secondary-btn" type="submit">افزودن متن</button></form>
    <form id="agent-search-form" class="search-field"><input name="query" placeholder="جست‌وجو در دانش این عضو" required><button class="link-btn" type="submit">جست‌وجو</button></form><div id="agent-search-result"></div>
    <div class="private-docs">${docs.map(d=>`<div class="document-row"><b>${esc(d.title)}</b><p>${number(d.chunks)} بخش${Number.isInteger(d.pages)?' · '+esc(pdfCoverage(d))+' OCR انجام نشده؛ کیفیت متن را بررسی کنید.':''}</p><p dir="auto">${esc((d.preview||'').slice(0,160))}</p><button type="button" class="link-btn" data-study-doc="${esc(d.doc_id)}" data-study-agent="${esc(id)}">مطالعهٔ مرحله‌ای توسط این عضو ←</button></div>`).join('')||'<p class="hint">هنوز سند خصوصی وجود ندارد.</p>'}</div></section>
    <section class="dialog-section"><h3>سابقهٔ مطالعهٔ اسناد · ${number(studies.length)}</h3><p class="hint">مطالعهٔ اسناد پروژه و خصوصی این عضو، همراه با نسخه و پوشش ثبت‌شده.</p>${studies.map(s=>`<div class="document-row"><b>${esc(s.title)}</b><p>${esc(studyLabels[s.status]||s.status)} · ${number(s.cursor)} از ${number(s.total_chunks)} بخش${s.index_current===false?' · نسخهٔ قدیمی':''}</p><button type="button" class="link-btn" data-study-id="${esc(s.study_id)}">دیدن یادداشت‌ها و پوشش ←</button></div>`).join('')||'<p class="hint">هنوز مطالعه‌ای ثبت نشده است.</p>'}</section>
    ${renderReadiness(id,detail.readiness,detail.readiness_history)}
    <section class="dialog-section"><h3>گزارش و بازنگری</h3><p class="hint">${number(usage.calls)} فراخوانی · ${number((usage.tokens_in||0)+(usage.tokens_out||0))} توکن · ${esc(costSummary(usage))}</p>${renderEvolution(id,a,detail.evolution||[],detail.reflection_attempts||[])}${(detail.evaluations||[]).slice(0,5).map(renderEvaluation).join('')||'<p class="hint">ارزیابی ثبت‌شده‌ای وجود ندارد.</p>'}</section>
    <button type="button" class="secondary-btn" data-agent="${esc(id)}">تنظیمات، مدل و بازگردانی روش کار</button></div>`);
  const chat=$('#private-chat');chat.scrollTop=chat.scrollHeight;
  $('#agent-consult-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f),question=f.elements.namedItem('question').value.trim();if(!question)return;b.disabled=true;try{await api('/api/consult',{method:'POST',body:json({agent_id:id,question})});await showAgentDesk(id);}catch(err){handleError(err);}finally{b.disabled=false;}});
  $('#agent-files-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f),files=[...f.elements.namedItem('files').files];b.disabled=true;try{
    const result=await uploadKnowledgeFiles(files,'agent:'+id,html=>{const el=$('#agent-file-progress');if(el)el.innerHTML=html;});
    const failed=result.results.filter(r=>!r.ok).length;toast(`${number(files.length-failed)} سند ذخیره شد${failed?`؛ ${number(failed)} خطا`:''}`,!!failed);
    if($('#dialog').open&&$('#agent-files-form')===f){await showAgentDesk(id);$('#agent-file-progress').innerHTML=result.html;}
  }catch(err){handleError(err);}finally{b.disabled=false;}});
  $('#agent-text-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f);b.disabled=true;try{await api('/api/knowledge/text',{method:'POST',body:json({title:f.elements.namedItem('title').value,text:f.elements.namedItem('text').value,scope:'agent:'+id})});toast('متن خصوصی ذخیره شد');await showAgentDesk(id);}catch(err){handleError(err);}finally{b.disabled=false;}});
  $('#agent-search-form').addEventListener('submit',async e=>{e.preventDefault();const q=e.currentTarget.elements.namedItem('query').value.trim();try{const result=await api(`/api/knowledge/search?agent_id=${encodeURIComponent(id)}&q=${encodeURIComponent(q)}&top_k=8`);$('#agent-search-result').innerHTML=(result.hits||[]).map(h=>`<div class="document-row"><b>${esc(h.title)}${h.page?` · صفحه ${number(h.page)}`:''}</b><p dir="auto">${esc(h.snippet)}</p></div>`).join('')||'<p class="hint">نتیجه‌ای پیدا نشد.</p>';}catch(err){handleError(err);}});
}
async function showAgent(id){
  await loadProviderPresets();
  const {agent:a,usage,evolution,reflection_attempts,readiness,readiness_history,effective_model:effective,effective_output_tokens:outputLimit,shared_model_for_all:sharedForAll}=await api(`/api/agents/${encodeURIComponent(id)}`);const total=(usage.tokens_in||0)+(usage.tokens_out||0);
  const options=providerOptions(a.model.provider,true);
  openDialog(`تنظیمات ${a.name}`,`<form id="agent-form" class="dialog-form"><div class="form-row"><label>نام<input name="name" required value="${esc(a.name)}"></label><label>نقش<input name="role" required value="${esc(a.role)}"></label></div><label>بخش<input name="department" value="${esc(a.department)}"></label><label>ماموریت<textarea name="mission" rows="3">${esc(a.mission)}</textarea></label><label>دستورالعمل<textarea name="instruction" rows="4">${esc(a.instruction)}</textarea></label><label>ورک‌فلوی اختصاصی این عضو (هر خط یک مرحله، به ترتیب)<textarea name="workflow" rows="4" dir="auto" placeholder="۱. بررسی درخواست&#10;۲. جمع‌آوری شواهد&#10;۳. نوشتن خروجی و نام بردن فرض‌ها">${esc((a.workflow||[]).join('\n'))}</textarea></label><label>حوزه‌های دانش، با کاما جدا کنید<input name="scopes" value="${esc((a.knowledge_scopes||[]).join(', '))}" dir="ltr"></label><label>اهداف اختصاصی (هر خط: هدف | وزن | حداقل امتیاز از ۱۰)<textarea name="goals" rows="3">${esc((a.goals||[]).map(g=>`${g.name || g.metric || ''} | ${g.weight || 1} | ${g.threshold ?? 7}`).join('\n'))}</textarea></label><div class="dialog-section"><h3>مدل و خلاقیت عضو</h3><p class="hint">مدل مؤثر این عضو: <b dir="ltr">${esc(effective?.provider||'—')} / ${esc(effective?.model||'—')}</b> · سقف تنظیم‌شدهٔ پاسخ ${number(outputLimit)} توکن، محدود به بودجه و سرویس.</p>${sharedForAll?'<div class="info-banner"><span>مدل مشترک برای همه فعال است. تنظیمات اختصاصی قبلی حفظ شده‌اند اما استفاده نمی‌شوند؛ برای فعال‌کردن آن‌ها، در صفحهٔ مدل‌ها گزینهٔ اعمال به همه را بردارید و ذخیره کنید.</span></div>':'<p class="hint">در حالت اختصاصی، مقادیر این عضو در صورت تنظیم بر مدل مشترک اولویت دارند.</p>'}<label>۱. ارائه‌دهنده<select name="provider">${options.map(([v,l])=>`<option value="${esc(v)}" ${a.model.provider===v?'selected':''}>${esc(l)}</option>`).join('')}</select></label><div class="form-row"><label>۲. آدرس پایه<input name="base_url" dir="ltr" value="${esc(a.model.base_url||'')}" placeholder="آدرس سرور"></label><label>خلاقیت (۰ تا ۱۰۰)<input name="creativity" type="number" min="0" max="100" value="${Math.round(a.creativity*100)}"></label></div><div class="form-row"><label>Temperature اختصاصی (۰ تا ۲)<input name="temperature" type="number" min="0" max="2" step="0.01" value="${esc(a.model.temperature ?? '')}" placeholder="بر اساس خلاقیت"></label><label>حداکثر توکن پاسخ<input name="max_tokens" type="number" min="1" max="131072" step="1" value="${esc(a.model.max_tokens ?? '')}" placeholder="تنظیم مشترک"></label></div><label>پنجرهٔ زمینهٔ مدل<input name="context_window" type="number" min="256" max="2000000" step="1" value="${esc(a.model.context_window ?? '')}" placeholder="تنظیم مشترک"></label>${modelNetworkFields(true)}<label>۳. کلید مستقل API (اختیاری)<input name="api_key" type="password" autocomplete="new-password" placeholder="کلید این ارائه‌دهنده را وارد کنید"></label><label class="inline-check"><input name="clear_api_key" type="checkbox"> حذف کلید مستقل هنگام ذخیره؛ استفاده از کلید مشترک فقط برای همان مقصد</label><p class="hint">کلید این فرم پیش از ذخیره برای دریافت فهرست فرستاده می‌شود. فضای ابتدا و انتها و پیشوند Bearer حذف می‌شوند. برای کلید ذخیره‌شدهٔ همان مقصد، کادر را خالی بگذارید.</p><div class="model-discovery"><b>۴. دریافت و انتخاب مدل این عضو</b><p class="hint">بدون وارد کردن نام مدل یا ذخیره، فهرست را بگیرید؛ مدل را انتخاب و تغییرات را ذخیره کنید.</p><label class="inline-check"><input type="checkbox" id="agent-free-only"> فقط قیمت صفرِ گزارش‌شده</label><button type="button" class="secondary-btn" id="agent-discover">دریافت مدل‌ها</button><label>مدل‌های پیدا‌شده<select id="agent-discovered"><option value="">ابتدا فهرست را دریافت کنید</option></select></label><p class="hint" id="agent-discovery-status" role="status" aria-live="polite">فیلتر قیمت صفر فقط برای OpenRouter است؛ برای TokenRouter و Arena خاموش بگذارید.</p></div><label>مدل انتخاب‌شده یا ورود دستی (اختیاری)<input name="model" dir="ltr" value="${esc(a.model.model==='inherit'?'':a.model.model)}" placeholder="از فهرست انتخاب کنید یا برای مدل مشترک خالی بگذارید"></label><p class="hint">در صورت خالی‌بودن Temperature، از تنظیم مشترک یا میزان خلاقیت استفاده می‌شود. تغییر لغزندهٔ خلاقیت، Temperature اختصاصی را پاک می‌کند.</p><p class="hint">توکن مصرفی این عضو: ${number(total)} · ${number(usage.calls)} فراخوانی · ${esc(costSummary(usage))} · نسخه ${number(a.version)} · ${number((evolution||[]).length)} تغییر ثبت‌شده</p><p class="hint">ذخیره کلید نیازمند فعال بودن ورود مدیر است. ابزارهای دلخواه تنها در صورت داشتن اتصال یا پیاده‌سازی واقعی قابل استفاده‌اند.</p></div><div class="dialog-section"><h3>برنامه‌ها و ابزارهای این عضو</h3><p class="hint">دسترسی به برنامه‌های واقعی با انتخاب و تأیید شما در بخش ابزارها تنظیم می‌شود.</p><button type="button" class="secondary-btn" data-agent-tools="${esc(id)}">بررسی ابزارهای متناسب با این نقش</button></div><div class="button-row"><button class="primary-btn" type="submit">ذخیره تغییرات</button><button class="secondary-btn" type="button" data-test-agent="${esc(id)}">تست مدل ذخیره‌شده</button></div><div id="agent-test-result"></div>${renderReadiness(id,readiness,readiness_history)}${renderEvolution(id,a,evolution||[],reflection_attempts||[])}</form>`);
  const form=$('#agent-form');
  form.elements.namedItem('provider').addEventListener('change',e=>{if(e.target.value==='inherit'){form.elements.namedItem('model').value='';form.elements.namedItem('base_url').value='';}else applyProviderPreset(form,e.target.value);});
  const agentNetwork=setupModelNetwork(form,id);agentNetwork.setRoute(a.model.network_route);
  setupModelDiscovery(form,id,$('#agent-discover'),$('#agent-discovered'),$('#agent-discovery-status'),$('#agent-free-only'));
  if(sharedForAll){
    for(const name of ['provider','model','base_url','temperature','max_tokens','context_window','api_key','clear_api_key','network_mode','network_proxy'])form.elements.namedItem(name).disabled=true;
    $$('[data-network-check],[data-browser-check],#agent-free-only,#agent-discover,#agent-discovered',form).forEach(el=>el.disabled=true);
  }
  $('#agent-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f);b.disabled=true;
    try{const goals=f.elements.namedItem('goals').value.split('\n').map(x=>x.trim()).filter(Boolean).map(line=>{const [name,weight,threshold]=line.split('|').map(x=>x.trim());return {name,weight:weight?Number(weight):1,threshold:threshold?Number(threshold):7};});
      await api(`/api/agents/${encodeURIComponent(id)}`,{method:'PATCH',body:json({name:f.elements.namedItem('name').value,role:f.elements.namedItem('role').value,department:f.elements.namedItem('department').value,mission:f.elements.namedItem('mission').value,instruction:f.elements.namedItem('instruction').value,knowledge_scopes:f.elements.namedItem('scopes').value.split(',').map(x=>x.trim()).filter(Boolean),workflow:f.elements.namedItem('workflow').value.split('\n').map(x=>x.trim()).filter(Boolean)})});
      const cfg={creativity:Number(f.elements.namedItem('creativity').value)/100,goals};
      if(!sharedForAll){const temperature=f.elements.namedItem('temperature').value,maxTokens=f.elements.namedItem('max_tokens').value,contextWindow=f.elements.namedItem('context_window').value;
        Object.assign(cfg,{provider:f.elements.namedItem('provider').value,model:f.elements.namedItem('model').value.trim()||'inherit',base_url:f.elements.namedItem('base_url').value.trim()||null,network_route:selectedModelNetworkRoute(f),temperature:temperature===''?null:Number(temperature),max_tokens:maxTokens===''?null:Number(maxTokens),context_window:contextWindow===''?null:Number(contextWindow)});
        if(f.elements.namedItem('api_key').value)cfg.api_key=f.elements.namedItem('api_key').value;if(f.elements.namedItem('clear_api_key').checked)cfg.clear_api_key=true;
      }
      await api(`/api/agents/${encodeURIComponent(id)}/settings`,{method:'PATCH',body:json(cfg)}); closeDialog();toast('تنظیمات عضو ذخیره شد');await loadAgents();
    }catch(err){handleError(err);}finally{b.disabled=false;}
  });
}

/* Knowledge */
function describeIngestCapabilities(){
  const types=(state.config?.document_extensions||[]).length;
  const ocr=state.config?.ocr||{};
  if(!types) return '';
  const stt=state.config?.speech_to_text||{};
  const sttText = stt.available
    ? 'صدا و گفتار ویدیو هم پیاده‌سازی می‌شود (روش: ' + esc(stt.backend) + ').'
    : 'صدا و ویدیو فقط فهرست می‌شوند؛ برای خواندن گفتار، COMPANY_TRANSCRIBE_BASE_URL را روی یک سرور whisper بگذارید.';
  const ocrText = ocr.enabled
    ? `OCR فعال است (${ocr.provider==='auto'?'خودکار':esc(ocr.provider)} · زبان: ${esc(ocr.languages||'—')}) — اسکن و تصویر خوانده می‌شود.`
    : 'OCR روی این سرور فعال نیست؛ متن داخل عکس و صفحهٔ اسکن‌شده خوانده نمی‌شود. برای روشن‌کردن آن Tesseract نصب کنید یا COMPANY_OCR_PROVIDER=openai-compatible را با مدل بینایی تنظیم کنید.';
  return `${number(types)} پسوند قابل‌خواندن + تشخیص نوع از روی محتوا (فایل بدون پسوند هم بررسی می‌شود). ${ocrText} ${sttText}`;
}
async function loadKnowledge(){
  const [data]=await Promise.all([api('/api/knowledge'),state.agents.length?Promise.resolve():loadAgentData()]);
  const sel=$('#knowledge-scope'), current=sel.value;sel.innerHTML='<option value="shared">مشترک برای همه اعضا</option>'+state.agents.filter(a=>a.status!=='retired').map(a=>`<option value="agent:${esc(a.agent_id)}">خصوصی · ${esc(a.name)} (${esc(a.role)})</option>`).join('');if([...sel.options].some(o=>o.value===current))sel.value=current;
  $('#knowledge-stats').textContent=`${number(data.stats.documents)} سند · ${number(data.stats.chunks)} بخش · ${data.stats.embedder}`;
  const capabilities=$('#knowledge-capabilities'); if(capabilities) capabilities.textContent=describeIngestCapabilities();
  $('#knowledge-docs').innerHTML=(data.documents||[]).slice(0,200).map(d=>`<div class="document-row"><b>${esc(d.title)}</b><p>${esc(d.scope)} · ${number(d.chunks)} بخش · ${number(d.size)} نویسه${Number.isInteger(d.pages)?' · '+esc(pdfCoverage(d))+' OCR انجام نشده؛ متن ممکن است ناقص یا ناخوانا باشد.':''}</p><p dir="auto">${esc((d.preview||'').slice(0,160))}</p></div>`).join('')||empty('book','هنوز سندی وجود ندارد','فایل یا متن به دانش شرکت اضافه کنید.');
  if(data.documents.length>200)$('#knowledge-docs').insertAdjacentHTML('beforeend',`<p class="hint">${number(data.documents.length)} سند ذخیره شده؛ ۲۰۰ مورد اول نمایش داده می‌شود. از جست‌وجو برای همه اسناد استفاده کنید.</p>`);
}
$('#knowledge-upload').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,files=[...f.elements.namedItem('files').files],scope=$('#knowledge-scope').value,btn=$('button[type=submit]',f);if(!files.length)return;btn.disabled=true;
  try{const result=await uploadKnowledgeFiles(files,scope,html=>$('#upload-progress').innerHTML=html),failed=result.results.filter(r=>!r.ok).length;
    toast(`${number(files.length-failed)} سند ذخیره شد${failed?`؛ ${number(failed)} خطا`:''}`,!!failed);f.elements.namedItem('files').value='';await loadKnowledge();}catch(err){handleError(err);}finally{btn.disabled=false;}
});
$('#knowledge-text').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget;try{await api('/api/knowledge/text',{method:'POST',body:json({title:f.elements.namedItem('title').value,text:f.elements.namedItem('text').value,scope:$('#knowledge-scope').value})});f.reset();toast('سند ذخیره شد');await loadKnowledge();}catch(err){handleError(err);}});
$('#knowledge-search-form').addEventListener('submit',async e=>{e.preventDefault();const q=$('#knowledge-query').value.trim();if(!q)return;try{const data=await api(`/api/knowledge/search?q=${encodeURIComponent(q)}&top_k=8`);$('#knowledge-results').innerHTML='<p class="hint" style="margin:8px 0">نتایج جست‌وجو</p>'+((data.hits||[]).map(h=>`<div class="document-row"><b>${esc(h.title)}${h.page?` · صفحه ${number(h.page)}`:''} · ${esc(h.scope)}</b><p dir="auto">${esc(h.snippet)}</p></div>`).join('')||'<p class="hint">نتیجه‌ای یافت نشد.</p>');}catch(err){handleError(err);}});

/* Shared semantic memory map */
function renderMemoryPoint(item,{pending=false}={}){
  const refs=(item.source_refs||[]).map(ref=>`<code>${esc(ref)}</code>`).join('، ')||'بدون ارجاع منبع';
  return `<div class="stack-item"><div class="row-between"><b>${esc(item.entity||item.kind)} · ${esc(item.kind)}</b>${statusPill(item.status)}</div><p dir="auto">${esc(item.content)}</p><p class="hint">دامنه: ${esc(item.scope)} · اطمینان اعلام‌شده: ${number(Math.round(Number(item.confidence||0)*100))}٪ · منابع: ${refs}</p>${item.supersedes_id?`<p class="hint">نسخهٔ جایگزین‌شده: ${esc(item.supersedes_id)}</p>`:''}<div class="button-row">${pending?`<button class="secondary-btn" data-memory-revise="${esc(item.memory_id)}" data-memory-content="${esc(item.content)}" data-memory-confidence="${esc(item.confidence)}">اصلاح گزاره</button>${(item.source_refs||[]).length?`<button class="secondary-btn" data-memory-action="approve" data-memory-scope="company" data-memory-id="${esc(item.memory_id)}">تأیید برای کل شرکت</button>`:'<span class="hint">برای ارتقای شرکتی، ابتدا منبع معتبر اضافه کنید.</span>'}<button class="secondary-btn" data-memory-action="approve" data-memory-scope="keep" data-memory-id="${esc(item.memory_id)}">تأیید فقط در پروژه</button><button class="secondary-btn danger-btn" data-memory-action="reject" data-memory-id="${esc(item.memory_id)}">رد</button>`:`<button class="secondary-btn" data-memory-revise="${esc(item.memory_id)}" data-memory-content="${esc(item.content)}" data-memory-confidence="${esc(item.confidence)}">اصلاح و ثبت نسخهٔ تازه</button>`}<button class="link-btn" data-memory-history="${esc(item.memory_id)}">تاریخچه</button></div></div>`;
}
let memoryLoadedOnce=false;
async function loadMemory(){
  const count=$('#memory-pending-count');
  if(count&&!memoryLoadedOnce)count.textContent='در حال بارگذاری...';
  try{
    const pending=await api('/api/memory/pending?limit=200');
    memoryLoadedOnce=true;
    if(!count)return;
    count.textContent=`${number((pending.items||[]).length)} نامزد در انتظار بررسی`;
    $('#memory-pending-list').innerHTML=(pending.items||[]).map(item=>renderMemoryPoint(item,{pending:true})).join('')||empty('spark','نامزدی برای بررسی نیست','پیشنهادهای منبع‌دار عامل‌ها اینجا می‌آیند.');
  }catch(err){
    if(count)count.textContent='بارگذاری نامزدها ناموفق بود';
    handleError(err);
  }
}
// Keep the shared-memory block isolated: a missing node must never abort the
// rest of the console's event wiring.
try{
$('#memory-search-form')?.addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,q=f.elements.namedItem('query').value.trim(),pid=f.elements.namedItem('project_id').value.trim();if(!q)return;try{const suffix=pid?`&project_id=${encodeURIComponent(pid)}`:'';const data=await api(`/api/memory/search?q=${encodeURIComponent(q)}${suffix}&top_k=12`);$('#memory-search-results').innerHTML=(data.items||[]).map(item=>renderMemoryPoint(item)).join('')||empty('search','نتیجه‌ای نیست','عبارت دیگری امتحان کنید یا شناسهٔ پروژه را بررسی کنید.');}catch(err){handleError(err);}});
$('#memory-write-form')?.addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,refs=f.elements.namedItem('source_refs').value.split(',').map(x=>x.trim()).filter(Boolean);try{await api('/api/memory/points',{method:'POST',body:json({kind:f.elements.namedItem('kind').value,entity:f.elements.namedItem('entity').value.trim(),content:f.elements.namedItem('content').value.trim(),scope:'company',source_refs:refs,confidence:1})});f.reset();toast('دانسته در حافظهٔ شرکت ثبت شد');await loadMemory();}catch(err){handleError(err);}});
$('#memory-refresh')?.addEventListener('click',()=>loadMemory().then(()=>toast('نامزدهای حافظه تازه شدند')));
}catch(err){console.error('Memory panel wiring failed', err);}
async function reviseMemory(button){const id=button.dataset.memoryRevise,current=button.dataset.memoryContent||'',content=window.prompt('متن اصلاح‌شدهٔ حافظه را بنویسید. منابع نسخهٔ فعلی حفظ می‌شوند:',current);if(content===null||content.trim()===current.trim()||content.trim().length<8)return;button.disabled=true;try{await api(`/api/memory/points/${encodeURIComponent(id)}/revise`,{method:'POST',body:json({content:content.trim(),confidence:Number(button.dataset.memoryConfidence)||0.8})});toast('نسخهٔ تازه ثبت شد؛ اگر نامزد بود همچنان منتظر تأیید می‌ماند');$('#memory-history').innerHTML='';await loadMemory();}catch(err){handleError(err);}finally{button.disabled=false;}}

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
let nativeJobsTimer=null;
function toolAgentOptions(selected=''){
  return state.agents.filter(a=>a.status==='active').map(a=>`<option value="${esc(a.agent_id)}" ${selected===a.agent_id?'selected':''}>${esc(a.name)} · ${esc(a.role)}</option>`).join('');
}
function fillSceneProjects(){
  const agent=$('#native-scene-agent').value, select=$('#native-scene-project'), previous=select.value||state.projectId;
  const candidates=state.projects.filter(p=>p.status!=='cancelled'&&(p.team||[]).includes(agent));
  select.innerHTML=candidates.map(p=>`<option value="${esc(p.project_id)}">${esc(p.name||p.goal.slice(0,60))}</option>`).join('')||'<option value="">برای این عضو پروژه‌ای پیدا نشد</option>';
  if(candidates.some(p=>p.project_id===previous))select.value=previous;
  $('#native-prepare').disabled=!state.nativeEnabled||!agent||!candidates.length;
}
function renderNativeApps(){
  const warning=$('#native-warning');
  warning.innerHTML=!state.nativeEnabled?`<div class="info-banner warning">${svg('alert')}<span>برنامه‌های بومی خاموش‌اند. برای فعال‌کردن روی رایانهٔ مورد اعتماد، ورود مدیر و <code dir="ltr">COMPANY_NATIVE_APPS_ENABLED=true</code> را تنظیم و سرور را دوباره اجرا کنید. برنامه‌ها روی سرور اجرا می‌شوند، نه روی مرورگر ویندوز.</span></div>`:
    `<div class="info-banner warning">${svg('alert')}<span>برنامهٔ بومی با دسترسی حساب سیستمِ سرور اجرا می‌شود و sandbox امنیتی نیست. فقط فایل اجرایی مورد اعتماد ثبت کنید. پیشنهاد مدل قبل از هر اجرا نیاز به تأیید شما دارد.</span></div>`;
  if(!state.nativeApps.length){$('#native-app-cards').innerHTML=empty('link','ابتدا ورود مدیر را فعال کنید','ثبت یا اجرای برنامه بدون احراز هویت فعال نمی‌شود.');return;}
  $('#native-app-cards').innerHTML=state.nativeApps.map(app=>{const cfg=app.config, blender=app.app_id==='blender', detected=!!app.detected_path;
    const stateText=cfg?(cfg.enabled?'ثبت‌شده':'متوقف'):detected?'در مسیر سیستم پیدا شد':'هنوز ثبت نشده';
    return `<article class="native-card"><div class="native-card-top"><div class="native-logo ${blender?'blender-logo':'unity-logo'}">${blender?'B':'U'}</div><div><span class="tool-kicker">${blender?'3D CREATION':'GAME ENGINE'}</span><h3>${esc(app.name)}</h3></div><span class="status-pill ${cfg?.enabled?'good':'warn'}">${esc(stateText)}</span></div><p>${blender?'ساخت صحنه‌های ساده و رندر واقعی پس از تأیید شما.':'ثبت مسیر برنامه ممکن است؛ ویرایش پروژه و ساخت بازی با Unity هنوز پیاده‌سازی نشده است.'}</p><div class="native-meta">${cfg?`${number((cfg.allowed_agents||[]).length)} عضو مجاز · ${esc((cfg.sha256||'').slice(0,12))}…`:'ثبت مسیر و انتخاب اعضای مجاز لازم است.'}</div><div class="button-row"><button class="secondary-btn" type="button" data-native-config="${esc(app.app_id)}" ${state.nativeEnabled?'':'disabled'}>${cfg?'ویرایش دسترسی':'ثبت برنامه'}</button>${blender&&state.installer?.supported?`<button class="link-btn" type="button" id="install-blender" ${state.nativeEnabled?'':'disabled'}>دانلود نسخهٔ رسمی ←</button>`:''}</div>${blender&&!state.installer?.supported?'<p class="hint">نصب خودکار برای معماری این سرور در دسترس نیست؛ برنامهٔ سازگار را جداگانه نصب و ثبت کنید.</p>':''}</article>`;
  }).join('');
}
async function loadIntegrations(){
  const [res,native,projects]=await Promise.all([api('/api/integrations'),api('/api/native-apps'),api('/api/projects'),state.agents.length?Promise.resolve():loadAgentData()]);
  state.nativeApps=native.apps||[];state.nativeEnabled=!!native.enabled;state.installer=native.installer||null;state.projects=projects.projects||[];
  $('#integration-agents').innerHTML=state.agents.filter(a=>a.status!=='retired').map(a=>`<label><input type="checkbox" name="allowed_agents" value="${esc(a.agent_id)}">${esc(a.name)} · ${esc(a.role)}</label>`).join('');
  $('#integration-list').innerHTML=(res.integrations||[]).map(a=>`<div class="stack-item"><div class="row-between"><b>${esc(a.name)}</b>${statusPill(a.enabled?'active':'paused')}</div><p dir="ltr">${esc(a.url)}</p><p>${esc(a.description)} · ${number((a.allowed_agents||[]).length)} عضو مجاز ${a.has_key?'· دارای کلید':''}</p><div class="button-row"><button class="secondary-btn" data-test-app="${esc(a.app_id)}">تست اتصال</button><button class="secondary-btn danger-btn" data-delete-app="${esc(a.app_id)}">حذف</button></div><div id="app-result-${esc(a.app_id)}"></div></div>`).join('')||empty('link','اتصالی وجود ندارد','یک منبع قابل خواندن اضافه و اعضای مجاز را مشخص کنید.');
  const github=$('#github-agent'), selected=state.toolAgent||github.value;github.innerHTML=toolAgentOptions(selected)||'<option value="">عضو فعالی وجود ندارد</option>';if(selected&&[...github.options].some(o=>o.value===selected))github.value=selected;
  const webAgent=$('#web-agent'), webSelected=state.toolAgent||webAgent.value;
  webAgent.innerHTML=toolAgentOptions(webSelected)||'<option value="">عضو فعالی وجود ندارد</option>';
  if(webSelected&&[...webAgent.options].some(o=>o.value===webSelected))webAgent.value=webSelected;
  if(state.toolAgent){$('#github-query').value=state.agents.find(a=>a.agent_id===state.toolAgent)?.role||'';$('#web-query').value=state.agents.find(a=>a.agent_id===state.toolAgent)?.role||'';state.toolAgent=null;}
  const allowed=state.nativeApps.find(a=>a.app_id==='blender')?.config?.allowed_agents||[], sceneSelect=$('#native-scene-agent'), current=sceneSelect.value;
  sceneSelect.innerHTML=state.agents.filter(a=>a.status==='active'&&allowed.includes(a.agent_id)).map(a=>`<option value="${esc(a.agent_id)}">${esc(a.name)} · ${esc(a.role)}</option>`).join('')||'<option value="">ابتدا دسترسی عضو را ثبت کنید</option>';
  if([...sceneSelect.options].some(o=>o.value===current))sceneSelect.value=current;
  fillSceneProjects();renderNativeApps();
  if(native.authentication_enabled)await loadNativeJobs();else $('#native-job-list').innerHTML=empty('clock','هنوز کاری ثبت نشده','پس از فعال‌کردن ورود، نتیجه‌ها اینجا دیده می‌شوند.');
}
async function showNativeSettings(appId,pathOverride=''){
  const app=state.nativeApps.find(a=>a.app_id===appId);if(!app)return;
  const cfg=app.config||{}, selected=cfg.allowed_agents||[];
  openDialog(`ثبت ${app.name}`,`<form id="native-settings-form" class="dialog-form"><p class="hint">مسیر مطلق فایل اجرایی را روی <b>سرور راوینکا</b> وارد کنید. ثبت یک برنامه، به‌خودی‌خود آن را اجرا نمی‌کند. اثر انگشت فایل ثبت و پیش از اجرا دوباره بررسی می‌شود.</p><label>مسیر فایل اجرایی<input name="path" dir="ltr" required value="${esc(pathOverride||cfg.executable_path||app.detected_path||'')}" placeholder="/usr/bin/blender"></label><label>عضوهای مجاز</label><div class="check-grid">${state.agents.filter(a=>a.status!=='retired').map(a=>`<label><input type="checkbox" name="allowed" value="${esc(a.agent_id)}" ${selected.includes(a.agent_id)?'checked':''}>${esc(a.name)} · ${esc(a.role)}</label>`).join('')}</div><label class="inline-check"><input type="checkbox" name="enabled" ${cfg.enabled!==false?'checked':''}> اتصال فعال باشد</label><div class="info-banner warning">${svg('alert')}<span>${appId==='unity'?'Unity فقط ثبت می‌شود؛ کنترل پروژه یا build هنوز پشتیبانی نشده و فعال‌سازی مجوز جداگانه لازم است.':'Blender یک فرایند واقعی با دسترسی حساب سرور است، نه sandbox. فقط اجرای محدود و تأییدشدهٔ صحنه‌های هندسی پشتیبانی می‌شود.'}</span></div><div class="button-row"><button type="submit" class="primary-btn">ذخیرهٔ مسیر و دسترسی‌ها</button><button type="button" class="secondary-btn" data-close-dialog>انصراف</button></div></form>`);
  $('#native-settings-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f);b.disabled=true;try{
    await api(`/api/native-apps/${encodeURIComponent(appId)}`,{method:'PUT',body:json({executable_path:f.elements.namedItem('path').value.trim(),allowed_agents:$$('input[name=allowed]:checked',f).map(x=>x.value),enabled:f.elements.namedItem('enabled').checked})});
    closeDialog();toast('برنامه و دسترسی‌ها ثبت شدند');await loadIntegrations();
  }catch(err){handleError(err);}finally{b.disabled=false;}});
}
$('#integration-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget,b=$('button[type=submit]',f);b.disabled=true;try{const body={name:f.elements.namedItem('name').value,url:f.elements.namedItem('url').value,description:f.elements.namedItem('description').value,allowed_agents:$$('input[name=allowed_agents]:checked',f).map(x=>x.value)};if(f.elements.namedItem('api_key').value)body.api_key=f.elements.namedItem('api_key').value;await api('/api/integrations',{method:'POST',body:json(body)});f.reset();toast('اتصال اضافه شد');await loadIntegrations();}catch(err){handleError(err);}finally{b.disabled=false;}});
$('#web-research-form').addEventListener('submit',async e=>{e.preventDefault();const agent=$('#web-agent').value,query=$('#web-query').value.trim(),button=$('#web-search');if(!agent||query.length<2)return;button.disabled=true;$('#web-results').innerHTML='<p class="hint">در حال جست‌وجوی وب عمومی...</p>';
  try{const data=await api('/api/tools/web/search',{method:'POST',body:json({agent_id:agent,query})});
    $('#web-results').innerHTML=`<p class="hint">جست‌وجوگر: ${esc(data.provider)} · نتایج عمومی، منبع نامطمئن‌اند و باید راستی‌آزمایی شوند.</p>`+((data.results||[]).map((r,i)=>`<div class="github-item"><a href="${esc(r.url)}" target="_blank" rel="noopener noreferrer" dir="ltr">${esc(r.title||r.url)} ↗</a><p dir="auto">${esc(r.snippet||'بدون گزیده')}</p><div class="button-row"><button class="link-btn" type="button" data-web-read="${esc(r.url)}" data-web-agent="${esc(agent)}">خواندن صفحه</button><button class="link-btn" type="button" data-web-download="${esc(r.url)}" data-web-agent="${esc(agent)}">دریافت فایل</button></div><div id="web-result-${i}"></div></div>`).join('')||'<p class="hint">نتیجه‌ای پیدا نشد؛ عبارت را دقیق‌تر یا انگلیسی امتحان کنید.</p>');
  }catch(err){$('#web-results').textContent=err.message;handleError(err);}finally{button.disabled=false;}
});
$('#web-read').addEventListener('click',async()=>{const agent=$('#web-agent').value,url=$('#web-url').value.trim();if(!agent||!url)return;const button=$('#web-read');button.disabled=true;$('#web-results').textContent='در حال خواندن صفحهٔ وب...';try{const page=await api('/api/tools/web/read',{method:'POST',body:json({agent_id:agent,url})});$('#web-results').innerHTML=`<h4>${esc(page.title||page.url)}</h4><p class="hint" dir="ltr">${esc(page.url)}${page.truncated?' · متن بریده شده':''}</p><div class="report-text" dir="auto">${esc(page.text)}</div>`;}catch(err){$('#web-results').textContent=err.message;handleError(err);}finally{button.disabled=false;}});
$('#web-download').addEventListener('click',async()=>{const agent=$('#web-agent').value,url=$('#web-url').value.trim();if(!agent||!url)return;if(!confirm('فایل از HTTPS عمومی دریافت و روی سرور تا سقف فایل تنظیم‌شده ذخیره شود؟ فایل اجرا نمی‌شود؛ محتوا ممکن است نامطمئن باشد.'))return;await webDownload(url,agent,'#web-results');});
async function webDownload(url,agent,target){const el=typeof target==='string'?$(target):target;try{const file=await api('/api/tools/web/download',{method:'POST',body:json({agent_id:agent,url})});el.innerHTML=`<p class="hint">فایل ذخیره شد: ${esc(file.filename)} · ${number(file.bytes)} بایت · ${esc(file.content_type)}</p>${file.text_preview?`<details><summary>پیش‌نمایش متن استخراج‌شده${file.text_truncated?' (بریده‌شده)':''}</summary><div class="report-text" dir="auto">${esc(file.text_preview)}</div></details>`:'<p class="hint">پیش‌نمایش متنی برای این فایل در دسترس نیست؛ فایل خام اجرا نشده است.</p>'}<button type="button" class="secondary-btn" data-web-file="${esc(file.download_url)}">دریافت نسخهٔ ذخیره‌شده</button>`;}catch(err){el.textContent=err.message;handleError(err);}}
$('#github-agent').addEventListener('change',e=>{$('#github-query').value=state.agents.find(a=>a.agent_id===e.target.value)?.role||'';$('#github-results').innerHTML='';});
$('#github-form').addEventListener('submit',async e=>{e.preventDefault();const b=$('button[type=submit]',e.currentTarget),agent=$('#github-agent').value;if(!agent)return;b.disabled=true;$('#github-results').innerHTML='<p class="hint">در حال جست‌وجو در GitHub...</p>';
  try{const data=await api('/api/tools/github/search',{method:'POST',body:json({agent_id:agent,query:$('#github-query').value.trim()})});
    $('#github-results').innerHTML=`<p class="hint">فعالیت از ${esc(data.since)} · مرتب‌شده با تعداد ستاره؛ محبوبیت و تاریخ، تضمین امنیت یا تناسب نیستند.${data.incomplete?' نتایج ممکن است ناقص باشند.':''}</p>`+((data.results||[]).map((r,i)=>`<div class="github-item"><div class="row-between"><a href="${esc(r.url)}" target="_blank" rel="noopener noreferrer" dir="ltr">${esc(r.repo)} ↗</a><span class="tag">★ ${number(r.stars)}</span></div><p dir="auto">${esc(r.description||'بدون توضیح')}</p><p class="hint" dir="auto">${esc(r.pushed_at||'تاریخ نامشخص')} · ${esc(r.license)}</p><button class="link-btn" type="button" data-github-inspect="${esc(r.repo)}" data-github-agent="${esc(agent)}" data-github-index="${i}">بررسی README توسط عضو ←</button><div id="github-inspect-${i}"></div></div>`).join('')||'<p class="hint">نتیجه‌ای نبود؛ عبارت دیگری، ترجیحاً انگلیسی، امتحان کنید.</p>');
  }catch(err){$('#github-results').textContent=err.message;handleError(err);}finally{b.disabled=false;}
});
$('#native-scene-agent').addEventListener('change',fillSceneProjects);
function showScenePreview(job){
  $('#native-scene-preview').innerHTML=`<div class="scene-preview"><div class="row-between"><b>پیشنهاد آمادهٔ بررسی</b><span class="status-pill warn">${job.simulated?'پیشنهاد آزمایشی':'منتظر تأیید شما'}</span></div><p class="hint" dir="auto">عضو: ${esc(job.agent_id)} · پروژه: ${esc(job.project_id)} · مدل: ${esc(job.provider)} / ${esc(job.model)}</p><p class="hint">این طرح هنوز اجرا نشده است. محتوای دقیق را بررسی کنید:</p><pre dir="ltr">${esc(JSON.stringify(job.scene,null,2))}</pre><button class="primary-btn" type="button" data-run-native="${esc(job.job_id)}">تأیید و اجرای Blender</button></div>`;
}
$('#native-scene-form').addEventListener('submit',async e=>{e.preventDefault();const button=$('#native-prepare');button.disabled=true;$('#native-scene-preview').innerHTML='<p class="hint">عضو در حال تهیهٔ پیشنهاد است...</p>';
  try{const data=await api('/api/native-apps/blender/prepare',{method:'POST',body:json({agent_id:$('#native-scene-agent').value,project_id:$('#native-scene-project').value,brief:$('#native-scene-brief').value.trim()})});
    showScenePreview(data.job);
    await loadNativeJobs();
  }catch(err){$('#native-scene-preview').textContent=err.message;handleError(err);}finally{fillSceneProjects();}
});
async function loadNativeJobs(){
  clearTimeout(nativeJobsTimer);const data=await api('/api/native-apps/jobs');state.nativeJobs=data.jobs||[];
  const labels={prepared:'منتظر تأیید',running:'در حال انجام',completed:'انجام شد',failed:'ناموفق',interrupted:'ناتمام پس از توقف'};
  $('#native-job-list').innerHTML=state.nativeJobs.map(job=>`<div class="stack-item"><div class="row-between"><b>${job.kind==='install'?'نصب Blender':esc(job.scene?.title||'صحنه Blender')}</b><span class="status-pill ${job.status==='completed'?'good':job.status==='failed'||job.status==='interrupted'?'bad':'warn'}">${esc(labels[job.status]||job.status)}</span></div><p dir="auto">${esc(job.agent_id||'')} ${job.project_id?' · '+esc(job.project_id):''} ${job.simulated?' · پیشنهاد آزمایشی':''}</p>${job.manager_review?`<p class="hint">بررسی دانلود: ${esc(job.manager_review.manager_id)} · ${esc(job.manager_review.verdict)}${job.manager_review.simulated?' · آزمایشی':''} · ${esc(job.manager_review.reason)}</p>`:''}${job.status==='running'?`<p class="hint">${job.stage==='extracting'?'در حال بازکردن فایل تأییدشده...':'در حال انجام؛ این کار ممکن است چند دقیقه طول بکشد.'}</p>`:''}${job.error?`<p class="hint" dir="auto">${esc(job.error)}</p>`:''}${job.installed_path?`<p class="hint" dir="ltr">${esc(job.installed_path)}</p><button type="button" class="link-btn" data-native-installed="${esc(job.job_id)}">ثبت این برنامه و انتخاب اعضا ←</button>`:''}${job.status==='prepared'?`<button type="button" class="secondary-btn" data-preview-native="${esc(job.job_id)}">بررسی پیشنهاد</button>`:''}${(job.files||[]).map(name=>`<button type="button" class="secondary-btn" data-download-native="${esc(job.job_id)}" data-native-file="${esc(name)}">دریافت ${esc(name)}</button>`).join(' ')}</div>`).join('')||empty('clock','هنوز کاری ثبت نشده','پس از نصب یا اجرای تأییدشده، نتیجه در اینجا دیده می‌شود.');
  if(state.view==='integrations'&&state.nativeJobs.some(j=>j.status==='running'))nativeJobsTimer=setTimeout(()=>loadNativeJobs().catch(handleError),3000);
}
$('#refresh-native-jobs').addEventListener('click',()=>loadNativeJobs().catch(handleError));
async function downloadNative(jobId,filename){
  const headers={};if(state.token)headers['X-Founder-Token']=state.token;
  const response=await fetch(`/api/native-apps/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(filename)}`,{headers});if(!response.ok)throw new Error('فایل در دسترس نیست یا ورود مدیر منقضی شده است.');
  const blob=await response.blob(), url=URL.createObjectURL(blob), link=document.createElement('a');link.href=url;link.download=filename;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
}
/* Usage in Settings: HTTP body bytes are measured separately from tokens. */
const megabytes = bytes => new Intl.NumberFormat('fa-IR',{minimumFractionDigits:3,maximumFractionDigits:3}).format(Number(bytes||0)/1000000);
const networkLabels={model:'درخواست‌های مدل',model_discovery:'فهرست مدل‌ها',integrations:'اتصال‌های داده',github_discovery:'جست‌وجوی GitHub',workspace_bridge:'پل Workspace',openagents_bridge:'پل شبکه',embeddings:'بردارسازی',native_download:'دانلود برنامه'};
const resourceReasons={cpu_limit:'CPU به حد تعیین‌شده رسیده',cpu_measurement_unknown:'اندازه‌گیری CPU کامل نیست',memory_limit:'حافظه به حد تعیین‌شده رسیده',memory_measurement_unknown:'اندازه‌گیری حافظه کامل نیست',disk_reserve:'فضای آزاد دیسک کمتر از حد است',disk_measurement_unknown:'فضای دیسک قابل اندازه‌گیری نیست',network_limit:'حجم ثبت‌شدهٔ ۲۴ ساعت به حد رسیده',network_measurement_unknown:'حجم ثبت‌شده قابل اندازه‌گیری نیست'};
const resourceNumber=n=>n==null?'—':new Intl.NumberFormat('fa-IR',{maximumFractionDigits:1}).format(n);
const resourceMib=n=>n==null?'—':`${resourceNumber(n/1048576)} MiB`;
function renderResources(data, hydrate=false){
  resourceStatus=data;const s=data.sample||{},p=data.limits||{},h=data.hard||{}, cpu=h.cpu||{},mem=h.memory||{};
  const gate=$('#resource-gate-status');gate.className='status-pill '+(data.blocked?'warn':'good');gate.textContent=data.blocked?'کار جدید در انتظار منابع':'آمادهٔ دریافت کار';
  const stats=[['CPU راوینکا',s.cpu_percent==null?'در حال نمونه‌برداری':`${resourceNumber(s.cpu_percent)}٪`,`${number(s.logical_cpus)} هستهٔ منطقی در دسترس`],
    ['RAM راوینکا',resourceMib(s.rss_bytes),s.rss_percent_of_host_ram==null?'اندازه‌گیری نامشخص':`${resourceNumber(s.rss_percent_of_host_ram)}٪ از حافظهٔ فیزیکی`],
    ['فضای آزاد محل داده',resourceMib(s.disk_free_bytes),`از ${resourceMib(s.disk_total_bytes)} کل فضای دیسک`],
    ['HTTP ثبت‌شده · ۲۴ ساعت',resourceMib(s.recorded_http_24h_bytes),`${number(s.processes)} پردازش${s.incomplete?' · نمونه ناقص':''}`]];
  $('#resource-metrics').innerHTML=stats.map(([a,b,c])=>`<div class="resource-stat"><span>${esc(a)}</span><b dir="auto">${esc(b)}</b><small>${esc(c)}</small></div>`).join('');
  const requestedCpu=p.hard_enabled&&p.cpu_percent!=null,requestedMem=p.hard_enabled&&(p.memory_mib!=null||p.memory_percent!=null);
  const hardLine=(name,requested,active,effective,unit)=>`${name}: ${requested?(active?'حد محلی خوانده و تأیید شد':'اعمال یا تأیید نشده'): 'سقفی درخواست نشده'}${effective!=null?` · حد محلی خوانده‌شده ${resourceNumber(effective)} ${unit}`:''}`;
  const priorMem=mem.effective_bytes==null?null:mem.effective_bytes/1048576;
  const blocked=data.blocked?`<div><b>علت انتظار:</b> ${esc((data.blocked_reasons||[]).map(x=>resourceReasons[x]||x).join('، '))}</div>`:'';
  const guidance=h.backend==='linux_cgroup_v2'&&h.message?'در لینوکس، سقف سخت به cgroup v2 اختصاصی و دسترسی تنظیم‌شده نیاز دارد. ':'';
  $('#resource-hard-status').innerHTML=`${blocked}<div><b>سقف سخت سیستم‌عامل</b> · ${esc(hardLine('CPU',requestedCpu,cpu.active,cpu.effective_percent,'٪'))} · ${esc(hardLine('RAM',requestedMem,mem.active,priorMem,'MiB'))}</div>${h.message?`<div>${esc(guidance)}جزئیات: <span dir="ltr">${esc(h.message)}</span></div>`:''}<div>خواندن حد محلی، وجود محدودیت سخت‌گیرانه‌ترِ میزبان یا والد را رد نمی‌کند. در ویندوز نرخ CPU ممکن است تابع Job والد باشد. RAM سخت در ویندوز حافظهٔ متعهدشده و در لینوکس حافظهٔ cgroup است، نه RSS بالا.</div>`;
  const defaults=data.project_budget_defaults||{},server=data.server_budget_limits||{},direct=data.direct_budget_tokens||{};
  if(state.config)state.config.direct_budget_tokens=direct;
  $('#resource-project-defaults').textContent=`بودجهٔ مؤثر پروژهٔ تازه: ${number(defaults.max_turns)} نوبت، ${number(defaults.max_tokens)} توکن، ${number(defaults.max_seconds)} ثانیه و ${number(defaults.max_rounds)} دور. سقف سرور: ${number(server.max_turns)} نوبت و ${number(server.max_tokens)} توکن.`;
  $('#resource-direct-defaults').textContent=`بودجهٔ فعلی: آزمون مجدد ${number(direct.readiness)}، مشاوره ${number(direct.consult)}، اتاق ${number(direct.room)} و پاسخ چندعضوی ${number(direct.multi_recipient)} توکن؛ سقف سرور ${number(server.max_tokens)} توکن.`;
  if(hydrate){const f=$('#resource-form'),set=(name,value)=>{f.elements.namedItem(name).value=value==null?'':String(value);};
    set('cpu_percent',p.cpu_percent);set('memory_unit',p.memory_percent!=null?'percent':'mib');set('memory_value',p.memory_percent??p.memory_mib);
    for(const key of ['disk_min_free_mib','network_24h_mib','project_max_rounds','project_max_turns','project_max_tokens','project_max_seconds','direct_max_tokens'])set(key,p[key]);
    f.elements.namedItem('hard_enabled').checked=p.hard_enabled!==false;resourceHydrated=true;
  }
}
async function loadResources(hydrate=false){if(resourceSaving)return;const version=++resourceLoadVersion,data=await api('/api/resources');if(version!==resourceLoadVersion||state.view!=='usage')return;renderResources(data,hydrate);}
function scheduleResources(){clearTimeout(resourceTimer);if(state.view!=='usage')return;resourceTimer=setTimeout(async()=>{try{await loadResources(false);}catch(e){$('#resource-gate-status').textContent='اندازه‌گیری در دسترس نیست';}scheduleResources();},3000);}
$('#resource-form').addEventListener('submit',async event=>{
  event.preventDefault();if(resourceSaving)return;const f=event.currentTarget,el=n=>f.elements.namedItem(n),val=n=>el(n).value===''?null:Number(el(n).value),unit=el('memory_unit').value,memory=val('memory_value');
  if(memory!=null&&((unit==='mib'&&(!Number.isInteger(memory)||memory<128))||(unit==='percent'&&(memory<1||memory>100)))){toast('حد حافظه باید حداقل ۱۲۸ MiB به‌صورت عدد صحیح، یا بین ۱ تا ۱۰۰ درصد باشد.',true);return;}
  const payload={cpu_percent:val('cpu_percent'),memory_mib:unit==='mib'?memory:null,memory_percent:unit==='percent'?memory:null,hard_enabled:el('hard_enabled').checked,
    disk_min_free_mib:val('disk_min_free_mib'),network_24h_mib:val('network_24h_mib'),project_max_rounds:val('project_max_rounds'),project_max_turns:val('project_max_turns'),project_max_tokens:val('project_max_tokens'),project_max_seconds:val('project_max_seconds'),direct_max_tokens:val('direct_max_tokens')};
  const previous=resourceStatus?.limits||{};if(payload.hard_enabled&&memory!=null&&(previous.memory_mib!==payload.memory_mib||previous.memory_percent!==payload.memory_percent||!previous.hard_enabled)){
    if(!window.confirm('سقف سخت حافظه ممکن است باعث خطا یا توقف برنامه شود. ادامه می‌دهید؟'))return;
  }
  if(resourceStatus&&previous.direct_max_tokens!==payload.direct_max_tokens){const cap=resourceStatus.server_budget_limits?.max_tokens??0,old=resourceStatus.direct_budget_tokens||{};
    const next=(fallback)=>Math.min(payload.direct_max_tokens??fallback,cap);
    if((next(20000)>(old.consult??0)||next(30000)>(old.readiness??0)||next(60000)>(old.multi_recipient??0))&&!window.confirm('افزایش بودجهٔ عملیات مستقیم می‌تواند مصرف توکن و هزینه را بیشتر کند. ذخیره شود؟'))return;
  }
  resourceSaving=true;++resourceLoadVersion;$$('input,select,button',f).forEach(x=>x.disabled=true);$('#resource-save-status').textContent='در حال ذخیره و بررسی سقف سخت…';
  try{const data=await api('/api/resources/limits',{method:'PUT',body:json(payload)});renderResources(data,true);$('#resource-save-status').textContent='ذخیره شد؛ وضعیت اجرای سخت را در بالا بررسی کنید.';toast('محدودیت‌ها ذخیره شد.');}
  catch(e){$('#resource-save-status').textContent='ذخیره انجام نشد.';handleError(e);}finally{resourceSaving=false;$$('input,select,button',f).forEach(x=>x.disabled=false);scheduleResources();}
});
async function loadUsage(){
  const [data, roster]=await Promise.all([api('/api/usage/overview'),api('/api/agents?include_retired=true')]);
  const u=data.tokens||{}, net=data.network||{}, total=(u.tokens_in||0)+(u.tokens_out||0), bytes=(net.sent_bytes||0)+(net.received_bytes||0);
  const metrics=[['bolt','lilac','کل توکن ثبت‌شده',number(total),`${number(u.calls)} فراخوانی`],
    ['arrow','mint','توکن ورودی',number(u.tokens_in),'گزارش ارائه‌دهنده یا برآورد'],
    ['spark','blue','توکن خروجی',number(u.tokens_out),'گزارش ارائه‌دهنده یا برآورد'],
    ['link','peach','حجم HTTP ثبت‌شده',net.transfers?`${megabytes(bytes)} MB`:'—',`${number(bytes)} بایت اندازه‌گیری‌شده`]];
  $('#usage-summary').innerHTML=metrics.map(([icon,color,label,value,foot])=>`<div class="metric"><div class="metric-top"><span class="metric-icon ${color}">${svg(icon)}</span></div><h3>${esc(label)}</h3><div class="metric-value">${esc(value)}</div><div class="metric-foot">${esc(foot)}</div></div>`).join('');
  $('#usage-network-since').textContent=net.first_recorded_at?`اولین انتقال ثبت‌شده: ${new Date(net.first_recorded_at*1000).toLocaleString('fa-IR')} · ${number(net.transfers)} انتقال · ${number(net.partial_transfers)} انتقال ناقص`:'هنوز انتقال قابل‌اندازه‌گیری ثبت نشده است؛ دادهٔ گذشته نامشخص است.';
  $('#usage-network').innerHTML=`<p class="hint">ارسال: ${megabytes(net.sent_bytes)} MB (${number(net.sent_bytes)} بایت) · دریافت: ${megabytes(net.received_bytes)} MB (${number(net.received_bytes)} بایت)</p>`+Object.entries(net.by_category||{}).map(([k,v])=>`<div class="report-line"><b>${esc(networkLabels[k]||k)}</b> · ${megabytes((v.sent_bytes||0)+(v.received_bytes||0))} MB · ${number(v.transfers)} انتقال${v.partial_transfers?` · ${number(v.partial_transfers)} ناقص`:''}</div>`).join('');
  const agents=roster.agents||[], rows=data.agents||{}, network=net.by_agent||{}, byId=Object.fromEntries(agents.map(a=>[a.agent_id,a]));
  const ids=[...new Set([...agents.map(a=>a.agent_id),...Object.keys(rows),...Object.keys(network)])];
  const assignedCalls=Object.values(rows).reduce((sum,x)=>sum+(x.calls||0),0), assignedTokens=Object.values(rows).reduce((sum,x)=>sum+(x.tokens_in||0)+(x.tokens_out||0),0);
  const assignedBytes=Object.values(network).reduce((sum,x)=>sum+(x.sent_bytes||0)+(x.received_bytes||0),0), assignedTransfers=Object.values(network).reduce((sum,x)=>sum+(x.transfers||0),0);
  const unassigned=`<p class="hint">بدون انتساب به عضو: ${number(Math.max(0,total-assignedTokens))} توکن در ${number(Math.max(0,(u.calls||0)-assignedCalls))} فراخوانی · ${megabytes(Math.max(0,bytes-assignedBytes))} MB در ${number(Math.max(0,(net.transfers||0)-assignedTransfers))} انتقال ثبت‌شده. این بخش شامل آزمایش‌های عمومی و انتقال‌های فاقد شناسه است.</p>`;
  $('#usage-agents').innerHTML=(ids.length?`<div class="table-wrap"><table><thead><tr><th>عضو</th><th>ورودی</th><th>خروجی</th><th>کل توکن</th><th>حجم ثبت‌شده</th><th>فراخوانی</th><th>هزینهٔ شناخته‌شده</th></tr></thead><tbody>${ids.map(id=>{const a=byId[id], x=rows[id]||{}, n=network[id]||{};return `<tr><td>${a?`<button type="button" class="link-btn" data-agent-desk="${esc(id)}">${esc(a.name)}</button>`:'عضو حذف‌شده'}<span class="table-sub" dir="ltr">${esc(id)}</span></td><td>${number(x.tokens_in)}</td><td>${number(x.tokens_out)}</td><td>${number((x.tokens_in||0)+(x.tokens_out||0))}</td><td>${n.transfers?megabytes((n.sent_bytes||0)+(n.received_bytes||0))+' MB':'—'}</td><td>${number(x.calls)}</td><td dir="ltr">$${Number(x.cost_usd||0).toFixed(6)}${x.unknown_cost_calls?' + ?':''}</td></tr>`;}).join('')}</tbody></table></div>`:'<p class="hint">عضوی ثبت نشده است.</p>')+unassigned;
  $('#usage-limits').textContent=`${costSummary(u)} · ${number(u.estimated_calls)} فراخوانی دارای توکن تخمینی · ${number(u.simulated_calls)} فراخوانی آزمایشی. توکن فقط برای فراخوانی‌های ثبت‌شدهٔ مدل گفتگوست و توکن بردارسازی یا سرویس‌های دیگر را شامل نمی‌شود. اعداد برای حسابرسی و قبض قطعی نیستند؛ داده‌های ثبت‌نشده، خطا یا قطع ممکن است مصرف نامعلوم داشته باشند.`;
  await loadResources(!resourceHydrated);scheduleResources();
}
$('#refresh-usage').addEventListener('click',()=>loadUsage().catch(handleError));

// Do not let an in-flight reload overwrite edits or apply an older response
// after a newer one. The form remains unavailable through the save/reload cycle.
let modelLoadVersion=0, modelLoading=false, modelSaving=false, sharedModelDiscovery=null;
$('#model-network-controls').innerHTML=modelNetworkFields(false);
const sharedModelNetwork=setupModelNetwork($('#model-form'),null);
function updateModelFormBusy(){const f=$('#model-form'),busy=modelLoading||modelSaving;
  f.setAttribute('aria-busy',String(busy)); $$('input,select,button',f).forEach(el=>el.disabled=busy);
}
async function loadModels(){const version=++modelLoadVersion, f=$('#model-form');modelLoading=true;sharedModelDiscovery?.invalidate('فهرست را با تنظیمات این فرم دریافت کنید.');updateModelFormBusy();
  try{const [data]=await Promise.all([api('/api/model/shared'),loadProviderPresets()]);if(version!==modelLoadVersion)return;const cfg=data.effective;
    const provider=f.elements.namedItem('provider');provider.innerHTML=providerOptions(cfg.provider).map(([v,l])=>`<option value="${esc(v)}">${esc(l)}</option>`).join('');provider.value=cfg.provider;f.elements.namedItem('model').value=cfg.model;f.elements.namedItem('base_url').value=cfg.base_url||state.providers.find(p=>p.id===cfg.provider)?.base_url||'';f.elements.namedItem('temperature').value=data.configured.temperature??'';f.elements.namedItem('max_tokens').value=data.configured.max_tokens??'';f.elements.namedItem('context_window').value=data.configured.context_window??'';f.elements.namedItem('api_key').value='';f.elements.namedItem('clear_api_key').checked=false;f.elements.namedItem('apply_to_all').checked=data.shared_model_for_all!==false;sharedModelNetwork.setRoute(data.configured.network_route);
    $('#model-scope-status').textContent=data.shared_model_for_all===true?'وضعیت ذخیره‌شده: مشترک برای همه فعال است.':data.shared_model_for_all===false?'وضعیت ذخیره‌شده: تنظیم اختصاصی اعضا می‌تواند فعال باشد.':'تنظیم قدیمی حفظ شده است؛ برای اعمال مشترک به همه، گزینه را روشن بگذارید و ذخیره کنید.';
    $('#model-effective-output').textContent=`سقف فعلی مدل مشترک: ${number(data.effective_output_tokens)} توکن. کادر خالی از پیش‌فرض سرور استفاده می‌کند.`;
    $('#model-warning').innerHTML=modelNotice(data.simulated)+(!data.authentication_enabled?`<div class="info-banner warning">${svg('alert')}<span>ورود مدیر فعال نیست؛ برای امنیت، ذخیره کلید API غیرفعال است. در راه‌اندازی شخصی COMPANY_REQUIRE_FOUNDER_TOKEN را فعال کنید.</span></div>`:'');
    $('#model-test-result').innerHTML=`<p class="hint">${data.has_shared_key?'کلید مشترک تنظیم شده است.':'کلید مشترکی ذخیره نشده است.'}</p>`;
    renderModelKeyHint($('#model-form').elements.namedItem('provider').value);
  }catch(err){if(version===modelLoadVersion)throw err;}
  finally{if(version===modelLoadVersion){modelLoading=false;updateModelFormBusy();}}
}
$('#model-provider').addEventListener('change',e=>applyProviderPreset($('#model-form'),e.target.value));
$('#detect-local-models')?.addEventListener('click',e=>detectLocalModels(e.currentTarget,'#model-local-status'));
sharedModelDiscovery=setupModelDiscovery($('#model-form'),null,$('#discover-models'),$('#model-discovered'),$('#model-discovery-status'),$('#model-free-only'));
$('#model-form').addEventListener('submit',async e=>{e.preventDefault();if(modelLoading||modelSaving)return;const f=e.currentTarget;modelSaving=true;updateModelFormBusy();try{const temperature=f.elements.namedItem('temperature').value,maxTokens=f.elements.namedItem('max_tokens').value,contextWindow=f.elements.namedItem('context_window').value;const body={provider:f.elements.namedItem('provider').value,model:f.elements.namedItem('model').value,base_url:f.elements.namedItem('base_url').value||null,network_route:selectedModelNetworkRoute(f),temperature:temperature===''?null:Number(temperature),max_tokens:maxTokens===''?null:Number(maxTokens),context_window:contextWindow===''?null:Number(contextWindow),clear_api_key:f.elements.namedItem('clear_api_key').checked,apply_to_all:f.elements.namedItem('apply_to_all').checked};if(f.elements.namedItem('api_key').value)body.api_key=f.elements.namedItem('api_key').value;await api('/api/model/shared',{method:'PUT',body:json(body)});f.elements.namedItem('api_key').value='';state.config=await api('/api/config');updateModelBadge();toast(body.apply_to_all?'مدل مشترک برای همهٔ اعضا ذخیره شد':'مدل مشترک ذخیره شد؛ تنظیمات اختصاصی اعضا فعال‌اند');await loadModels();}catch(err){handleError(err);}finally{modelSaving=false;updateModelFormBusy();}});
async function testModel(agentId=null,target='#model-test-result'){const el=$(target);if(el)el.innerHTML='<p class="hint">در حال بررسی اتصال...</p>';try{const data=await api('/api/model/test',{method:'POST',body:json({agent_id:agentId})});
  const failure=data.output_truncated?`پاسخ تست در سقف ${number(data.max_output_tokens)} توکن ناقص ماند. سقف و محدودیت مدل را بررسی کنید؛ آزمون دوباره ممکن است هزینه داشته باشد.`:data.provider==='arena'&&data.error==='HTTP 402'?arenaFundingHint(data.error_code):'اتصال ناموفق: '+(data.error||'خطای نامشخص');
  if(el)el.innerHTML=`<div class="info-banner ${data.ok?'':'warning'}">${svg(data.ok?'check':'alert')}<span>${data.ok?(data.simulated?'موتور آزمایشی پاسخ داد؛ این مدل واقعی نیست.':'اتصال مدل موفق بود.'):esc(failure)} ${data.ok?`<br><span dir="auto">${esc(data.response)}</span>`:''}</span></div>`;}catch(err){if(el)el.textContent=err.message;handleError(err);}}
$('#test-model').addEventListener('click',()=>testModel());
async function loadNetwork(){const [status,ws]=await Promise.all([api('/api/openagents/status'),api('/api/openagents/workspace/status')]);$('#oa-status').textContent=status.reachable?'شبکه در دسترس است':'در دسترس نیست';$('#oa-status').className='status-pill '+(status.reachable?'good':'warn');$('#oa-info').innerHTML=`<div class="stack-item"><b>آدرس سمت سرور</b><p dir="ltr">${esc(status.base_url)}</p>${status.error?`<p dir="ltr">${esc(platformText(status.error))}</p>`:''}${status.reachable?`<p>${number(status.network?.agent_count||0)} ایجنت به شبکهٔ همکاری متصل است. اعضای تعریف‌شده در شرکت لزوماً فرآیندهای متصل به شبکه نیستند.</p>`:''}</div>`;$('#ws-status').textContent=!ws.enabled?'غیرفعال':ws.reachable?'در دسترس':'اتصال ناموفق';$('#ws-status').className='status-pill '+(ws.reachable?'good':'warn');$('#ws-info').innerHTML=`<div class="stack-item"><p>${ws.enabled&&ws.configured?'همگام‌سازی دوره‌ای پروژه‌ها تنظیم شده است.':'برای اتصال، تنظیمات Workspace را در سرور فعال کنید.'}</p>${ws.error?`<p dir="ltr">${esc(platformText(ws.error))}</p>`:''}${ws.mirror?.last_error?`<p dir="ltr">${esc(platformText(ws.mirror.last_error))}</p>`:''}${ws.mirror?.last_result?`<p>آخرین رشته: <span dir="ltr">${esc(ws.mirror.last_result.channel)}</span></p>`:''}<p>${ws.autonomous_workspace_agents?'عامل‌های Workspace در حالت آزمایشی آماده‌اند.':'اجرای عامل‌های Workspace غیرفعال یا تنظیم‌نشده است.'} ${number((ws.running_agent_projects||[]).length)} پروژهٔ در حال اجرا</p>${ws.agents_enabled&&ws.agents_error?`<p dir="ltr">${esc(platformText(ws.agents_error))}</p>`:''}</div>`;}
$('#ws-sync').addEventListener('click',async()=>{if(!state.projectId){toast('ابتدا یک پروژه را در اتاق گفتگو انتخاب کنید.',true);return;}try{const r=await api(`/api/projects/${encodeURIComponent(state.projectId)}/workspace/sync`,{method:'POST'});toast(`رونوشت: ${number(r.exported)} پیام و ${number(r.files)} فایل ارسال شد.`);await loadNetwork();}catch(err){handleError(err);}});
$('#oa-sync').addEventListener('click',async()=>{try{const r=await api('/api/openagents/sync',{method:'POST'});toast(r.synced?'همگام‌سازی انجام شد':`همگام نشد: ${platformText(r.reason||'شبکه را بررسی کنید')}`,!r.synced);await loadNetwork();}catch(err){handleError(err);}});

/* Delegation, live stream and authentication */
document.addEventListener('input',e=>{const range=e.target.closest('[data-creativity]');if(range){const label=document.getElementById('creativity-'+range.dataset.creativity);if(label)label.textContent=number(range.value)+'٪';}});
document.addEventListener('change',async e=>{const toggle=e.target.closest('[data-toggle-agent]');if(toggle){const on=toggle.checked;toggle.disabled=true;try{await changeAgentStatus(toggle.dataset.toggleAgent,on);}catch(err){toggle.checked=!on;handleError(err);}finally{toggle.disabled=false;}return;}
  const range=e.target.closest('[data-creativity]');if(range){try{await api(`/api/agents/${encodeURIComponent(range.dataset.creativity)}/settings`,{method:'PATCH',body:json({creativity:Number(range.value)/100})});toast('میزان خلاقیت ذخیره شد');}catch(err){handleError(err);await loadAgents();}}
});
document.addEventListener('click',async e=>{const nav=e.target.closest('[data-view]');if(nav){await setView(nav.dataset.view);return;}if(e.target.closest('[data-close-dialog]')){closeDialog();return;}
  const action=e.target.closest('[data-action]')?.dataset.action;if(action){if(action==='new-project'){if(!state.agents.length)await loadAgentData();showProjectDialog();}else await setView(action);return;}
  const unitRoom=e.target.closest('[data-unit-room]')?.dataset.unitRoom;if(unitRoom){state.roomId=unitRoom;await loadRooms();return;}
  const room=e.target.closest('[data-room]')?.dataset.room;if(room){await openRoom(room);return;}
  const webRead=e.target.closest('[data-web-read]');if(webRead){const agent=webRead.dataset.webAgent,url=webRead.dataset.webRead,result=webRead.parentElement.nextElementSibling;webRead.disabled=true;if(result)result.textContent='در حال خواندن صفحه...';try{const page=await api('/api/tools/web/read',{method:'POST',body:json({agent_id:agent,url})});if(result)result.innerHTML=`<h4>${esc(page.title||page.url)}</h4><div class="report-text" dir="auto">${esc(page.text)}${page.truncated?'…':''}</div>`;}catch(err){if(result)result.textContent=err.message;handleError(err);}finally{webRead.disabled=false;}return;}
  const webDl=e.target.closest('[data-web-download]');if(webDl){if(!confirm('فایل از HTTPS عمومی دریافت و روی سرور تا سقف فایل تنظیم‌شده ذخیره شود؟ فایل اجرا نمی‌شود؛ محتوا ممکن است نامطمئن باشد.'))return;webDl.disabled=true;try{await webDownload(webDl.dataset.webDownload,webDl.dataset.webAgent,webDl.parentElement.nextElementSibling);}finally{webDl.disabled=false;}return;}
  const webFile=e.target.closest('[data-web-file]');if(webFile){webFile.disabled=true;try{const headers={};if(state.token)headers['X-Founder-Token']=state.token;const response=await fetch(webFile.dataset.webFile,{headers});if(!response.ok)throw new Error(`خطای دریافت فایل ${response.status}`);const blob=await response.blob(),link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download='research-download';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);}catch(err){handleError(err);}finally{webFile.disabled=false;}return;}
  const output=e.target.closest('[data-stage-output]')?.dataset.stageOutput;if(output&&state.projectId){try{await showStageOutput(state.projectId,output);}catch(err){handleError(err);}return;}
  const report=e.target.closest('[data-report]')?.dataset.report;if(report){try{await showReport(report);}catch(err){handleError(err);}return;}
  const studyId=e.target.closest('button[data-study-id]')?.dataset.studyId;if(studyId){try{await showDocumentStudy(studyId);}catch(err){handleError(err);}return;}
  const studyDoc=e.target.closest('[data-study-doc]');if(studyDoc){try{await createDocumentStudy(studyDoc.dataset.studyDoc,studyDoc.dataset.studyAgent);}catch(err){handleError(err);}return;}
  const retry=e.target.closest('[data-readiness-retry]');if(retry){const section=retry.closest('.readiness-section'),selected=section?.querySelector('[data-readiness-timeout]')?.value||'',split=!!section?.querySelector('[data-readiness-split]')?.checked;
    if(!confirm(`آزمون این عضو با مدل ذخیره‌شده دوباره اجرا شود؟ ${selected?'مهلت هر فراخوانی '+number(selected)+' ثانیه، محدود به سقف کل سرور. ':''}حداکثر ${split?'۶':'۲'} فراخوانی و احتمال هزینه دارد؛ تغییرهای ذخیره‌نشدهٔ فرم از دست می‌روند.`))return;
    const id=retry.dataset.readinessRetry,payload={};if(selected)payload.model_timeout_seconds=Number(selected);if(split)payload.split_questions=true;retry.disabled=true;try{await api(`/api/agents/${encodeURIComponent(id)}/readiness/retry`,{method:'POST',body:json(payload)});toast('نتیجهٔ آزمون ثبت شد');}catch(err){handleError(err);}finally{try{await showAgent(id);}catch(err){handleError(err);}}return;}
  const agentDesk=e.target.closest('[data-agent-desk]')?.dataset.agentDesk;if(agentDesk){try{await showAgentDesk(agentDesk);}catch(err){handleError(err);}return;}
  const agent=e.target.closest('[data-agent]')?.dataset.agent;if(agent){try{await showAgent(agent);}catch(err){handleError(err);}return;}
  const agentTools=e.target.closest('[data-agent-tools]')?.dataset.agentTools;if(agentTools){closeDialog();state.toolAgent=agentTools;await setView('integrations');return;}
  const nativeConfig=e.target.closest('[data-native-config]')?.dataset.nativeConfig;if(nativeConfig){await showNativeSettings(nativeConfig);return;}
  const installed=e.target.closest('[data-native-installed]')?.dataset.nativeInstalled;if(installed){const job=state.nativeJobs.find(j=>j.job_id===installed);if(job?.installed_path)await showNativeSettings('blender',job.installed_path);return;}
  const install=e.target.closest('#install-blender');if(install){if(!confirm('نسخهٔ رسمی Blender پس از بررسی ایجنت مدیرعامل دانلود و در پوشهٔ سرور نصب شود؟ این دانلود چندصد مگابایت است؛ نظر ایجنت تضمین امنیت نیست.'))return;install.disabled=true;try{await api('/api/native-apps/blender/install',{method:'POST',body:json({confirmed:true})});toast('نصب آغاز شد؛ وضعیت را پایین صفحه دنبال کنید.');await loadNativeJobs();}catch(err){handleError(err);}finally{install.disabled=false;}return;}
  const inspect=e.target.closest('[data-github-inspect]');if(inspect){const target=document.getElementById('github-inspect-'+inspect.dataset.githubIndex);if(!target)return;inspect.disabled=true;target.textContent='عضو در حال بررسی README است...';try{const r=await api('/api/tools/github/inspect',{method:'POST',body:json({agent_id:inspect.dataset.githubAgent,repo:inspect.dataset.githubInspect})});target.innerHTML=`<div class="github-analysis"><b>${r.simulated?'بررسی آزمایشی':'نظر مدل؛ تأییدنشده'}</b><p dir="auto">${esc(r.assessment)}</p><ul dir="auto">${(r.risks||[]).map(x=>`<li>${esc(x)}</li>`).join('')}</ul><p class="hint">مخزن نصب، اجرا یا ممیزی امنیتی نشده است.</p><details><summary>بخشی از README ${r.repository.readme_truncated?'(ناقص)':''}</summary><pre dir="auto">${esc(r.repository.readme_excerpt)}</pre></details></div>`;}catch(err){target.textContent=err.message;handleError(err);}finally{inspect.disabled=false;}return;}
  const preview=e.target.closest('[data-preview-native]')?.dataset.previewNative;if(preview){const job=state.nativeJobs.find(j=>j.job_id===preview);if(job){showScenePreview(job);$('#native-scene-preview').scrollIntoView({behavior:'smooth',block:'center'});}return;}
  const run=e.target.closest('[data-run-native]');if(run){if(!confirm('صحنهٔ بررسی‌شده با Blender روی سرور اجرا شود؟ برنامه با دسترسی حساب سرور کار می‌کند و sandbox نیست.'))return;run.disabled=true;try{await api(`/api/native-apps/jobs/${encodeURIComponent(run.dataset.runNative)}/run`,{method:'POST',body:json({confirmed:true})});toast('اجرای تأییدشده آغاز شد.');$('#native-scene-preview').innerHTML='';await loadNativeJobs();}catch(err){handleError(err);}finally{run.disabled=false;}return;}
  const download=e.target.closest('[data-download-native]');if(download){try{await downloadNative(download.dataset.downloadNative,download.dataset.nativeFile);}catch(err){handleError(err);}return;}
  const testAgent=e.target.closest('[data-test-agent]')?.dataset.testAgent;if(testAgent){await testModel(testAgent,'#agent-test-result');return;}
  const rollback=e.target.closest('[data-rollback-id]');if(rollback&&confirm('آخرین تغییر روش کار این عضو بازگردانده شود؟ تغییرات ذخیره‌نشدهٔ فرم از دست می‌رود.')){try{const id=rollback.dataset.rollbackAgent;await api(`/api/agents/${encodeURIComponent(id)}/rollback/${encodeURIComponent(rollback.dataset.rollbackId)}`,{method:'POST'});toast('آخرین تغییر بازگردانده شد');await showAgent(id);}catch(err){handleError(err);}return;}
  const projectControl=e.target.closest('[data-project-pause],[data-project-resume]');if(projectControl){
    const pausing=projectControl.hasAttribute('data-project-pause'),id=projectControl.dataset.projectPause||projectControl.dataset.projectResume;
    if(!id||projectControl.disabled)return;
    if(pausing&&!confirm('پروژه موقتاً متوقف می‌شود و قابل ادامه است. فراخوانی مدلی که همین حالا ارسال شده ممکن است اول تمام شود و هزینه داشته باشد. لغو دائمی دکمهٔ جداگانه دارد.'))return;
    const fromDialog=!!projectControl.closest('#dialog');projectControl.disabled=true;
    try{
      await api(`/api/projects/${encodeURIComponent(id)}/${pausing?'pause':'resume'}`,{method:'POST'});
      toast(pausing?'پروژه موقتاً متوقف شد؛ برای ادامه از «ادامهٔ پروژه» استفاده کنید.':'ادامهٔ پروژه از سر گرفته شد.');
      await loadView();
      if(fromDialog&&$('#dialog').open)await showReport(id);
    }catch(err){handleError(err);}
    finally{projectControl.disabled=false;}return;
  }
  const cancelButton=e.target.closest('[data-cancel]');if(cancelButton){

    const id=cancelButton.dataset.cancel;if(!id||cancelButton.disabled)return;
    if(!confirm('این پروژه برای همیشه لغو شود؟ قابل ادامه یا راه‌اندازی مجدد نیست و تأییدهای معلق لغو می‌شوند. برای توقف موقت و ادامهٔ بعدی از دکمهٔ جداگانهٔ «توقف موقت» استفاده کنید. درخواست ارسال‌شده به ارائه‌دهنده ممکن است همچنان اجرا شود و هزینه داشته باشد.'))return;
    const fromDialog=!!cancelButton.closest('#dialog');cancelButton.disabled=true;
    let cancelled=false,stale=false;
    try{await api(`/api/projects/${encodeURIComponent(id)}/cancel?active_only=true`,{method:'POST'});cancelled=true;
      toast('پروژه برای همیشه لغو شد؛ هزینهٔ درخواست‌های در حال انجام ممکن است نامشخص باشد.');
    }catch(err){stale=err.status===409;if(stale)toast('وضعیت پروژه تغییر کرده است؛ گزارش تازه را بررسی کنید.',true);else if(!Number.isInteger(err.status)||err.status>=500)toast('نتیجهٔ درخواست لغو نامشخص است؛ وضعیت پروژه را دوباره بررسی کنید.',true);else handleError(err);}
    try{await loadView();if(fromDialog&&$('#dialog').open&&cancelButton.isConnected&&(cancelled||stale))await showReport(id);}
    catch(err){if(cancelled)toast('پروژه لغو شد؛ تازه‌سازی نمایش ناموفق بود، دوباره گزارش را باز کنید.',true);else if(stale)toast('وضعیت تغییر کرده و تازه‌سازی ناموفق بود؛ گزارش را دوباره باز کنید.',true);else handleError(err);}
    finally{cancelButton.disabled=false;}return;
  }
  const reviseButton=e.target.closest('[data-memory-revise]');if(reviseButton){await reviseMemory(reviseButton);return;}
  const historyButton=e.target.closest('[data-memory-history]');if(historyButton){historyButton.disabled=true;try{const data=await api(`/api/memory/points/${encodeURIComponent(historyButton.dataset.memoryHistory)}/history`);$('#memory-history').innerHTML=`<h4>تاریخچهٔ تغییرات</h4>`+(data.history||[]).map(event=>`<div class="stack-item"><div class="row-between"><b>${esc(event.action)} · ${esc(event.actor_id)}</b><span class="hint">${new Date(Number(event.created_at||0)*1000).toLocaleString('fa-IR')}</span></div><p dir="auto">${esc(event.data?.content||event.data?.replacement_id||'رویداد ثبت‌شده')}</p></div>`).join('')||empty('clock','تاریخچه‌ای ثبت نشده است','');}catch(err){handleError(err);}finally{historyButton.disabled=false;}return;}
  const memoryAction=e.target.closest('[data-memory-action]');if(memoryAction){const id=memoryAction.dataset.memoryId,action=memoryAction.dataset.memoryAction;memoryAction.disabled=true;try{if(action==='approve'){await api(`/api/memory/points/${encodeURIComponent(id)}/approve`,{method:'POST',body:json({target_scope:memoryAction.dataset.memoryScope})});toast(memoryAction.dataset.memoryScope==='company'?'حافظه برای کل شرکت تأیید شد':'حافظهٔ پروژه تأیید شد');}else if(action==='reject'){await api(`/api/memory/points/${encodeURIComponent(id)}/reject`,{method:'POST',body:json({reason:'رد بنیان‌گذار'})});toast('نامزد حافظه رد شد');}await loadMemory();}catch(err){handleError(err);}finally{memoryAction.disabled=false;}return;}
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
function onEvent(e){if(!e.type)return;if(e.type==='ceo.roles_defined')loadAgentData().catch(()=>{});clearTimeout(state.refreshTimer);state.refreshTimer=setTimeout(()=>{if(state.view==='dashboard')loadDashboard().catch(()=>{});else if(state.view==='projects'&&e.project_id)loadProjects().catch(()=>{});else if(state.view==='workspace'&&state.projectId&&e.project_id===state.projectId)loadRooms().catch(()=>{});},500);}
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
