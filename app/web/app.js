'use strict';

const $ = (id) => document.getElementById(id);

let token = ''; // CSRF verifier only; HttpOnly cookie holds the session.
let registering = false;
let epoch = 0;
let abort = new AbortController();
let searchAbort = null;
let folders = [];
let rules = [];
let editing = null;
let offset = 0;
let config = {};
let ollamaTestedURL = '';
let syncSavedSnapshot = null;
let currentPage = 'overview';
let lastDashboard = null;
let selectedCategoryView = 'application';
let inboxCategoryFilter = '';

const searchState = {
  open: false,
  advancedOpen: false,
  mode: 'smart',
  query: '',
  offset: 0,
  limit: 20,
  filters: {
    sender: '',
    date_range: 'all',
    category: '',
    folder_id: 'all',
    unread_only: false,
    action_required_only: false,
  },
};

const categories = ['application', 'job_alert', 'personal', 'finance', 'newsletter', 'other', 'uncertain'];
const categoryLabels = {
  application: '求职招聘',
  job_alert: '职位推送',
  personal: '个人事务',
  finance: '财务账单',
  newsletter: '订阅促销',
  other: '其他通知',
  uncertain: '待确认',
};
const modeLabels = { smart: '智能搜索', keyword: '关键词', ai: 'AI 问答' };
const userTimezone = (() => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Europe/Berlin';
  } catch {
    return 'Europe/Berlin';
  }
})();

function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined && text !== null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}

function clear(id) {
  const el = typeof id === 'string' ? $(id) : id;
  if (el) el.replaceChildren();
}

function svgIcon(paths) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', 'svg-ic');
  svg.setAttribute('aria-hidden', 'true');
  for (const d of paths) {
    const p = document.createElementNS(ns, 'path');
    p.setAttribute('d', d);
    svg.appendChild(p);
  }
  return svg;
}

function initIcons() {
  const defs = {
    'top-search-btn': ['M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z', 'M20 20l-3.5-3.5'],
    'top-notify-btn': ['M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9', 'M10.3 21a1.94 1.94 0 0 0 3.4 0'],
    'top-settings-btn': ['M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z', 'M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.77 1.02 1.41 1.09H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z'],
    'search-toggle-icon': ['M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z', 'M20 20l-3.5-3.5'],
    'ic-today': ['M4 6h16v12H4z', 'M4 7l8 6 8-6'],
    'ic-important': ['M5 4v17', 'M5 4h11l-2 4 2 4H5'],
    'ic-pending': ['M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z', 'M12 6v6l4 2'],
    'ic-processed': ['M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z', 'M9 12l2 2 4-4'],
    'ic-brief': ['M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9z', 'M5 17l.9 2.1L8 20l-2.1.9L5 23l-.9-2.1L2 20l2.1-.9z'],
  };
  for (const [id, paths] of Object.entries(defs)) {
    const el = $(id);
    if (el) {
      el.replaceChildren(svgIcon(paths));
    }
  }
}

const errorMessages = {
  invalid_ollama_url: '请输入完整的 http:// 或 https:// 服务地址，不包含账号、路径或参数。',
  ollama_origin_not_allowed: '此地址尚未获管理员允许，请先配置 OLLAMA_ALLOWED_ORIGINS。',
  ollama_probe_busy: '正在测试其他连接，请稍后重试。',
  ollama_offline: '无法连接 Ollama，请检查地址、网络及服务状态。',
  ollama_unavailable: 'Ollama 服务暂时不可用，原配置保持不变。',
  ollama_request_failed: 'Ollama 请求被拒绝，请检查服务地址和访问限制。',
  ollama_invalid_response: '该服务没有返回有效的 Ollama 模型列表。',
  ollama_model_missing: '所选模型已不在该服务器上，请重新读取模型列表。',
  invalid_time_format: '时间格式不正确，请使用 24 小时制 HH:MM（例如 08:00）。',
  invalid_timezone: '所选时区无效，请选择有效的 IANA 时区。',
  invalid_schedule_times: '请填写 1 至 6 个有效的每日同步时间点（HH:MM）。',
  sync_running_cannot_reset_cursors: '当前正在同步邮件，无法同时重置游标；请先停止或等待本轮同步完成。',
  invalid_credentials_input: '用户名需为 3–64 个字符，密码需为 10–128 个字符。',
  invalid_credentials: '用户名或密码不正确。',
  username_unavailable: '该用户名已被使用，请换一个。',
  registration_closed: '当前已关闭注册。',
  too_many_login_attempts: '尝试次数过多，请 15 分钟后再试。',
  csrf_failed: '登录状态已更新，请刷新页面后重试。',
  mail_authorization_failed: '微软授权未完成，请重试。',
  invalid_intent: '未能理解该问题，请换一种更具体的问法（如“收件箱有多少邮件”或“查找关于面试的邮件”）。',
  model_unavailable_or_invalid: '本地 AI 模型暂时不可用或返回格式异常，请稍后重试。',
  missing_query: '请提供要搜索的关键词。',
  missing_message_id: '请先指定要查看的邮件。',
  missing_message_ids: '请先选择要总结的邮件，或询问“总结今天的邮件”。',
  folder_not_found: '所选文件夹不存在或尚未同步。',
};

function fail(error) {
  if (error && error.name === 'AbortError') return;
  $('error').textContent = errorMessages[error?.message] || error?.message || '请求失败，请重试';
  $('error').hidden = false;
}

function act(fn) {
  return async (event) => {
    const form = event?.type === 'submit' ? event.target : null;
    if (form) {
      event.preventDefault();
      if (form.dataset.busy) return;
      form.dataset.busy = 'true';
    }
    try {
      $('error').hidden = true;
      await fn(event);
    } catch (e) {
      fail(e);
    } finally {
      if (form) delete form.dataset.busy;
    }
  };
}

function button(text, fn, cls = 'secondary') {
  const b = node('button', text, cls);
  b.type = 'button';
  b.onclick = act(async () => {
    b.disabled = true;
    try {
      await fn();
    } finally {
      b.disabled = false;
    }
  });
  return b;
}

function date(value) {
  if (!value) return '尚未同步';
  const normalized = /(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? value : value + 'Z';
  const d = new Date(normalized);
  return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString();
}

function shortTime(value) {
  if (!value) return '';
  const normalized = /(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? value : value + 'Z';
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return '';
  const now = new Date();
  if (d.toDateString() === now.toDateString()) {
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }
  return d.toLocaleDateString([], { month: 'numeric', day: 'numeric' });
}

function formatHeroDate(isoDate) {
  const base = isoDate ? new Date(isoDate + 'T12:00:00Z') : new Date();
  try {
    return new Intl.DateTimeFormat('zh-CN', {
      weekday: 'long',
      month: 'long',
      day: 'numeric',
      timeZone: userTimezone,
    }).format(base);
  } catch {
    return isoDate || '';
  }
}

function senderInitial(sender) {
  const clean = (sender || '?').replace(/["'<>\s]/g, '');
  return (clean[0] || '?').toUpperCase();
}

function senderDisplay(sender) {
  if (!sender) return '未知发件人';
  const m = sender.match(/^([^<]+)<[^>]+>$/);
  return (m ? m[1].trim().replace(/^["']|["']$/g, '') : sender) || sender;
}

function categoryTag(cat) {
  const key = categoryLabels[cat] ? cat : 'none';
  return node('span', categoryLabels[cat] || '未分类', 'cat-tag cat-' + key);
}

function modelLabel(value) {
  return (
    {
      ok: '本地 LLM 在线',
      not_configured: 'LLM 未配置',
      model_missing: '模型未安装',
      offline: '本地 LLM 离线',
      network_error: '本地 LLM 离线',
      timeout: '本地 LLM 超时',
    }[value] || '本地 LLM 暂不可用'
  );
}

function closeModal() {
  $('mail-modal').hidden = true;
  clear('modal-body');
}

function clearSessionUI() {
  epoch++;
  token = '';
  abort.abort();
  abort = new AbortController();
  if (searchAbort) {
    searchAbort.abort();
    searchAbort = null;
  }
  closeModal();
  $('workspace').hidden = true;
  $('login').hidden = false;
  $('password').value = '';
  $('confirm-password').value = '';
  setAuthMode(false);
  $('notice').textContent = '';
  $('error').hidden = true;
  for (const id of [
    'brief-items', 'brief-today-result', 'priority-list', 'category-bars',
    'messages', 'detail', 'answer', 'todos-list', 'category-results',
    'search-warnings', 'search-ai-answer', 'search-results',
    'rule-list', 'rule-result', 'move-history', 'runs',
    'models-status-box', 'classification-history', 'audit', 'configuration',
  ]) {
    clear(id);
  }
  $('question').value = '';
  searchState.open = false;
  searchState.advancedOpen = false;
  resetSearchState(true);
  resetRule();
  $('retention-form').reset();
  $('ollama-form').reset();
  for (const id of ['ollama-source','ollama-allowed','ollama-origin-chips','ollama-result','ollama-worker-note','ollama-embedding-note','ollama-classifier','ollama-summary','ollama-assistant']) clear(id);
  ollamaTestedURL = '';
  $('ollama-save').disabled = true;
  $('ollama-apply-all').disabled = true;
  $('ollama-test').disabled = false;
  setOllamaHealthBadge('未检测');
  $('sync-settings-form').reset();
  clear('sync-settings-status');
  $('sync-retention-warn').hidden = true;
  $('sync-backfill-box').hidden = true;
  $('sync-scope-note').hidden = true;
  syncSavedSnapshot = null;
  for (const id of ['folders','target','assistant-folder','filter-folder','brief-headline','brief-meta','hero-date','status-tasks','status-sync','pagination','search-summary','search-page-info','sync-info']) clear(id);
  $('modal-title').textContent = '邮件详情';
  for (const item of document.querySelectorAll('.stat-sub')) item.textContent = '';
  rules = [];
  folders = [];
  config = {};
  editing = null;
  lastDashboard = null;
  for (const item of document.querySelectorAll('.stat-num')) item.textContent = '—';
  clear('mail-connect-info');
  $('mail-connection-status').textContent = '尚未连接';
}

async function api(path, method = 'GET', body, customSignal = null) {
  const generation = epoch;
  const res = await fetch('/api/v1' + path, {
    method,
    headers: {
      ...(token ? { 'X-CSRF-Token': token } : {}),
      ...(body ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    cache: 'no-store',
    credentials: 'same-origin',
    signal: customSignal || abort.signal,
  });
  if (generation !== epoch) throw new DOMException('stale', 'AbortError');
  if (res.status === 401) {
    clearSessionUI();
    throw Error('登录已过期，请重新登录');
  }
  if (!res.ok) {
    let detail;
    try {
      detail = (await res.json()).detail;
    } catch {}
    throw Error(typeof detail === 'string' ? detail : '请求失败（' + res.status + '）');
  }
  const data = await res.json();
  if (generation !== epoch) throw new DOMException('stale', 'AbortError');
  return data;
}

const labels = {
  answer: '回答', status: '状态', count: '数量', items: '邮件 / 结果',
  subject: '主题', sender: '发件人', received_at: '收到时间', is_read: '已读',
  summary: '摘要', category: '分类', confidence: '置信度', quote: '原文引用',
  message: '邮件详情', body_text: '正文', action_required: '需要处理',
  suggested_folder: '建议文件夹', last_sync: '最近同步', scope: '数据范围',
  scanned: '扫描数量', matched: '匹配数量', conflicts: '冲突数量',
  indeterminate: '无法判断', preview: '预览', move_eligible: '可移动',
  move_reason: '移动条件', state: '操作状态', operation_id: '操作编号',
  message_id: '邮件编号', method: '分类方式', model: '模型', created_at: '记录时间',
};

function renderData(data) {
  if (data === null || typeof data !== 'object') {
    return node('span', data === null ? '—' : typeof data === 'boolean' ? (data ? '是' : '否') : String(data));
  }
  if (Array.isArray(data)) {
    const list = node('div');
    if (!data.length) list.append(node('p', '暂无结果', 'muted'));
    for (const item of data) list.append(renderData(item));
    return list;
  }
  const dl = node('dl', undefined, 'result');
  for (const [key, value] of Object.entries(data)) {
    if (value === null || ['query', 'message_ids', 'intent'].includes(key)) continue;
    const dd = node('dd');
    dd.append(renderData(value));
    dl.append(node('dt', labels[key] || key), dd);
  }
  return dl;
}

function showData(id, data) {
  clear(id);
  $(id).append(renderData(data));
}

function appendInline(el, text) {
  const parts = String(text).split(/(\*\*[^*]+\*\*)/g);
  for (const part of parts) {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      el.append(node('strong', part.slice(2, -2)));
    } else if (part) {
      el.append(document.createTextNode(part));
    }
  }
}

function renderFormattedText(text) {
  const box = node('div', undefined, 'answer-box');
  let list = null;
  let listTag = '';
  for (const raw of String(text).split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) {
      list = null;
      listTag = '';
      continue;
    }
    const ol = line.match(/^\d+[.)]\s+(.*)$/);
    const ul = line.match(/^[-*•]\s+(.*)$/);
    if (ol || ul) {
      const tag = ol ? 'ol' : 'ul';
      if (!list || listTag !== tag) {
        list = node(tag);
        box.append(list);
        listTag = tag;
      }
      const li = node('li');
      appendInline(li, (ol || ul)[1]);
      list.append(li);
    } else {
      list = null;
      listTag = '';
      const p = node('p');
      appendInline(p, line);
      box.append(p);
    }
  }
  return box;
}

function showAnswer(id, data, isSummary) {
  clear(id);
  const box = $(id);
  const text =
    data.answer ||
    (isSummary
      ? data.items && data.items.length
        ? '已生成 ' + data.items.length + ' 封邮件的今日摘要：'
        : '当前范围内今日暂无新邮件。'
      : '');
  if (text) box.append(renderFormattedText(text));
  if (data.limitation) box.append(node('p', data.limitation, 'muted'));
  if (data.message) {
    const m = data.message;
    const card = node('article', undefined, 'item');
    card.append(
      node('strong', m.subject || '无主题'),
      node('p', (m.sender || '未知发件人') + ' · ' + date(m.received_at), 'muted'),
      node('div', m.body_text || '本地正文不可用。', 'mail-body')
    );
    box.append(card);
  }
  if (Array.isArray(data.items) && data.items.length) {
    box.append(node('p', (isSummary ? '摘要明细（' : '参考邮件（') + data.items.length + ' 封）', 'answer-section'));
    for (const item of data.items) {
      const card = node('article', undefined, 'item');
      if ('subject' in item) {
        card.append(
          node('strong', (item.is_read === false ? '● ' : '') + (item.subject || '无主题')),
          node('p', (item.sender || '未知发件人') + ' · ' + date(item.received_at), 'muted')
        );
        if (item.summary) card.append(node('p', item.summary));
        if (item.quote) card.append(node('p', '原文引用：「' + item.quote + '」', 'muted'));
      } else if (item.summary) {
        card.append(node('strong', item.summary));
        if (item.quote) card.append(node('p', '原文引用：「' + item.quote + '」', 'muted'));
      } else {
        card.append(renderData(item));
      }
      box.append(card);
    }
  }
}

/* ---------- Collapsible Search State & Behavior ---------- */
function syncSearchDOM() {
  const shell = $('search-shell');
  const toggle = $('search-toggle');
  const panel = $('search-panel');
  const advBtn = $('advanced-toggle');
  const adv = $('search-advanced');
  const topBtn = $('top-search-btn');

  shell.classList.toggle('open', searchState.open);
  panel.hidden = !searchState.open;
  toggle.setAttribute('aria-expanded', searchState.open ? 'true' : 'false');
  topBtn.classList.toggle('active', searchState.open);

  adv.hidden = !searchState.advancedOpen;
  advBtn.setAttribute('aria-expanded', searchState.advancedOpen ? 'true' : 'false');
  advBtn.textContent = searchState.advancedOpen ? '收起筛选 ▴' : '高级筛选 ▾';

  for (const btn of document.querySelectorAll('[data-search-mode]')) {
    btn.classList.toggle('active', btn.dataset.searchMode === searchState.mode);
  }

  const parts = [];
  if (searchState.query.trim()) parts.push(searchState.query.trim());
  if (searchState.filters.category) parts.push(categoryLabels[searchState.filters.category] || searchState.filters.category);
  if (searchState.filters.unread_only) parts.push('仅未读');
  if (searchState.filters.action_required_only) parts.push('待回复');
  $('search-toggle-label').textContent = parts.length
    ? modeLabels[searchState.mode] + '：' + parts.join(' · ')
    : '搜索邮件、发件人或向 AI 提问...';
}

function setSearchOpen(open, focusInput = false) {
  searchState.open = open;
  syncSearchDOM();
  if (open && focusInput) {
    setTimeout(() => $('search-input').focus(), 20);
  }
}

function readSearchInputs() {
  searchState.query = $('search-input').value;
  searchState.filters.sender = $('filter-sender').value;
  searchState.filters.date_range = $('filter-date').value || 'all';
  searchState.filters.category = $('filter-category').value || '';
  searchState.filters.folder_id = $('filter-folder').value || 'all';
  searchState.filters.unread_only = $('filter-unread').checked;
  searchState.filters.action_required_only = $('filter-action').checked;
}

function writeSearchInputs() {
  $('search-input').value = searchState.query;
  $('filter-sender').value = searchState.filters.sender;
  $('filter-date').value = searchState.filters.date_range;
  $('filter-category').value = searchState.filters.category;
  $('filter-folder').value = searchState.filters.folder_id;
  $('filter-unread').checked = searchState.filters.unread_only;
  $('filter-action').checked = searchState.filters.action_required_only;
}

function resetSearchState(sync = true) {
  searchState.mode = 'smart';
  searchState.query = '';
  searchState.offset = 0;
  searchState.filters = {
    sender: '',
    date_range: 'all',
    category: '',
    folder_id: 'all',
    unread_only: false,
    action_required_only: false,
  };
  if (sync) {
    writeSearchInputs();
    syncSearchDOM();
  }
}

async function runSearch(newOffset = 0) {
  readSearchInputs();
  searchState.offset = newOffset;
  syncSearchDOM();
  if (searchAbort) searchAbort.abort();
  searchAbort = new AbortController();

  await page('search', true);
  clear('search-warnings');
  clear('search-ai-answer');
  $('search-results').replaceChildren(node('p', '正在检索本地邮件…', 'muted'));

  const payload = {
    query: searchState.query.trim(),
    mode: searchState.mode,
    timezone: userTimezone,
    limit: searchState.limit,
    offset: searchState.offset,
    filters: {
      sender: searchState.filters.sender.trim() || null,
      date_range: searchState.filters.date_range,
      category: searchState.filters.category || null,
      folder_id: searchState.filters.folder_id || 'all',
      unread_only: searchState.filters.unread_only,
      action_required_only: searchState.filters.action_required_only,
    },
  };

  const data = await api('/search', 'POST', payload, searchAbort.signal);

  const summaryBits = ['模式：' + (modeLabels[data.mode] || data.mode)];
  if (data.query) summaryBits.push('关键词：“' + data.query + '”');
  if (payload.filters.category) summaryBits.push('分类：' + (categoryLabels[payload.filters.category] || payload.filters.category));
  if (payload.filters.date_range !== 'all') summaryBits.push('时间：' + payload.filters.date_range);
  if (payload.filters.unread_only) summaryBits.push('仅未读');
  if (payload.filters.action_required_only) summaryBits.push('仅待回复');
  summaryBits.push('共 ' + data.total + ' 条匹配');
  $('search-summary').textContent = summaryBits.join(' · ');

  const warnBox = $('search-warnings');
  for (const w of data.warnings || []) {
    const msg =
      w === 'embedding_offline_degraded'
        ? '向量模型离线，已自动降级为本地关键词匹配。'
        : w === 'llm_offline_degraded'
        ? '本地 AI 问答离线，已自动降级为关键词检索结果。'
        : w;
    warnBox.append(node('div', msg, 'warning-banner'));
  }

  if (data.answer) {
    $('search-ai-answer').append(renderFormattedText(data.answer));
  }

  const box = $('search-results');
  clear(box);
  if (!data.results.length) {
    box.append(node('p', '当前条件下未找到匹配邮件。可尝试调整关键词或放宽筛选条件。', 'muted'));
  } else {
    for (const item of data.results) {
      const card = node('article', undefined, 'item');
      const head = node('div', undefined, 'item-head');
      if (item.is_read === false) head.append(node('span', '●', 'unread-dot'));
      head.append(categoryTag(item.category), node('strong', item.subject || '无主题'));
      card.append(head, node('p', senderDisplay(item.sender) + ' · ' + date(item.received_at), 'muted'));
      if (item.snippet || item.summary) card.append(node('p', item.snippet || item.summary));
      if (item.quote) card.append(node('p', '原文引用：「' + item.quote + '」', 'muted'));
      const acts = node('div', undefined, 'result-actions');
      if (item.folder_id && item.id) {
        acts.append(button('查看原邮件', () => openEmailModal(item.folder_id, item.id)));
      }
      card.append(acts);
      box.append(card);
    }
  }

  const prev = $('search-prev');
  const next = $('search-next');
  prev.hidden = data.total === 0;
  next.hidden = data.total === 0;
  prev.disabled = searchState.offset === 0;
  next.disabled = !data.has_more;
  $('search-page-info').textContent = data.total
    ? '第 ' + (searchState.offset + 1) + '–' + (searchState.offset + data.results.length) + ' 条 / 共 ' + data.total + ' 条'
    : '';
}

async function openEmailModal(folderId, messageId) {
  if (!folderId || !messageId) return;
  const modal = $('mail-modal');
  const body = $('modal-body');
  modal.hidden = false;
  body.replaceChildren(node('p', '正在加载邮件内容…', 'muted'));
  try {
    const data = await api('/folders/' + encodeURIComponent(folderId) + '/messages/' + encodeURIComponent(messageId));
    const cls = await api('/classifications/' + encodeURIComponent(messageId));
    $('modal-title').textContent = data.subject || '无主题';
    body.replaceChildren();
    body.append(node('p', senderDisplay(data.sender) + ' · ' + date(data.received_at), 'muted'));
    if (cls.items && cls.items.length) {
      const top = cls.items[0];
      const meta = node('div', undefined, 'item-head');
      meta.style.margin = '10px 0';
      meta.append(
        categoryTag(top.category),
        node('span', '置信度 ' + Math.round(top.confidence * 100) + '% · ' + (top.action_required ? '需回复/处理' : '无需回复'), 'muted')
      );
      body.append(meta);
      body.append(node('p', 'AI 摘要：' + top.summary));
      if (top.quote) body.append(node('p', '原文证据：「' + top.quote + '」', 'muted'));
    }
    body.append(node('div', data.body_text || '本地正文不可用，可能已到期清理。', 'mail-body'));
  } catch (e) {
    closeModal();
    throw e;
  }
}

/* ---------- Overview Dashboard ---------- */
function renderDashboard(data) {
  lastDashboard = data;
  const s = data.stats;
  $('hero-date').textContent = formatHeroDate(data.today_date) + ' · 本地最近 ' + data.lookback_months + ' 个月（' + data.timezone + '）';
  $('stat-today').textContent = s.today_total;
  $('stat-today-sub').textContent = '今日 AI 已分析 ' + s.today_processed + ' 封 · 未读 ' + s.unread_count + ' 封';
  $('stat-important').textContent = s.important_count;
  $('stat-important-sub').textContent = '今日新增 ' + s.today_important + ' 封 · 共 ' + s.total_messages + ' 封';
  $('stat-pending').textContent = s.pending_reply_count;
  $('stat-pending-sub').textContent = '今日需处理 ' + s.today_pending_reply + ' 封';
  $('stat-processed').textContent = s.ai_processed_count;
  $('stat-processed-sub').textContent = '覆盖率 ' + (s.total_messages ? Math.round((s.ai_processed_count * 100) / s.total_messages) : 0) + '%';

  const brief = data.briefing;
  $('brief-headline').textContent = brief.headline;
  const briefList = $('brief-items');
  clear(briefList);
  if (!brief.items.length) {
    briefList.append(node('p', '当前暂无需要重点关注的简报事项。', 'muted'));
  } else {
    for (const item of brief.items) {
      const row = node('button', undefined, 'brief-item');
      row.type = 'button';
      row.append(
        node('span', undefined, 'dot dot-' + (item.urgency || 'info')),
        node('span', senderDisplay(item.sender) + '：' + (item.summary || item.subject || '无摘要'), 'brief-text'),
        node('span', item.badge || '', 'muted')
      );
      row.onclick = act(() => openEmailModal(item.folder_id, item.id));
      briefList.append(row);
    }
  }
  const cov = brief.coverage || {};
  $('brief-meta').textContent =
    (brief.scope === 'today' ? '基于今日已分析邮件' : '今日无新邮件，展示最近重点待办') +
    ' · 已覆盖 ' + (cov.classified ?? 0) + '/' + (cov.total ?? 0) + ' 封 · 生成于 ' + shortTime(brief.generated_at);

  const prioBox = $('priority-list');
  clear(prioBox);
  if (!data.priority_emails.length) {
    prioBox.append(node('p', '暂无待优先处理的高优或待回复邮件。', 'muted'));
  } else {
    for (const mail of data.priority_emails) {
      const btn = node('button', undefined, 'prio-row');
      btn.type = 'button';
      const left = node('div', undefined, 'prio-left');
      left.append(node('span', senderInitial(mail.sender), 'avatar'));
      const body = node('div', undefined, 'prio-body');
      body.append(
        node('div', (mail.is_read ? '' : '● ') + senderDisplay(mail.sender), 'prio-sender'),
        node('div', mail.summary || mail.subject || '无主题', 'prio-sub')
      );
      left.append(body);
      const right = node('div', undefined, 'prio-right');
      right.append(node('span', mail.badge, 'prio-badge ' + mail.urgency), node('span', shortTime(mail.received_at), 'prio-time'));
      btn.append(left, right);
      btn.onclick = act(() => openEmailModal(mail.folder_id, mail.id));
      prioBox.append(btn);
    }
  }

  const catBox = $('category-bars');
  clear(catBox);
  if (!data.categories.length) {
    catBox.append(node('p', '尚未生成分类统计（等待 AI 分析或本地同步）。', 'muted'));
  } else {
    for (const c of data.categories) {
      const row = node('button', undefined, 'cat-bar-row');
      row.type = 'button';
      const track = node('div', undefined, 'cat-track');
      const fill = node('div', undefined, 'cat-fill fill-' + c.category);
      fill.style.width = Math.max(2, c.percentage) + '%';
      track.append(fill);
      row.append(
        node('span', categoryLabels[c.category] || c.category, 'cat-bar-name'),
        track,
        node('span', c.percentage + '%', 'cat-bar-pct')
      );
      row.onclick = act(async () => {
        selectedCategoryView = c.category;
        await page('categories');
      });
      catBox.append(row);
    }
  }

  const sys = data.system || {};
  drawTaskStatus(sys);
}

function drawTaskStatus(sys) {
  const tasks = sys.tasks || {};
  const taskSummary = Object.entries(tasks)
    .map(([k, v]) => ({ queued: '等待', running: '处理中', completed: '完成', failed: '失败', skipped: '已跳过' }[k] || k) + ' ' + v)
    .join(' / ');
  $('status-tasks').textContent =
    'AI 工作器' + (sys.ai_worker_enabled ? '开启' : '关闭') + (taskSummary ? ' · ' + taskSummary : '');
  const failed = Number(tasks.failed || 0);
  for (const id of ['retry-failed', 'models-retry-failed']) {
    const b = $(id);
    if (b) {
      b.hidden = failed <= 0;
      b.textContent = '重试失败任务（' + failed + '）';
    }
  }
  $('status-sync').textContent =
    (sys.sync_enabled ? 'Outlook 同步中' : '离线快照模式') + ' · 最近同步：' + date(sys.last_sync);
  $('mode').textContent = (sys.dry_run ? 'Dry Run 预览' : '真实移动') + ' · ' + (sys.sync_enabled ? '在线同步' : '本地离线');
}

function drawModelState(status) {
  const online = status === 'ok';
  $('llm-dot').className = 'dot ' + (online ? 'dot-ok' : 'dot-offline');
  $('status-llm').textContent = modelLabel(status);
}

async function refreshDashboard() {
  const dash = await api('/dashboard?timezone=' + encodeURIComponent(userTimezone));
  renderDashboard(dash);
  api('/model-status')
    .then((m) => drawModelState(m.status))
    .catch(() => drawModelState('offline'));
}

/* ---------- Folders & Inbox ---------- */
function options(select, values, empty) {
  select.replaceChildren();
  if (empty !== undefined) select.append(new Option(empty, ''));
  for (const v of values) select.append(new Option(v.name, v.id));
}

async function loadFolders() {
  folders = (await api('/folders')).items;
  const folderOpts = folders.map((f) => ({ id: f.id, name: f.name || (f.is_inbox ? 'Inbox' : '文件夹 ' + f.id.slice(0, 8)) }));
  options($('folders'), folderOpts);
  const inbox = folders.find((f) => f.is_inbox);
  if (inbox) $('folders').value = inbox.id;

  options($('target'), folderOpts, '仅分类，不建议移动');
  options($('assistant-folder'), [
    { id: 'all', name: '全部已同步文件夹' },
    { id: 'inbox', name: '收件箱 (Inbox)' },
    ...folders.filter((f) => !f.is_inbox).map((f) => ({ id: f.id, name: f.name || f.id.slice(0, 8) })),
  ]);
  options($('filter-folder'), [
    { id: 'all', name: '全部已同步文件夹' },
    { id: 'inbox', name: '收件箱 (Inbox)' },
    ...folders.filter((f) => !f.is_inbox).map((f) => ({ id: f.id, name: f.name || f.id.slice(0, 8) })),
  ]);
}

async function loadMessages() {
  clear('messages');
  clear('detail');
  const id = $('folders').value;
  if (!id) {
    $('messages').textContent = '尚无同步的文件夹';
    return;
  }
  const data = await api('/folders/' + encodeURIComponent(id) + '/messages?offset=' + offset);
  const filtered = inboxCategoryFilter ? data.items.filter((m) => m.category === inboxCategoryFilter) : data.items;
  $('pagination').textContent = data.count
    ? '第 ' + (offset + 1) + '–' + Math.min(offset + 20, data.count) + ' 条 / 共 ' + data.count + ' 条' + (inboxCategoryFilter ? '（本页筛选 ' + filtered.length + ' 条）' : '')
    : '暂无邮件';
  $('previous').disabled = offset === 0;
  $('next').disabled = offset + 20 >= data.count;

  if (!filtered.length) {
    $('messages').append(node('p', inboxCategoryFilter ? '本页暂无该分类邮件，请翻页或切换分类筛选。' : '当前文件夹暂无邮件。', 'muted'));
    return;
  }

  for (const mail of filtered) {
    const item = node('article', undefined, 'item');
    const inline = node('div', undefined, 'inline-detail');
    inline.hidden = true;
    const head = node('div', undefined, 'item-head');
    if (!mail.is_read) head.append(node('span', '●', 'unread-dot'));
    head.append(categoryTag(mail.category), node('strong', mail.subject || '无主题'));
    item.append(head, node('p', senderDisplay(mail.sender) + ' · ' + date(mail.received_at), 'muted'));

    const acts = node('div', undefined, 'result-actions');
    acts.append(
      button('查看', () => detail(id, mail.id, inline)),
      button('摘要', async () => {
        inline.hidden = false;
        inline.replaceChildren(node('p', '正在生成摘要…', 'muted'));
        try {
          const res = await api('/summaries', 'POST', { mode: 'selected', message_ids: [mail.id] });
          const entry = (res.items && res.items[0]) || null;
          inline.replaceChildren();
          const ih = node('div', undefined, 'inline-head');
          ih.append(node('strong', '邮件摘要'), button('收起', () => { inline.hidden = true; inline.replaceChildren(); }));
          inline.append(ih);
          if (entry) {
            inline.append(node('p', entry.summary || '暂无摘要'));
            if (entry.quote) inline.append(node('p', '原文引用：「' + entry.quote + '」', 'muted'));
          } else {
            inline.append(node('p', '暂无可用摘要', 'muted'));
          }
        } catch (e) {
          inline.hidden = true;
          inline.replaceChildren();
          throw e;
        }
      })
    );
    item.append(acts, inline);
    $('messages').append(item);
  }
}

async function detail(folder, id, container) {
  const data = await api('/folders/' + encodeURIComponent(folder) + '/messages/' + encodeURIComponent(id));
  const targetBox = container || $('detail');
  targetBox.hidden = false;
  targetBox.replaceChildren();
  const head = node('div', undefined, 'inline-head');
  head.append(node('strong', data.subject || '无主题'), button('收起', () => { targetBox.hidden = true; targetBox.replaceChildren(); }));
  targetBox.append(
    head,
    node('p', senderDisplay(data.sender), 'muted'),
    node('div', data.body_text || '本地正文不可用，可能尚未同步或已到期清理。', 'mail-body')
  );
  const result = node('div', undefined, 'result-actions');
  targetBox.append(result);
  result.append(
    button('查看分类详情', async () => {
      targetBox.append(node('pre', JSON.stringify(await api('/classifications/' + encodeURIComponent(id)), null, 2), 'result'));
    })
  );
  const target = node('select');
  target.setAttribute('aria-label', '移动目标');
  options(target, folders.filter((f) => f.id !== folder).map((f) => ({ id: f.id, name: f.name || f.id.slice(0, 8) })), '选择目标文件夹');
  result.append(target);
  if (folders.find((f) => f.id === folder)?.is_inbox) {
    result.append(
      button(config.dry_run ? '移动预览' : '手动移动', async () => {
        if (!target.value) throw Error('请先选择目标文件夹');
        if (!config.dry_run && !confirm('将此邮件移动到所选文件夹？操作将记录审计。')) return;
        const request_key = crypto.randomUUID();
        const operation = await api('/moves', 'POST', { message_id: id, target_folder_id: target.value, request_key });
        targetBox.append(node('pre', JSON.stringify(operation, null, 2), 'result'));
        if (operation.state === 'completed') await loadMessages();
      })
    );
  }
}

/* ---------- Todos & Categories Views ---------- */
async function loadTodos() {
  const box = $('todos-list');
  box.replaceChildren(node('p', '正在加载待处理邮件…', 'muted'));
  const data = await api('/search', 'POST', {
    query: '',
    mode: 'keyword',
    timezone: userTimezone,
    limit: 50,
    offset: 0,
    filters: { action_required_only: true, date_range: 'all', folder_id: 'all', unread_only: false },
  });
  box.replaceChildren();
  if (!data.results.length) {
    box.append(node('p', '暂无需要处理的待办邮件。', 'muted'));
    return;
  }
  for (const item of data.results) {
    const card = node('article', undefined, 'item');
    const head = node('div', undefined, 'item-head');
    if (item.is_read === false) head.append(node('span', '●', 'unread-dot'));
    head.append(categoryTag(item.category), node('strong', item.subject || '无主题'));
    card.append(head, node('p', senderDisplay(item.sender) + ' · ' + date(item.received_at), 'muted'));
    if (item.summary) card.append(node('p', item.summary));
    if (item.quote) card.append(node('p', '原文引用：「' + item.quote + '」', 'muted'));
    const acts = node('div', undefined, 'result-actions');
    if (item.folder_id && item.id) acts.append(button('查看原邮件', () => openEmailModal(item.folder_id, item.id)));
    card.append(acts);
    box.append(card);
  }
}

async function loadCategoryView(cat = selectedCategoryView) {
  selectedCategoryView = cat;
  const pills = $('category-pills');
  pills.replaceChildren();
  for (const key of categories) {
    const b = node('button', categoryLabels[key] || key, 'seg-btn' + (key === selectedCategoryView ? ' active' : ''));
    b.type = 'button';
    b.onclick = act(() => loadCategoryView(key));
    pills.append(b);
  }
  const box = $('category-results');
  box.replaceChildren(node('p', '正在加载分类邮件…', 'muted'));
  const data = await api('/search', 'POST', {
    query: '',
    mode: 'keyword',
    timezone: userTimezone,
    limit: 50,
    offset: 0,
    filters: { category: selectedCategoryView, date_range: 'all', folder_id: 'all', unread_only: false, action_required_only: false },
  });
  box.replaceChildren();
  box.append(node('p', '共 ' + data.total + ' 封（展示最近 ' + data.results.length + ' 封）', 'muted'));
  if (!data.results.length) {
    box.append(node('p', '该分类下暂无邮件。', 'muted'));
    return;
  }
  for (const item of data.results) {
    const card = node('article', undefined, 'item');
    const head = node('div', undefined, 'item-head');
    if (item.is_read === false) head.append(node('span', '●', 'unread-dot'));
    head.append(categoryTag(item.category), node('strong', item.subject || '无主题'));
    card.append(head, node('p', senderDisplay(item.sender) + ' · ' + date(item.received_at), 'muted'));
    if (item.summary) card.append(node('p', item.summary));
    const acts = node('div', undefined, 'result-actions');
    if (item.folder_id && item.id) acts.append(button('查看原邮件', () => openEmailModal(item.folder_id, item.id)));
    card.append(acts);
    box.append(card);
  }
}

/* ---------- Rules / Models / Settings ---------- */
async function settings() {
  await Promise.all([refreshMailConnection(), loadOllamaSettings(), loadSyncSettings()]);
  config = await api('/settings');
  $('months').value = config.body_retention_months;
  clear('configuration');
  const dl = node('dl');
  const cfgLabels = {
    body_retention_months: '正文保留（月）',
    lookback_months: '同步时间范围（月）',
    sync_scope: '同步文件夹范围',
    sync_interval: '同步间隔（秒）',
    sync_enabled: '持续同步',
    dry_run: 'Dry Run',
    auto_move_enabled: '自动移动',
    provider: 'AI Provider',
    classifier_model: '分类模型',
    summary_model: '摘要模型',
    assistant_model: '助手模型',
    schedule_mode: '同步模式',
    timezone_name: '所在时区',
    quiet_enabled: '静默时段',
  };
  for (const [key, value] of Object.entries(config)) {
    dl.append(node('dt', cfgLabels[key] || key), node('dd', typeof value === 'boolean' ? (value ? '开启' : '关闭') : String(value)));
  }
  $('configuration').append(dl);
}

const commonTimezones = [
  'Europe/Berlin', 'UTC', 'Asia/Shanghai', 'Asia/Tokyo',
  'Europe/London', 'America/New_York', 'America/Los_Angeles',
];

function fillSyncTimezones(selected) {
  const select = $('sync-timezone');
  clear(select);
  const items = [...new Set([selected, userTimezone, ...commonTimezones].filter(Boolean))];
  for (const tz of items) {
    const opt = node('option', tz);
    opt.value = tz;
    select.append(opt);
  }
  if (selected) select.value = selected;
}

function updateSyncSettingsUI() {
  const lookback = Number($('sync-lookback-months').value || 1);
  const scope = $('sync-scope').value;
  const mode = $('sync-schedule-mode').value;
  const intervalVal = Number($('sync-interval-seconds').value || 30);

  $('sync-interval-group').hidden = mode !== 'interval';
  $('sync-scheduled-group').hidden = mode !== 'scheduled';
  $('sync-quiet-group').hidden = !$('sync-quiet-enabled').checked;
  $('sync-scope-note').hidden = scope !== 'all';

  for (const chip of document.querySelectorAll('#sync-lookback-chips [data-lookback]')) {
    chip.classList.toggle('active', Number(chip.dataset.lookback) === lookback);
  }
  for (const chip of document.querySelectorAll('#sync-interval-chips [data-interval]')) {
    chip.classList.toggle('active', Number(chip.dataset.interval) === intervalVal);
  }

  const retentionMonths = syncSavedSnapshot ? syncSavedSnapshot.body_retention_months : 1;
  const retentionWarn = $('sync-retention-warn');
  if (lookback > retentionMonths) {
    $('sync-retention-warn-text').textContent =
      '当前本地正文仅保留 ' + retentionMonths + ' 个月，小于拉取范围 ' + lookback + ' 个月；超出期限的旧正文会被自动清理。';
    retentionWarn.hidden = false;
  } else {
    retentionWarn.hidden = true;
    $('sync-align-retention').checked = false;
  }

  const expanded = syncSavedSnapshot && (
    lookback > syncSavedSnapshot.lookback_months ||
    (scope === 'all' && syncSavedSnapshot.sync_scope !== 'all')
  );
  $('sync-backfill-box').hidden = !expanded;
  if (!expanded) {
    $('sync-reset-cursors').checked = false;
    $('sync-trigger-now').checked = false;
  }
}

async function loadSyncSettings() {
  const data = await api('/settings/sync');
  syncSavedSnapshot = data;
  $('sync-lookback-months').value = data.lookback_months;
  $('sync-scope').value = data.sync_scope;
  $('sync-schedule-mode').value = data.schedule_mode;
  $('sync-interval-seconds').value = data.interval_seconds;
  $('sync-schedule-times').value = (data.schedule_times || []).join(', ');
  $('sync-quiet-enabled').checked = !!data.quiet_enabled;
  $('sync-quiet-start').value = data.quiet_start || '23:00';
  $('sync-quiet-end').value = data.quiet_end || '07:00';
  fillSyncTimezones(data.timezone_name || userTimezone);
  $('sync-align-retention').checked = false;
  $('sync-reset-cursors').checked = false;
  $('sync-trigger-now').checked = false;
  $('sync-settings-status').textContent = [
    data.source === 'personal' ? '当前使用：个人同步策略' : '当前使用：服务器默认策略',
    data.sync_enabled ? '后台自动同步已开启' : '后台自动同步未开启（仅手动）',
    '上次同步：' + (data.last_sync ? date(data.last_sync) : '暂无'),
    '下次计划：' + (data.next_scheduled_at ? date(data.next_scheduled_at) : (data.schedule_mode === 'manual' ? '仅手动' : '等待调度')),
  ].join(' ｜ ');
  updateSyncSettingsUI();
}

for (const chip of document.querySelectorAll('#sync-lookback-chips [data-lookback]')) {
  chip.onclick = () => {
    $('sync-lookback-months').value = chip.dataset.lookback;
    updateSyncSettingsUI();
  };
}
for (const chip of document.querySelectorAll('#sync-interval-chips [data-interval]')) {
  chip.onclick = () => {
    $('sync-interval-seconds').value = chip.dataset.interval;
    updateSyncSettingsUI();
  };
}
for (const id of ['sync-lookback-months', 'sync-scope', 'sync-schedule-mode', 'sync-interval-seconds', 'sync-quiet-enabled']) {
  $(id).addEventListener('change', updateSyncSettingsUI);
  $(id).addEventListener('input', updateSyncSettingsUI);
}

$('sync-settings-form').onsubmit = act(async () => {
  const mode = $('sync-schedule-mode').value;
  const timesRaw = $('sync-schedule-times').value.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
  const times = mode === 'scheduled' ? timesRaw : (timesRaw.length ? timesRaw : ['08:00', '13:00', '19:00']);
  if (!times.length) throw Error('invalid_schedule_times');
  const body = {
    lookback_months: Number($('sync-lookback-months').value),
    sync_scope: $('sync-scope').value,
    schedule_mode: mode,
    interval_seconds: Number($('sync-interval-seconds').value),
    schedule_times: times,
    quiet_enabled: $('sync-quiet-enabled').checked,
    quiet_start: $('sync-quiet-start').value || '23:00',
    quiet_end: $('sync-quiet-end').value || '07:00',
    timezone_name: $('sync-timezone').value,
    align_retention: !$('sync-retention-warn').hidden && $('sync-align-retention').checked,
    reset_cursors: !$('sync-backfill-box').hidden && $('sync-reset-cursors').checked,
    trigger_sync: !$('sync-backfill-box').hidden && $('sync-trigger-now').checked,
  };
  const res = await api('/settings/sync', 'PUT', body);
  await settings();
  const notes = ['同步策略已保存并热生效。'];
  if (res.retention_aligned) notes.push('正文保留期限已同步延长至 ' + res.lookback_months + ' 个月。');
  if (res.cursors_reset) notes.push('已重置 ' + res.cursors_reset + ' 个文件夹游标。');
  if (res.sync_started) notes.push('已触发一轮同步。');
  $('notice').textContent = notes.join('');
});

$('sync-settings-reset').onclick = act(async () => {
  await api('/settings/sync', 'DELETE');
  await settings();
  $('notice').textContent = '已恢复服务器默认同步策略。';
});

$('sync-settings-now').onclick = act(async () => {
  $('sync-settings-now').disabled = true;
  try {
    await api('/sync/start', 'POST');
    $('notice').textContent = '已触发一轮手动同步。';
  } finally {
    $('sync-settings-now').disabled = false;
    await Promise.all([loadSyncSettings(), refreshSync()]);
  }
});

const ollamaTasks = ['classifier', 'summary', 'assistant'];

function setOllamaHealthBadge(text, state = '') {
  const badge = $('ollama-health-badge');
  if (!badge) return;
  badge.textContent = text;
  badge.classList.remove('is-ok', 'is-offline');
  if (state === 'ok') badge.classList.add('is-ok');
  else if (state === 'offline') badge.classList.add('is-offline');
}

function renderOllamaOriginChips(origins) {
  const container = $('ollama-origin-chips');
  if (!container) return;
  clear(container);
  for (const origin of origins || []) {
    const chip = node('button', origin, 'origin-chip');
    chip.type = 'button';
    chip.title = '点击填入此允许的服务地址';
    chip.onclick = () => {
      $('ollama-url').value = origin;
      ollamaTestedURL = '';
      $('ollama-save').disabled = true;
      $('ollama-apply-all').disabled = true;
      $('ollama-result').textContent = '已填入允许的服务地址，请点击测试连接。';
    };
    container.append(chip);
  }
}

function ollamaChoices(models, selected = {}) {
  for (const task of ollamaTasks) {
    const select = $('ollama-' + task);
    clear(select);
    for (const model of models) {
      const option = node('option', model);
      option.value = model;
      select.append(option);
    }
    if (models.includes(selected[task])) select.value = selected[task];
  }
}

async function loadOllamaSettings() {
  const generation = epoch;
  const saved = await api('/settings/ollama');
  if (generation !== epoch) return;
  $('ollama-name').value = saved.name;
  $('ollama-url').value = saved.base_url;
  $('ollama-source').textContent = saved.source === 'personal' ? '当前使用：个人连接' : '当前使用：服务器默认连接';
  $('ollama-allowed').textContent = '允许的服务地址：' + (saved.allowed_origins.join('、') || '尚未配置，请联系管理员') + '。新增服务器需由管理员加入允许列表。';
  renderOllamaOriginChips(saved.allowed_origins);
  $('ollama-worker-note').textContent = saved.ai_worker_enabled ? '后台分类已启用。' : '后台分类当前未启用；保存模型连接不会开启后台任务，手动摘要和 Assistant 可使用此连接。';
  $('ollama-embedding-note').textContent = saved.embedding_model
    ? '向量检索模型（只读）：' + saved.embedding_model + '（固定使用服务器配置，避免混用索引）'
    : '向量检索模型（只读）：未启用。';
  const selected = {};
  for (const task of ollamaTasks) selected[task] = saved[task + '_model'];
  ollamaChoices([...new Set(Object.values(selected))], selected);
  ollamaTestedURL = '';
  $('ollama-save').disabled = true;
  $('ollama-apply-all').disabled = true;
  $('ollama-result').textContent = '修改前请先测试连接并刷新模型列表。';
  setOllamaHealthBadge('检测中');
  try {
    const statusData = await api('/model-status');
    if (generation !== epoch) return;
    if (statusData.status === 'ok') setOllamaHealthBadge('在线', 'ok');
    else if (statusData.status === 'not_configured') setOllamaHealthBadge('未配置');
    else setOllamaHealthBadge('离线', 'offline');
  } catch {
    if (generation === epoch) setOllamaHealthBadge('离线', 'offline');
  }
}

$('ollama-url').addEventListener('input', () => {
  ollamaTestedURL = '';
  $('ollama-save').disabled = true;
  $('ollama-apply-all').disabled = true;
  $('ollama-result').textContent = '地址已修改，请重新测试连接。';
});

$('ollama-apply-all').onclick = () => {
  const model = $('ollama-classifier').value;
  if (!model) return;
  $('ollama-summary').value = model;
  $('ollama-assistant').value = model;
  $('ollama-result').textContent = '已将 ' + model + ' 应用到分类、摘要和 Assistant，点击保存生效。';
};

$('ollama-test').onclick = act(async () => {
  const input = $('ollama-url').value.trim();
  const generation = epoch;
  $('ollama-test').disabled = true;
  $('ollama-save').disabled = true;
  $('ollama-apply-all').disabled = true;
  ollamaTestedURL = '';
  $('ollama-result').textContent = '正在连接 Ollama…';
  try {
    const selected = {};
    for (const task of ollamaTasks) selected[task] = $('ollama-' + task).value;
    const data = await api('/settings/ollama/test', 'POST', { base_url: input });
    if ($('ollama-url').value.trim() !== input) return;
    ollamaChoices(data.models, selected);
    ollamaTestedURL = input;
    $('ollama-save').disabled = data.models.length === 0;
    $('ollama-apply-all').disabled = data.models.length === 0;
    const latencyText = typeof data.latency_ms === 'number' ? '（耗时 ' + data.latency_ms + ' ms）' : '';
    if (typeof data.latency_ms === 'number') setOllamaHealthBadge('在线 · ' + data.latency_ms + ' ms', 'ok');
    else setOllamaHealthBadge('在线', 'ok');
    $('ollama-result').textContent = data.models.length
      ? '连接成功' + latencyText + '，发现 ' + data.models.length + ' 个已安装模型。请选择后保存。'
      : '连接成功' + latencyText + '，但没有已安装的模型，请先在 Ollama 服务器安装模型。';
  } catch (error) {
    if (generation === epoch) {
      $('ollama-result').textContent = '测试未成功，原配置保持不变。';
      setOllamaHealthBadge('离线', 'offline');
    }
    throw error;
  } finally {
    if (generation === epoch) $('ollama-test').disabled = false;
  }
});

$('ollama-form').onsubmit = act(async () => {
  const url = $('ollama-url').value.trim();
  if (!ollamaTestedURL || ollamaTestedURL !== url) throw Error('请先测试连接并读取模型。');
  const body = { name: $('ollama-name').value.trim(), base_url: url };
  for (const task of ollamaTasks) body[task + '_model'] = $('ollama-' + task).value;
  await api('/settings/ollama', 'PUT', body);
  await settings();
  $('notice').textContent = '个人 Ollama 连接已保存，后续请求与分类任务使用新配置。';
});

$('ollama-reset').onclick = act(async () => {
  await api('/settings/ollama', 'DELETE');
  await settings();
  $('notice').textContent = '已恢复服务器默认模型连接。';
});

function resetRule() {
  editing = null;
  $('rule-form').reset();
  $('rule-title').textContent = '新建规则';
}

function ruleBody() {
  const conditions = {};
  for (const key of ['sender_equals', 'sender_domain', 'subject_contains', 'body_contains', 'category_is']) {
    const value = $(key.replaceAll('_', '-')).value.trim();
    if (value) conditions[key] = value;
  }
  if (!Object.keys(conditions).length) throw Error('请至少填写一项匹配条件');
  return {
    name: $('rule-name').value,
    priority: Number($('priority').value),
    enabled: $('enabled').checked,
    definition: { conditions, action: { category: $('category').value, move_to_folder_id: $('target').value || null } },
  };
}

async function loadRules() {
  rules = (await api('/rules')).items;
  clear('rule-list');
  if (!rules.length) $('rule-list').append(node('p', '还没有规则。创建一条规则后，可先运行历史 Dry Run。', 'muted'));
  for (const rule of rules) {
    const item = node('article', undefined, 'item');
    item.append(
      node('strong', rule.name),
      node('p', (rule.enabled ? '已启用' : '已禁用') + ' · 优先级 ' + rule.priority + ' · 分类 ' + (categoryLabels[rule.definition.action.category] || rule.definition.action.category), 'muted')
    );
    const acts = node('div', undefined, 'result-actions');
    acts.append(
      button('编辑', () => {
        editing = rule.id;
        $('rule-title').textContent = '编辑规则';
        $('rule-name').value = rule.name;
        $('priority').value = rule.priority;
        $('category').value = rule.definition.action.category;
        $('target').value = rule.definition.action.move_to_folder_id || '';
        $('enabled').checked = rule.enabled;
        for (const key of ['sender_equals', 'sender_domain', 'subject_contains', 'body_contains', 'category_is']) {
          $(key.replaceAll('_', '-')).value = rule.definition.conditions[key] || '';
        }
      }),
      button(rule.enabled ? '禁用' : '启用', async () => {
        await api('/rules/' + encodeURIComponent(rule.id), 'PUT', { ...rule, enabled: !rule.enabled, id: undefined });
        await loadRules();
      }),
      button('历史测试', async () => showData('rule-result', await api('/rules/' + encodeURIComponent(rule.id) + '/dry-run', 'POST', { limit: 100 })))
    );
    item.append(acts);
    $('rule-list').append(item);
  }

  const moves = (await api('/moves')).items;
  clear('move-history');
  for (const move of moves) {
    const item = node('article', undefined, 'item');
    item.append(node('strong', move.kind + ' · ' + move.state), node('p', date(move.created_at) + ' · ' + move.id, 'muted'));
    if (move.state === 'completed' && move.kind !== 'undo') {
      item.append(
        button(config.dry_run ? '撤销预览' : '撤销移动', async () => {
          if (!confirm('核对邮件位置后撤销此移动？')) return;
          const result = await api('/moves/' + encodeURIComponent(move.id) + '/undo', 'POST', { request_key: crypto.randomUUID() });
          $('notice').textContent = '撤销操作：' + result.state;
          await loadRules();
        })
      );
    }
    $('move-history').append(item);
  }
  if (!moves.length) $('move-history').append(node('p', '尚无移动记录', 'muted'));

  const runs = (await api('/rule-runs')).items;
  clear('runs');
  for (const run of runs) {
    const item = node('div', undefined, 'item');
    item.append(
      node('p', date(run.created_at) + ' · 扫描 ' + run.scanned + ' · 匹配 ' + run.matched + ' · 冲突 ' + run.conflicts),
      button('查看预览', async () => {
        item.append(node('pre', JSON.stringify(await api('/rule-runs/' + encodeURIComponent(run.id)), null, 2), 'result'));
      })
    );
    $('runs').append(item);
  }
}

async function loadModelsPage() {
  const [dash, model, clsHist, auditData] = await Promise.all([
    api('/dashboard?timezone=' + encodeURIComponent(userTimezone)),
    api('/model-status'),
    api('/classification-history'),
    api('/audit'),
  ]);
  drawModelState(model.status);
  drawTaskStatus(dash.system);
  const box = $('models-status-box');
  box.replaceChildren();
  const dl = node('dl');
  dl.append(
    node('dt', 'LLM 状态'), node('dd', modelLabel(model.status)),
    node('dt', '主模型'), node('dd', dash.system.llm_model || '—'),
    node('dt', '向量模型'), node('dd', dash.system.embedding_model || '未启用'),
    node('dt', '最后同步'), node('dd', date(dash.system.last_sync)),
    node('dt', '任务队列'), node('dd', $('status-tasks').textContent)
  );
  box.append(dl);

  clear('classification-history');
  for (const item of clsHist.items) {
    const entry = node('article', undefined, 'item');
    entry.append(
      node('strong', (categoryLabels[item.category] || item.category) + ' · ' + Math.round(item.confidence * 100) + '%'),
      node('p', item.summary),
      node('p', date(item.created_at) + ' · ' + item.method, 'muted')
    );
    $('classification-history').append(entry);
  }
  if (!clsHist.items.length) $('classification-history').append(node('p', '尚无分类记录', 'muted'));

  clear('audit');
  for (const ev of auditData.items) {
    $('audit').append(node('p', date(ev.created_at) + ' · ' + ev.action + ' · ' + ev.outcome, 'item'));
  }
}

/* ---------- Navigation & Events ---------- */
async function page(name, skipLoad = false) {
  currentPage = name;
  $('sidebar').classList.remove('mobile-open');
  $('mobile-menu-btn').setAttribute('aria-expanded', 'false');
  for (const p of document.querySelectorAll('.page')) p.hidden = p.id !== name;
  for (const b of document.querySelectorAll('[data-page]')) b.classList.toggle('active', b.dataset.page === name);
  if (skipLoad) return;
  if (name === 'overview') await Promise.all([refreshDashboard(), refreshSync()]);
  if (name === 'inbox') await loadMessages();
  if (name === 'todos') await loadTodos();
  if (name === 'categories') await loadCategoryView(selectedCategoryView);
  if (name === 'rules') await loadRules();
  if (name === 'models') await loadModelsPage();
  if (name === 'settings') await settings();
}

async function handleRetryFailed() {
  if (!confirm('将把失败的分类任务重新放回队列并调用本地 AI 补跑一次，是否继续？')) return;
  const res = await api('/tasks/retry-failed', 'POST');
  $('notice').textContent = res.requeued ? '已重新排队 ' + res.requeued + ' 条失败分类任务。' : '当前没有失败任务需要重试。';
  if (currentPage === 'overview') await refreshDashboard();
  if (currentPage === 'models') await loadModelsPage();
}

async function events(generation) {
  while (token && generation === epoch) {
    try {
      const response = await fetch('/api/v1/events', {
        headers: {},
        cache: 'no-store',
        credentials: 'same-origin',
        signal: abort.signal,
      });
      if (generation !== epoch) return;
      if (response.status === 401) {
        clearSessionUI();
        throw Error('登录已失效');
      }
      if (!response.ok) throw Error('实时连接不可用');
      $('conn-dot').className = 'dot dot-ok';
      $('connection').textContent = '实时已连接';
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let pending = '';
      while (true) {
        const { value, done } = await reader.read();
        if (done || epoch !== generation) break;
        pending += decoder.decode(value, { stream: true });
        let end;
        while ((end = pending.indexOf('\n\n')) >= 0) {
          const frame = pending.slice(0, end);
          pending = pending.slice(end + 2);
          if (frame.startsWith('event: snapshot')) {
            const line = frame.split('\n').find((x) => x.startsWith('data: '));
            if (line) {
              const snap = JSON.parse(line.slice(6));
              if (snap.model_status) drawModelState(snap.model_status);
              drawTaskStatus(snap);
            }
          }
        }
      }
    } catch (error) {
      if (error.name === 'AbortError' || epoch !== generation) return;
    }
    if (generation !== epoch) return;
    $('conn-dot').className = 'dot dot-offline';
    $('connection').textContent = '重连中';
    await new Promise((resolve) => setTimeout(resolve, 3000));
  }
}

/* ---------- Bindings ---------- */
initIcons();
options($('category'), categories.map((x) => ({ id: x, name: categoryLabels[x] || x })));
options($('category-is'), categories.map((x) => ({ id: x, name: categoryLabels[x] || x })), '不限');
options($('filter-category'), categories.map((x) => ({ id: x, name: categoryLabels[x] || x })), '全部分类');
options($('inbox-cat-filter'), categories.map((x) => ({ id: x, name: categoryLabels[x] || x })), '全部分类');

async function enterWorkspace(data) {
  token = data.csrf_token;
  epoch++;
  $('password').value = '';
  $('confirm-password').value = '';
  $('login').hidden = true;
  $('workspace').hidden = false;
  offset = 0;
  await Promise.all([settings(), loadFolders()]);
  await page('overview');
  events(epoch);
}

function setAuthMode(value) {
  registering = value;
  $('auth-title').textContent = registering ? '注册账号' : '账号登录';
  $('auth-submit').textContent = registering ? '注册并登录 →' : '登录 →';
  $('auth-toggle').textContent = registering ? '已有账号？登录' : '没有账号？注册';
  $('confirm-label').hidden = !registering;
  $('confirm-password').required = registering;
  $('password').autocomplete = registering ? 'new-password' : 'current-password';
}
$('auth-toggle').onclick = () => setAuthMode(!registering);

$('login-form').onsubmit = act(async () => {
  if (registering && $('password').value !== $('confirm-password').value) throw Error('两次输入的密码不一致');
  const data = await api(registering ? '/auth/register' : '/auth/login', 'POST', {
    username: $('username').value.trim(), password: $('password').value,
  });
  await enterWorkspace(data);
});

$('logout').onclick = act(async () => {
  await api('/auth/logout', 'POST', {});
  clearSessionUI();
});

async function restoreSession() {
  const generation = epoch;
  const response = await fetch('/api/v1/auth/me', { credentials: 'same-origin', cache: 'no-store' });
  if (response.ok) {
    const data = await response.json();
    if (generation === epoch) await enterWorkspace(data);
  }
}
restoreSession().catch(fail);
window.addEventListener('pageshow', event => { if (event.persisted) restoreSession().catch(fail); });

$('mobile-menu-btn').onclick = () => {
  const open = !$('sidebar').classList.contains('mobile-open');
  $('sidebar').classList.toggle('mobile-open', open);
  $('mobile-menu-btn').setAttribute('aria-expanded', open ? 'true' : 'false');
};

for (const b of document.querySelectorAll('[data-page]')) {
  b.onclick = act(() => page(b.dataset.page));
}

$('top-search-btn').onclick = act(async () => {
  if (currentPage !== 'overview') await page('overview');
  setSearchOpen(!searchState.open, !searchState.open);
});
$('top-notify-btn').onclick = act(() => page('todos'));
$('top-settings-btn').onclick = act(() => page('settings'));

$('search-toggle').onclick = () => setSearchOpen(!searchState.open, !searchState.open);
$('advanced-toggle').onclick = () => {
  searchState.advancedOpen = !searchState.advancedOpen;
  syncSearchDOM();
};
for (const btn of document.querySelectorAll('[data-search-mode]')) {
  btn.onclick = () => {
    searchState.mode = btn.dataset.searchMode;
    syncSearchDOM();
  };
}
$('search-input').oninput = () => {
  searchState.query = $('search-input').value;
};
$('search-reset').onclick = () => resetSearchState(true);
$('search-panel').onsubmit = act(() => runSearch(0));
$('search-prev').onclick = act(() => runSearch(Math.max(0, searchState.offset - searchState.limit)));
$('search-next').onclick = act(() => runSearch(searchState.offset + searchState.limit));
$('search-page-edit').onclick = act(async () => {
  await page('overview');
  setSearchOpen(true, true);
});

$('card-today').onclick = act(async () => {
  resetSearchState(false);
  searchState.mode = 'keyword';
  searchState.filters.date_range = 'today';
  writeSearchInputs();
  await runSearch(0);
});
$('card-important').onclick = act(async () => {
  resetSearchState(false);
  searchState.mode = 'keyword';
  searchState.filters.category = 'application';
  writeSearchInputs();
  await runSearch(0);
});
$('card-pending').onclick = act(() => page('todos'));
$('card-processed').onclick = act(() => page('models'));

$('goto-todos').onclick = act(() => page('todos'));
$('goto-categories').onclick = act(() => page('categories'));
$('refresh-todos').onclick = act(loadTodos);

$('refresh').onclick = act(refreshDashboard);
$('retry-failed').onclick = act(handleRetryFailed);
$('models-retry-failed').onclick = act(handleRetryFailed);

$('home-today-summary').onclick = act(async () => {
  const target = $('brief-today-result');
  target.replaceChildren(node('p', '正在生成今日摘要…', 'muted'));
  try {
    const res = await api('/summaries', 'POST', { mode: 'today', timezone: userTimezone, folder_id: 'all' });
    showAnswer('brief-today-result', res, true);
  } catch (e) {
    clear('brief-today-result');
    throw e;
  }
});

$('folders').onchange = act(async () => {
  offset = 0;
  await loadMessages();
});
$('inbox-cat-filter').onchange = act(async () => {
  inboxCategoryFilter = $('inbox-cat-filter').value;
  await loadMessages();
});
$('previous').onclick = act(async () => {
  offset = Math.max(0, offset - 20);
  await loadMessages();
});
$('next').onclick = act(async () => {
  offset += 20;
  await loadMessages();
});

$('assistant-form').onsubmit = act(async () => {
  $('answer').textContent = '正在分析处理…';
  try {
    showAnswer(
      'answer',
      await api('/assistant', 'POST', {
        question: $('question').value,
        timezone: userTimezone,
        folder_id: $('assistant-folder').value || 'all',
      }),
      false
    );
  } catch (e) {
    clear('answer');
    throw e;
  }
});
$('today-summary').onclick = act(async () => {
  $('answer').textContent = '正在生成今日摘要…';
  try {
    showAnswer(
      'answer',
      await api('/summaries', 'POST', {
        mode: 'today',
        timezone: userTimezone,
        folder_id: $('assistant-folder').value || 'all',
      }),
      true
    );
  } catch (e) {
    clear('answer');
    throw e;
  }
});

$('rule-form').onsubmit = act(async () => {
  await api(editing ? '/rules/' + encodeURIComponent(editing) : '/rules', editing ? 'PUT' : 'POST', ruleBody());
  resetRule();
  await loadRules();
  $('notice').textContent = '规则已保存；已完成的分类不会自动重算。';
});
$('reset-rule').onclick = resetRule;
$('dry-all').onclick = act(async () => showData('rule-result', await api('/rules/dry-run', 'POST', { limit: 100 })));
$('retention-form').onsubmit = act(async () => {
  if (!confirm('保存后立即清理到期的本地正文；已清理内容不能由此设置恢复。继续？')) return;
  const result = await api('/settings/retention', 'PUT', { months: Number($('months').value) });
  await settings();
  $('notice').textContent = '保留期限已保存，本次清理 ' + result.cleared + ' 封本地正文。';
});

$('modal-close').onclick = closeModal;
$('mail-modal').onclick = (e) => {
  if (e.target === $('mail-modal')) closeModal();
};

document.addEventListener('keydown', (e) => {
  if (!token) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    if (currentPage !== 'overview') {
      page('overview').then(() => setSearchOpen(true, true)).catch(fail);
    } else {
      setSearchOpen(true, true);
    }
    return;
  }
  if (e.key === 'Escape') {
    if (!$('mail-modal').hidden) {
      closeModal();
      return;
    }
    if (searchState.advancedOpen) {
      searchState.advancedOpen = false;
      syncSearchDOM();
      return;
    }
    if (searchState.open) {
      setSearchOpen(false, false);
    }
  }
});

window.addEventListener('pagehide', clearSessionUI);

const syncLabels = {idle:'空闲', running:'同步中', stopping:'正在安全停止', cancelled:'已停止', completed:'已完成', failed:'失败', interrupted:'上次同步被中断'};
async function refreshSync() {
  const data = await api('/sync/status');
  const busy = ['running','stopping'].includes(data.state);
  const seconds = data.elapsed_seconds || 0;
  $('sync-info').textContent = [syncLabels[data.state], data.id && (data.source === 'scheduled' ? '定时邮件同步' : '手动邮件同步'),
    data.id && ('已处理 ' + data.processed + ' 条邮件变更 · ' + data.pages + ' 页'),
    data.id && ('用时 ' + Math.floor(seconds / 60) + ' 分 ' + seconds % 60 + ' 秒'), '并发保护已启用'].filter(Boolean).join(' ｜ ');
  $('sync-start').disabled = busy;
  $('sync-cancel').disabled = data.state !== 'running';
}
for (const action of ['start','cancel']) {
  $('sync-' + action).onclick = act(async () => {
    $('sync-' + action).disabled = true;
    try { await api('/sync/' + action, 'POST'); } finally { await refreshSync(); }
  });
}
setInterval(() => {
  if (token && currentPage === 'overview' && !document.hidden) refreshSync().catch(fail);
}, 4000);


async function refreshMailConnection() {
  const status = await api('/auth/mail/status');
  $('mail-connection-status').textContent = ({connected:'已连接，可查看当前同步状态',pending:'等待微软授权',failed:'授权未完成，请重试',disconnected:'尚未连接'})[status.state] || '尚未连接';
  $('mail-connect').hidden = status.state === 'connected';
  return status;
}
$('mail-connect').onclick = act(async () => {
  const result = await api('/auth/mail/connect', 'POST', {});
  clear('mail-connect-info');
  if (result.verification_uri && result.user_code) {
    const link = node('a', '打开 Microsoft 授权页面');
    const uri = new URL(result.verification_uri);
    if (uri.protocol !== 'https:' || !['microsoft.com','www.microsoft.com','login.microsoftonline.com'].includes(uri.hostname)) throw Error('微软授权地址无法确认');
    link.href = uri.href; link.target = '_blank'; link.rel = 'noopener noreferrer';
    $('mail-connect-info').append(link, node('p', '输入代码：' + result.user_code));
  }
  const generation = epoch;
  while (token && generation === epoch) {
    const state = await refreshMailConnection();
    if (state.state !== 'pending') {
      clear('mail-connect-info');
      if (state.state === 'connected') { await settings(); await loadFolders(); }
      break;
    }
    await new Promise(resolve => setTimeout(resolve, 3000));
  }
});
