let lang = 'ar';
let agents = [];
let providers = [];
let halls = [];
let activeHallId = 'all';
function inHall(a, hid) {
  const ids = (a.hall_ids && a.hall_ids.length) ? a.hall_ids : [a.hall_id];
  return ids.some(x => String(x) === String(hid));
}
let channelData = null;
let selectedAgentId = null;
let selectedMode = 'lead'; // lead | hall | agent
let openTasks = {};

const I18N = {
  ar: {
    brandTitle: 'المكتب الموحد', brandSub: 'قاعدة بيانات واحدة • ميموري موحد',
    navOverview: 'مركز القيادة', navAgents: 'الوكلاء والهيكل', navMemory: 'الميموري الموحد',
    navKanban: 'لوحة المهام', navApprovals: 'الموافقات', navLogs: 'السجلات والاستهلاك',
    theme: 'المظهر', refresh: 'تحديث', office2d: 'المكتب الحي 2D',
    chatTitle: 'محادثة مع الريس (بالميموري الموحد)', verifyLabel: 'تحقق متقاطع', send: 'إرسال',
    agentsTitle: 'إدارة الوكلاء', addAgent: 'إضافة وكيل', memoryTitle: 'خزنة الميموري الموحد (FTS5)',
    exportDb: 'تصدير قاعدة البيانات JSON', save: 'حفظ', kanbanTitle: 'لوحة المهام (Attention Board)',
    add: 'إضافة', approvalsTitle: 'طابور الموافقات (تليجرام + الداشبورد)',
    logsTitle: 'السجلات الحية', usageTitle: 'الاستهلاك والتكلفة',
    leader: '👑 الريس', makeLeader: 'عيّن ريس', edit: 'تعديل', del: 'حذف'
  },
  en: {
    brandTitle: 'Unified Office', brandSub: 'Single DB • Unified Memory',
    navOverview: 'Command Center', navAgents: 'Agents & Org', navMemory: 'Unified Memory',
    navKanban: 'Attention Board', navApprovals: 'Approvals', navLogs: 'Logs & Usage',
    theme: 'Theme', refresh: 'Refresh', office2d: '2D Live Office',
    chatTitle: 'Chat with Leader (Unified Memory)', verifyLabel: 'Cross-Verify', send: 'Send',
    agentsTitle: 'Agents Roster', addAgent: 'Add Agent', memoryTitle: 'Unified Memory Vault (FTS5)',
    exportDb: 'Export Single DB JSON', save: 'Save', kanbanTitle: 'Attention Board (Kanban)',
    add: 'Add', approvalsTitle: 'Approvals Queue (Telegram + Web)',
    logsTitle: 'Live Logs', usageTitle: 'Usage & Cost',
    leader: '👑 Leader', makeLeader: 'Set Leader', edit: 'Edit', del: 'Delete'
  }
};

function esc(s) {
  return String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

function officeToken() {
  try { return localStorage.getItem('officeToken') || ''; } catch (e) { return ''; }
}

function showLock() {
  const el = document.getElementById('lockScreen');
  if (el) el.hidden = false;
  const shell = document.querySelector('.app-shell');
  if (shell) shell.style.display = 'none';
}

async function api(path, method = 'GET', body = null) {
  const res = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-Office-Token': officeToken() },
    body: body ? JSON.stringify(body) : undefined
  });
  if (res.status === 401) { showLock(); throw new Error('This office is locked'); }
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

// Navigation
document.querySelectorAll('.nav-btn').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('view-' + btn.dataset.view).classList.add('active');
  };
});

function toggleTheme() {
  const html = document.documentElement;
  html.dataset.theme = html.dataset.theme === 'dark' ? 'light' : 'dark';
}

function toggleLang() {
  lang = lang === 'ar' ? 'en' : 'ar';
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr';
  document.querySelectorAll('[data-i18n]').forEach(el => {
    const k = el.dataset.i18n;
    if (I18N[lang][k]) el.textContent = I18N[lang][k];
  });
  loadAll();
}

async function loadProviders() {
  providers = await api('/api/providers');
  const opts = providers.map(p => `<option value="${esc(p.id)}">${esc(p.name)} (${esc(p.default_model || 'custom')})</option>`).join('');
  document.getElementById('f-provider').innerHTML = opts;
  document.getElementById('f-fb-provider').innerHTML = '<option value="">— None —</option>' + opts;
}

async function loadStats() {
  const s = await api('/api/db/stats');
  document.getElementById('topDbStats').textContent = `🗄️ ${s.agents}A · ${s.memories}M · ${s.tasks}T`;
  document.getElementById('dbSizeLabel').textContent = `${(s.db_size_bytes / 1024).toFixed(1)} KB · ${s.logs} logs`;
  const badge = document.getElementById('navPendingBadge');
  badge.style.display = s.pending_approvals > 0 ? 'inline-block' : 'none';
  badge.textContent = s.pending_approvals;

  const kpiGrid = document.getElementById('kpiGrid');
  if (kpiGrid) kpiGrid.innerHTML = `
    <div class="kpi"><div class="label">👥 Agents</div><div class="val">${s.agents}</div><div class="sub">1 Leader + ${Math.max(0, s.agents - 1)} Specialists</div></div>
    <div class="kpi"><div class="label">🧠 Unified Memory</div><div class="val">${s.memories}</div><div class="sub">FTS5 Searchable</div></div>
    <div class="kpi"><div class="label">📋 Tasks</div><div class="val">${s.tasks}</div><div class="sub">Attention Board</div></div>
    <div class="kpi"><div class="label">✅ Pending Approvals</div><div class="val" style="color:${s.pending_approvals ? 'var(--amber)' : 'var(--green)'}">${s.pending_approvals}</div><div class="sub">Total: ${s.approvals}</div></div>
    <div class="kpi"><div class="label">⚡ Tokens / Est. Cost</div><div class="val">${s.total_tokens}</div><div class="sub">$${Number(s.total_cost_usd).toFixed(4)} (${s.usage_calls} calls)</div></div>
  `;
}

async function loadCommander() {
  const c = await api('/api/commander');
  const cName = document.getElementById('commanderName');
  if (cName) cName.textContent = c.name || 'القائد الأعلى';
  const cTitle = document.getElementById('commanderTitle');
  if (cTitle) cTitle.textContent = c.title || 'Supreme Commander';
  const box = document.getElementById('commanderAvatarBox');
  if (box && c.avatar_url) {
    box.innerHTML = `<img src="${esc(c.avatar_url)}?t=${Date.now()}" style="width:100%;height:100%;object-fit:cover">`;
    if (window.Army3D) window.Army3D.setCommanderAvatar(c.avatar_url);
  }
}

async function uploadCommanderPhoto(input) {
  const file = input.files && input.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = async () => {
    await api('/api/commander/avatar', 'POST', { data_url: reader.result });
    await loadCommander();
    if (window.Army3D) window.Army3D.triggerSalute(null, 'تحية للقائد الأعلى! 🫡');
  };
  reader.readAsDataURL(file);
}

async function loadHalls() {
  halls = await api('/api/halls');
  const tabs = document.getElementById('hallTabs');
  if (tabs) {
    const allBtn = `<button class="btn ${activeHallId === 'all' ? '' : 'ghost'}" onclick="selectHall('all')">🌐 كل القاعدة (${agents.length})</button>`;
    const hBtns = halls.map(h => `
      <button class="btn ${String(activeHallId) === String(h.id) ? '' : 'ghost'}"
              style="${String(activeHallId) === String(h.id) ? `background:${h.accent_color};color:#052e16` : ''}"
              onclick="selectHall(${h.id})">${esc(h.icon)} ${esc(lang === 'ar' ? (h.name_ar || h.name) : h.name)} (${h.soldier_count || 0})</button>
    `).join('');
    tabs.innerHTML = allBtn + hBtns;
  }
  renderRoster();
  const fHall = document.getElementById('f-hall');
  if (fHall) {
    fHall.innerHTML = halls.map(h => `<option value="${h.id}">${esc(h.icon)} ${esc(h.name_ar || h.name)}</option>`).join('');
  }
}

function selectHall(id) {
  activeHallId = id;
  const h = halls.find(x => String(x.id) === String(id));
  const filtered = id === 'all' ? agents : agents.filter(a => inHall(a, id));
  if (window.Army3D) {
    window.Army3D.setHallTheme(h ? h.accent_color : '#22c55e');
    window.Army3D.syncSoldiers(filtered);
  }
  renderRoster();
  loadHalls();
}

async function addHallPrompt() {
  const name = prompt('اسم القاعة الجديدة (مثلاً: Security Hall / قاعة الأمن السيبراني):');
  if (!name || !name.trim()) return;
  await api('/api/halls', 'POST', { name: name.trim(), name_ar: name.trim(), icon: '🏛️', accent_color: '#38bdf8' });
  await loadHalls();
}

async function loadAgents() {
  agents = await api('/api/agents');
  try {
    const taskList = await api('/api/tasks');
    const workingIds = new Set(taskList.filter(t => t.status === 'working' && t.assignee_agent_id)
      .map(t => Number(t.assignee_agent_id)));
    agents.forEach(a => { a.working = workingIds.has(Number(a.id)); });
  } catch (e) {
    console.warn('tasks for the 3D room', e);
  }
  const leader = agents.find(a => a.is_leader);
  document.getElementById('topLeader').textContent = leader ? '⭐ ' + (leader.rank ? leader.rank + ' ' : '') + leader.name : '⭐ —';
  const sub = document.getElementById('officeSubtitle');
  if (sub) sub.textContent = `${agents.length} soldiers on duty`;

  const visibleSoldiers = activeHallId === 'all' ? agents : agents.filter(a => inHall(a, activeHallId));
  if (window.Army3D) window.Army3D.syncSoldiers(visibleSoldiers);

  const tgBotAgent = document.getElementById('tg-bot-agent');
  if (tgBotAgent) {
    tgBotAgent.innerHTML = '<option value="">ربط بجندي (اختياري)</option>' + agents.map(a => `<option value="${a.id}">${esc(a.rank || 'Captain')} ${esc(a.name)}</option>`).join('');
  }

  // Agents Roster
  document.getElementById('agentsList').innerHTML = agents.map(a => `
    <div class="agent-card ${a.is_leader ? 'leader' : ''}">
      <div class="row" style="justify-content:space-between">
        <div>
          <b>${esc(a.name)}</b> ${a.is_leader ? `<span class="chip" style="background:var(--amber);color:#451a03">${I18N[lang].leader}</span>` : ''}
          <div class="muted">${esc(a.role)}</div>
          <div class="muted">${esc(a.provider)} / ${esc(a.model)} · Key: ${a.api_key_set ? '✅' : 'Demo'} · TG: ${a.telegram_bot_token_set ? '✅' : '—'}${a.fallback_provider ? ` · Relay: ${esc(a.fallback_provider)}` : ''}</div>
        </div>
        <div class="row">
          ${a.is_leader ? '' : `<button class="btn amber" onclick="makeLeader(${a.id})">${I18N[lang].makeLeader}</button>`}
          <button class="btn ghost" onclick="openAgentModal(${a.id})">${I18N[lang].edit}</button>
          ${a.is_leader ? '' : `<button class="btn danger" onclick="delAgent(${a.id})">${I18N[lang].del}</button>`}
        </div>
      </div>
    </div>
  `).join('');

  // Populate task assignee dropdown
  const sel = document.getElementById('t-assignee');
  sel.innerHTML = '<option value="">Unassigned</option>' + agents.map(a => `<option value="${a.id}">${esc(a.name)}</option>`).join('');
}

function openAgentModal(id = null) {
  const modal = document.getElementById('agentModal');
  const a = id ? agents.find(x => x.id === id) : null;
  document.getElementById('a-id').value = a ? a.id : '';
  document.getElementById('modalTitle').textContent = a ? `✏️ ${a.name}` : `➕ ${I18N[lang].addAgent}`;
  document.getElementById('f-name').value = a ? a.name : '';
  document.getElementById('f-rank').value = a ? (a.rank || 'Captain') : 'Captain';
  document.getElementById('f-role').value = a ? a.role : '';
  if (document.getElementById('f-hall')) document.getElementById('f-hall').value = a && a.hall_id ? a.hall_id : (halls[0]?.id || '');
  document.getElementById('f-provider').value = a ? a.provider : 'openai';
  document.getElementById('f-model').value = a ? a.model : 'gpt-4o-mini';
  document.getElementById('f-fb-provider').value = a ? (a.fallback_provider || '') : '';
  document.getElementById('f-fb-model').value = a ? (a.fallback_model || '') : '';
  document.getElementById('f-baseurl').value = a ? (a.custom_base_url || '') : '';
  document.getElementById('f-key').value = a && a.api_key_set ? '***' : '';
  document.getElementById('f-tg').value = a && a.telegram_bot_token_set ? '***' : '';
  document.getElementById('f-prompt').value = a ? (a.system_prompt || '') : '';
  modal.classList.add('open');
}

function closeAgentModal() {
  document.getElementById('agentModal').classList.remove('open');
}

async function saveAgent() {
  const id = document.getElementById('a-id').value;
  const payload = {
    name: document.getElementById('f-name').value.trim(),
    rank: document.getElementById('f-rank').value,
    hall_id: document.getElementById('f-hall')?.value ? Number(document.getElementById('f-hall').value) : null,
    role: document.getElementById('f-role').value.trim() || 'assistant',
    provider: document.getElementById('f-provider').value,
    model: document.getElementById('f-model').value.trim() || 'gpt-4o-mini',
    fallback_provider: document.getElementById('f-fb-provider').value,
    fallback_model: document.getElementById('f-fb-model').value.trim(),
    custom_base_url: document.getElementById('f-baseurl').value.trim(),
    api_key: document.getElementById('f-key').value,
    telegram_bot_token: document.getElementById('f-tg').value,
    system_prompt: document.getElementById('f-prompt').value
  };
  if (!payload.name) return alert('Name is required');
  if (id) await api(`/api/agents/${id}`, 'PUT', payload);
  else await api('/api/agents', 'POST', payload);
  closeAgentModal();
  loadAll();
}

async function makeLeader(id) { await api(`/api/agents/${id}/make-leader`, 'POST'); loadAll(); }
async function delAgent(id) { if (!confirm('Delete agent?')) return; await api(`/api/agents/${id}`, 'DELETE'); loadAll(); }

// Unified Memory
async function loadMemory() {
  const q = encodeURIComponent(document.getElementById('memSearch').value.trim());
  const scope = document.getElementById('memScopeFilter').value;
  const qs = `?q=${q}${scope ? `&scope=${scope}` : ''}`;
  const items = await api('/api/memory' + qs);
  document.getElementById('memoryList').innerHTML = items.map(m => `
    <div class="mem-item">
      <div>
        <div class="row" style="margin-bottom:4px">
          <span class="chip ${esc(m.scope)}">${esc(m.scope)}</span>
          <span class="muted">${esc(m.category)}</span>
          ${m.agent_name ? `<span class="muted">· ${esc(m.agent_name)}</span>` : ''}
          ${m.tags ? `<span class="muted">· #${esc(m.tags)}</span>` : ''}
        </div>
        <div>${esc(m.content)}</div>
      </div>
      <button class="btn danger" onclick="delMemory(${m.id})">✕</button>
    </div>
  `).join('') || '<div class="muted">No memories found.</div>';
}

async function addMemoryItem() {
  const content = document.getElementById('m-content').value.trim();
  if (!content) return;
  await api('/api/memory', 'POST', {
    content,
    scope: document.getElementById('m-scope').value,
    tags: document.getElementById('m-tags').value.trim(),
    category: 'manual',
    importance: 3
  });
  document.getElementById('m-content').value = '';
  document.getElementById('m-tags').value = '';
  loadMemory();
  loadStats();
}

async function delMemory(id) { await api(`/api/memory/${id}`, 'DELETE'); loadMemory(); loadStats(); }

async function exportSingleDb() {
  const snap = await api('/api/db/export');
  const blob = new Blob([JSON.stringify(snap, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'unified-agent-office-db.json';
  a.click();
}

// Kanban
async function loadTasks() {
  const ts = await api('/api/tasks');
  openTasks = {};
  ts.forEach(t => {
    const id = t.assignee_agent_id;
    if (id && (t.status === 'working' || t.status === 'waiting') && !openTasks[id]) openTasks[id] = t;
  });
  const cols = { waiting: [], working: [], done: [], failed: [] };
  ts.forEach(t => (cols[t.status] || cols.waiting).push(t));
  document.getElementById('kanbanBoard').innerHTML = Object.entries(cols).map(([k, list]) => `
    <div class="k-col">
      <h3>${k} (${list.length})</h3>
      ${list.map(t => `
        <div class="k-task">
          <b>${esc(t.title)}</b>
          ${t.assignee_name ? `<div class="muted">🤖 ${esc(t.assignee_name)}</div>` : ''}
          <div class="row" style="margin-top:8px">
            ${k !== 'working' ? `<button class="btn ghost" onclick="setTask(${t.id},'working')">Working</button>` : ''}
            ${k !== 'done' ? `<button class="btn ok" onclick="setTask(${t.id},'done')">Done</button>` : ''}
          </div>
        </div>
      `).join('')}
    </div>
  `).join('');
}

async function addTask() {
  const title = document.getElementById('t-title').value.trim();
  if (!title) return;
  const assignee = document.getElementById('t-assignee').value;
  await api('/api/tasks', 'POST', { title, assignee_agent_id: assignee ? Number(assignee) : null });
  document.getElementById('t-title').value = '';
  if (window.Army3D) window.Army3D.triggerSalute(assignee ? [Number(assignee)] : null, 'تم استلام المهمة! 🫡');
  loadTasks();
  loadStats();
}

async function setTask(id, status) { await api(`/api/tasks/${id}`, 'PATCH', { status }); loadTasks(); }

// Approvals
async function loadApprovals() {
  const list = await api('/api/approvals');
  document.getElementById('approvalsList').innerHTML = list.map(a => `
    <div class="mem-item">
      <div>
        <b>${esc(a.title)}</b>
        <span class="chip" style="margin-inline-start:6px">${esc(a.status)}</span>
        ${a.description ? `<div class="muted">${esc(a.description)}</div>` : ''}
      </div>
      <div class="row">
        ${a.status === 'pending' ? `<button class="btn ok" onclick="decide(${a.id},'approve')">✅ Approve</button><button class="btn danger" onclick="decide(${a.id},'reject')">❌ Reject</button>` : ''}
      </div>
    </div>
  `).join('') || '<div class="muted">No approvals yet.</div>';
}

async function addApproval() {
  const title = document.getElementById('a-title').value.trim();
  if (!title) return;
  await api('/api/approvals', 'POST', { title });
  document.getElementById('a-title').value = '';
  loadApprovals();
  loadStats();
}

async function decide(id, action) {
  await api(`/api/approvals/${id}/${action}`, 'POST');
  if (action === 'approve' && window.Army3D) window.Army3D.triggerSalute(null, 'تمت الموافقة يا فندم! 🫡');
  loadApprovals(); loadStats();
}

// Chat, Logs, Usage
function hallAgents() {
  if (activeHallId === 'all') return agents;
  return agents.filter(a => inHall(a, activeHallId));
}

function renderRoster() {
  const box = document.getElementById('agentRoster');
  if (!box) return;
  const list = hallAgents();
  if (!list.length) { box.innerHTML = ''; return; }
  const hall = halls.find(h => String(h.id) === String(activeHallId));
  const leadId = hall && (hall.lead_id || hall.lead_agent_id)
    ? Number(hall.lead_id || hall.lead_agent_id) : null;
  const ids = list.map(a => Number(a.id));
  const lead = list.find(a => Number(a.id) === leadId) || list[0];
  const hallView = activeHallId !== 'all';
  if (!hallView) selectedMode = 'auto';
  else if (selectedMode === 'auto') selectedMode = 'lead';
  if (selectedMode === 'agent' && (!selectedAgentId || !ids.includes(Number(selectedAgentId)))) {
    selectedMode = 'lead';
  }
  const opt = (mode, name, rank) =>
    '<button class="agent-chip mode' + (selectedMode === mode ? ' on' : '') + '" onclick="pickMode(\'' + mode + '\')">' +
    '<span class="ac-name">' + esc(name) + '</span>' +
    '<span class="ac-rank">' + esc(rank || '') + '</span></button>';
  const options = hallView
    ? opt('lead', 'قائد القاعة', lead ? lead.name : '') +
      opt('hall', 'كل اللي في القاعة', list.length + ' agents')
    : '';
  const chips = list.map(a => {
    const id = Number(a.id);
    const on = selectedMode === 'agent' && id === Number(selectedAgentId);
    const working = a.working ? ' working' : '';
    return '<button class="agent-chip' + (on ? ' on' : '') + working + '" onclick="pickAgent(' + id + ')">' +
      '<span class="ac-name">' + esc(a.name) + '</span>' +
      '<span class="ac-rank">' + esc(a.rank || '') + (a.is_leader ? ' ⭐' : '') + '</span>' +
      (openTasks[id] ? '<span class="ac-task" title="' + esc(a.role || '') + '">' + esc(String(openTasks[id].title).slice(0, 34)) + '</span>' : '') +
      '</button>';
  }).join('');
  box.innerHTML = hallView ? options + '<span class="roster-sep"></span>' + chips : chips;
  const lbl = document.getElementById('rosterLabel');
  if (lbl) {
    let who = '';
    if (!hallView) who = '';
    else if (selectedMode === 'lead') who = ' — ' + (lead ? lead.name : '');
    else if (selectedMode === 'hall') who = ' — ' + list.length + ' agents';
    else {
      const sel = list.find(a => Number(a.id) === Number(selectedAgentId));
      who = sel ? ' — ' + sel.name : '';
    }
    lbl.textContent = 'مين يرد؟ · Who answers' + who;
    const inp = document.getElementById('chatInput');
    if (inp) {
      if (selectedMode === 'hall') inp.placeholder = 'اكتب للقاعة كلها ...Message the whole hall';
      else if (selectedMode === 'agent') {
        const sel = list.find(a => Number(a.id) === Number(selectedAgentId));
        inp.placeholder = 'اكتب لـ ' + (sel ? sel.name : '') + ' ...Message ' + (sel ? sel.name : '');
      } else if (hallView) inp.placeholder = 'اكتب لقائد القاعة ...Message the hall lead';
      else inp.placeholder = 'اكتب أمر للرئيس ...Message the leader';
    }
  }
}

function pickMode(mode) {
  selectedMode = mode;
  renderRoster();
  if (mode === 'agent' && window.Army3D && window.Army3D.focusAgent && selectedAgentId) {
    window.Army3D.focusAgent(selectedAgentId);
  }
}

function pickAgent(id) {
  selectedAgentId = Number(id);
  selectedMode = 'agent';
  renderRoster();
  if (window.Army3D && window.Army3D.focusAgent) window.Army3D.focusAgent(selectedAgentId);
}

async function sendChat() {
  const inp = document.getElementById('chatInput');
  const message = inp.value.trim();
  if (!message) return;
  inp.value = '';
  const verify = document.getElementById('verifyToggle').checked;
  const box = document.getElementById('chatLog');
  box.innerHTML += `<div class="msg user"><b>You:</b> ${esc(message)}</div>`;
  const hallId = activeHallId === 'all' ? null : Number(activeHallId);
  const body = { message, verify, hall_id: hallId };
  if (selectedMode === 'hall' && hallId) body.mode = 'hall';
  else if (selectedMode === 'agent' && selectedAgentId) body.agent_id = Number(selectedAgentId);
  const r = await api('/api/chat', 'POST', body);
  // One bubble per speaker, in order.
  const turns = [];
  if (r.hall_replies && r.hall_replies.length) {
    r.hall_replies.forEach(h => turns.push({
      id: h.agent_id, name: h.agent,
      meta: h.provider ? `${h.provider}/${h.model}` : '', text: h.reply
    }));
  } else {
    turns.push({ id: r.agent.id, name: r.agent.name, meta: `${r.provider}/${r.model}`, text: r.reply });
    (r.handoffs || []).forEach(h => {
      if (h.reply) turns.push({ id: h.agent_id, name: h.agent, meta: 'handoff', text: h.reply });
    });
  }
  if (r.verification) turns.push({ id: null, name: 'Review by ' + r.verification.reviewer, meta: 'cross-check', text: r.verification.notes });
  turns.forEach(t => {
    box.innerHTML += `<div class="msg assistant"><b>${esc(t.name)}${t.meta ? ' (' + esc(t.meta) + ')' : ''}:</b> ${esc(t.text)}</div>`;
  });
  if (r.failover_used) box.innerHTML += `<div class="msg system">⚠️ Quota Relay used (${esc(r.provider)}/${esc(r.model)})</div>`;
  box.scrollTop = box.scrollHeight;
  if (window.Army3D) {
    const speakers = turns.filter(t => t.id);
    speakers.forEach((t, i) => setTimeout(() => {
      if (window.Army3D) window.Army3D.speak(t.id, t.text);
    }, i * 4200));
    const links = (r.handoffs || []).filter(h => h.agent_id)
      .map(h => [h.from_id || r.agent.id, h.agent_id]);
    if (links.length) window.Army3D.setPairs(links);
  }
  loadAll();
}

async function loadLogs() {
  const ch = document.getElementById('logChannel').value;
  const ls = await api(`/api/logs?limit=80&channel=${ch}`);
  document.getElementById('logsList').innerHTML = ls.map(l => `
    <div class="msg ${esc(l.role)}"><b>[${esc(l.channel)}] ${esc(l.agent_name || l.role)}:</b> ${esc(l.content)}</div>
  `).join('');
  const chat = ls.filter(l => l.channel === 'dashboard' && l.role !== 'system')
    .sort((a, b) => Number(a.id) - Number(b.id)).slice(-12);
  document.getElementById('chatLog').innerHTML = chat.map(l => `
    <div class="msg ${esc(l.role)}"><b>${esc(l.agent_name || l.role)}:</b> ${esc(l.content)}</div>
  `).join('');
}

async function loadUsage() {
  const u = await api('/api/usage');
  document.getElementById('usageTable').innerHTML = u.map(x => `
    <tr><td>${esc(x.agent || '?')}</td><td>${esc(x.provider)} / ${esc(x.model)}</td><td>${x.calls}</td><td>${x.tokens}</td><td>$${Number(x.cost_usd || 0).toFixed(5)}</td></tr>
  `).join('') || '<tr><td colspan="5" class="muted">No usage yet.</td></tr>';
}

// Telegram Hub & Tool Connections
async function loadTgHub() {
  const [accs, bots] = await Promise.all([api('/api/telegram-hub/accounts'), api('/api/telegram-hub/bots')]);
  const accEl = document.getElementById('tgAccountsList');
  if (accEl) {
    accEl.innerHTML = accs.map(a => `
      <div class="mem-item">
        <div><b>${esc(a.label)}</b> <span class="chip">${esc(a.status)}</span><div class="muted">${esc(a.phone)}</div></div>
        <button class="btn danger" onclick="delTgAccount(${a.id})">✕</button>
      </div>
    `).join('') || '<div class="muted">لا توجد حسابات مربوطة بعد.</div>';
  }
  const botEl = document.getElementById('tgBotsList');
  if (botEl) {
    botEl.innerHTML = bots.map(b => `
      <div class="mem-item">
        <div>
          <b>🤖 ${esc(b.name)}</b> <span class="chip">${esc(b.status)}</span>
          <div class="muted">${b.username ? '@' + esc(b.username) : ''} ${b.agent_name ? '· الجندي: ' + esc(b.agent_name) : ''} ${b.group_chat_id ? '· Group: ' + esc(b.group_chat_id) : ''}</div>
        </div>
        <div class="row">
          <button class="btn ghost" onclick="verifyTgBot(${b.id})">فحص</button>
          <button class="btn danger" onclick="delTgBot(${b.id})">✕</button>
        </div>
      </div>
    `).join('') || '<div class="muted">لا توجد بوتات مربوطة بعد.</div>';
  }
}

async function addTgAccount() {
  const label = document.getElementById('tg-acc-label').value.trim();
  const phone = document.getElementById('tg-acc-phone').value.trim();
  if (!label || !phone) return alert('الاسم ورقم الهاتف مطلوبين');
  await api('/api/telegram-hub/accounts', 'POST', { label, phone });
  document.getElementById('tg-acc-label').value = '';
  document.getElementById('tg-acc-phone').value = '';
  loadTgHub();
}
async function delTgAccount(id) { await api(`/api/telegram-hub/accounts/${id}`, 'DELETE'); loadTgHub(); }

async function addTgBot() {
  const name = document.getElementById('tg-bot-name').value.trim();
  const encrypted_token = document.getElementById('tg-bot-token').value.trim();
  const agent_id = document.getElementById('tg-bot-agent').value ? Number(document.getElementById('tg-bot-agent').value) : null;
  const group_chat_id = document.getElementById('tg-bot-group').value.trim();
  if (!name || !encrypted_token) return alert('اسم البوت والتوكن مطلوبين');
  await api('/api/telegram-hub/bots', 'POST', { name, encrypted_token, agent_id, group_chat_id });
  document.getElementById('tg-bot-name').value = '';
  document.getElementById('tg-bot-token').value = '';
  loadAll();
}
async function verifyTgBot(id) {
  const r = await api(`/api/telegram-hub/bots/${id}/verify`, 'POST');
  alert(r.ok ? `✅ تم التحقق: @${r.username}` : `❌ فشل: ${r.error}`);
  loadTgHub();
}
async function delTgBot(id) { await api(`/api/telegram-hub/bots/${id}`, 'DELETE'); loadTgHub(); }

async function loadConnections() {
  const list = await api('/api/connections');
  const el = document.getElementById('connectionsList');
  if (!el) return;
  el.innerHTML = list.map(c => `
    <div class="mem-item">
      <div>
        <b>🔐 ${esc(c.name)}</b> <span class="chip">${esc(c.tool_id)}</span> <span class="chip global">${esc(c.status)}</span>
        <div class="muted">${c.base_url ? esc(c.base_url) + ' · ' : ''}Secret: ${c.secret_value_set ? '*** ✅' : '—'}</div>
      </div>
      <div class="row">
        <button class="btn ghost" onclick="verifyConn(${c.id})">فحص الاتصال</button>
        <button class="btn danger" onclick="delConn(${c.id})">✕</button>
      </div>
    </div>
  `).join('') || '<div class="muted">لا توجد أدوات مربوطة بعد — أضف أي API أو أداة من الأعلى.</div>';
}

async function addConnection() {
  const tool_id = document.getElementById('conn-tool').value;
  const name = document.getElementById('conn-name').value.trim() || tool_id;
  const secret_value = document.getElementById('conn-secret').value.trim();
  const base_url = document.getElementById('conn-url').value.trim();
  await api('/api/connections', 'POST', { tool_id, name, secret_value, base_url });
  document.getElementById('conn-name').value = '';
  document.getElementById('conn-secret').value = '';
  document.getElementById('conn-url').value = '';
  loadConnections();
}
async function verifyConn(id) {
  const r = await api(`/api/connections/${id}/verify`, 'POST');
  alert(r.ok ? `✅ الاتصال شغال (${r.detail || r.username || 'OK'})` : `❌ فشل: ${r.error || r.detail}`);
  loadConnections();
}
async function delConn(id) { await api(`/api/connections/${id}`, 'DELETE'); loadConnections(); }

function fmtNum(n) {
  return (n === null || n === undefined) ? '—' : Number(n).toLocaleString('en-US');
}

const LRI = '\u2066', PDI = '\u2069';

function renderChannelPanel(data) {
  const live = data.live || {};
  const an = data.analytics || null;
  const ch = data.channel || {};
  const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
  set('cpTitle', ch.title || 'The Returning Almanac');
  set('cpSubs', LRI + fmtNum(live.subscribers) + PDI);
  set('cpViews', LRI + fmtNum(live.views) + PDI);
  set('cpVideos', LRI + fmtNum(live.videos) + PDI);
  const badge = document.getElementById('cpBadge');
  if (badge) {
    badge.classList.toggle('stale', !!data.stale);
    const t = document.getElementById('cpBadgeText');
    if (t) t.textContent = data.stale ? 'OFFLINE' : 'LIVE';
  }
  const d24 = data.deltas && data.deltas.h24;
  const growth = (d24 && d24.views !== null && d24.views !== undefined) ? ' · +' + fmtNum(d24.views) + ' views / 24h' : '';
  let stamp = '—';
  if (data.updated_at) {
    const d = new Date(String(data.updated_at).replace(' ', 'T') + (String(data.updated_at).length <= 19 ? 'Z' : ''));
    stamp = isNaN(d.getTime()) ? data.updated_at : d.toLocaleString('en-GB', { hour12: false });
  }
  set('cpMeta', LRI + 'fetched ' + stamp + growth + PDI + ' · محدث');
  const lbl = document.getElementById('cpWindowLabel');
  if (lbl) lbl.textContent = (an && an.range) ? ('آخر ' + an.days + ' يوم · ' + an.range.start + ' → ' + an.range.end) : 'آخر 28 يوم · Last 28 days';
  const grid = document.getElementById('cpAnalytics');
  if (grid) {
    if (!an) {
      grid.innerHTML = '<div class="cp-cell"><div class="cp-cell-num">—</div><div class="cp-cell-label">التحليلات غير متاحة · analytics unavailable</div></div>';
    } else {
      const cells = [
        ['Views', fmtNum(an.views), ''],
        ['Watch time', fmtNum(an.watch_minutes) + ' min', an.watch_minutes ? '≈ ' + (an.watch_minutes / 60).toFixed(1) + ' h' : ''],
        ['Avg view', (an.avg_view_duration_s === null || an.avg_view_duration_s === undefined) ? '—' : an.avg_view_duration_s + 's', an.avg_view_percent ? Math.round(an.avg_view_percent) + '% of video' : ''],
        ['Subs', (an.subscribers_gained === null || an.subscribers_gained === undefined ? '—' : '+' + fmtNum(an.subscribers_gained)) + (an.subscribers_lost === null || an.subscribers_lost === undefined ? '' : ' / −' + fmtNum(an.subscribers_lost)), 'gained / lost'],
        ['Likes', fmtNum(an.likes), ''],
        ['Comments', fmtNum(an.comments), ''],
        ['Shares', fmtNum(an.shares), '']
      ];
      grid.innerHTML = cells.map(c => '<div class="cp-cell"><div class="cp-cell-num">' + LRI + esc(String(c[1])) + PDI +
        '</div><div class="cp-cell-label">' + esc(c[0]) + (c[2] ? ' · ' + esc(c[2]) : '') + '</div></div>').join('');
    }
  }
  const ups = document.getElementById('cpUploads');
  if (ups) {
    const list = (data.recent || []).slice(0, 6);
    ups.innerHTML = list.length ? list.map(v => {
      const views = (v.views === null || v.views === undefined) ? 'views n/a' : (fmtNum(v.views) + (Number(v.views) === 1 ? ' view' : ' views'));
      const age = (v.age_hours === null || v.age_hours === undefined) ? '' : ' · ' + v.age_hours + 'h';
      return '<a class="cp-up" href="' + esc(v.url || '#') + '" target="_blank" rel="noopener">' +
        '<span class="cp-up-title">' + esc(v.title || '') + '</span>' +
        '<span class="cp-up-meta">' + LRI + esc(views + age) + PDI + '</span></a>';
    }).join('') : '<div class="cp-up-empty">لا توجد رفعات متاحة · no uploads available</div>';
  }
}

async function loadChannel(refresh = false) {
  try {
    const data = await api('/api/channel' + (refresh ? '?refresh=true' : ''));
    channelData = data;
    renderChannelPanel(data);
    if (window.Army3D) window.Army3D.setChannelStats(data);
    const pill = document.getElementById('army3dLive');
    if (pill) {
      const live = data.live || {};
      const latest = (data.recent || [])[0];
      const d24 = data.deltas && data.deltas.h24;
      const growth = d24 && d24.views !== null && d24.views !== undefined ? ' · +' + fmtNum(d24.views) + ' today' : '';
      pill.innerHTML = '<span class="dot"></span><span class="pill-main">' +
        (data.stale ? 'CHANNEL OFFLINE · ' : 'LIVE · ') + fmtNum(live.subscribers) + ' subs · ' +
        fmtNum(live.views) + ' views · ' + fmtNum(live.videos) + ' videos' + growth + '</span>' +
        (latest ? '<span class="pill-sub">' + esc(latest.title) + ' · ' +
          (latest.views === null || latest.views === undefined ? 'views n/a' : fmtNum(latest.views) + (Number(latest.views) === 1 ? ' view' : ' views')) + '</span>' : '');
      pill.classList.toggle('stale', !!data.stale);
    }
  } catch (e) {
    console.warn('channel telemetry', e);
  }
}

function setupStageEvents() {
  window.addEventListener('army3d:speak', ev => {
    const d = ev.detail || {};
    const bar = document.getElementById('army3dCaption');
    const who = document.getElementById('army3dCaptionWho');
    const text = document.getElementById('army3dCaptionText');
    if (!bar || !text) return;
    bar.hidden = false;
    if (who) who.textContent = d.name ? ((d.rank ? d.rank + ' ' : '') + d.name) : 'القاعدة';
    text.textContent = d.text || '';
  });
}

async function loadAll() {
  try {
    await Promise.all([loadCommander(), loadProviders(), loadStats(), loadAgents(), loadMemory(), loadTasks(), loadApprovals(), loadLogs(), loadUsage(), loadTgHub(), loadConnections()]);
    await loadHalls();
    if (window.Army3D) window.Army3D.setOpsStats({ tasks: (await api('/api/tasks')).length });
    loadChannel();
  } catch (e) {
    console.error(e);
  }
}

setupStageEvents();
if (officeToken()) loadAll(); else showLock();
setInterval(() => { loadStats(); loadLogs(); }, 8000);
setInterval(() => loadChannel(), 120000);
