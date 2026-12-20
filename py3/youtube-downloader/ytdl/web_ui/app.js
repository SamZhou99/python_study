/* YouTube 下载器 · 本地 Web GUI 前端逻辑（无框架、无构建依赖） */

'use strict';

const STORAGE_KEY = 'ytdl-gui-settings-v1';
const JSON_HEADERS = { 'Content-Type': 'application/json' };

const $ = (sel, root = document) => root.querySelector(sel);
const val = (sel) => ($(sel) ? $(sel).value.trim() : '');

const state = { mode: 'video' };

// 需要持久化到 localStorage 的表单控件 id
const PERSIST_IDS = [
  'quality', 'container', 'audio-format', 'audio-quality', 'sub-langs',
  'opt-subs', 'opt-auto-subs', 'opt-embed-subs', 'opt-embed-thumbnail', 'opt-embed-metadata',
  'proxy', 'cookies-browser', 'cookies-file', 'output-dir', 'rate-limit', 'fragments',
  'filename-template', 'playlist-items', 'opt-playlist', 'opt-archive', 'opt-force',
];

// 任务卡片 DOM 缓存：id -> element
const taskEls = new Map();

const ICONS = {
  queued: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>',
  running: '<div class="spinner"></div>',
  done: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>',
  error: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><line x1="12" y1="7.5" x2="12" y2="12.5"/><circle cx="12" cy="16.2" r=".9" fill="currentColor" stroke="none"/></svg>',
  canceled: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><line x1="6" y1="6" x2="18" y2="18"/><line x1="18" y1="6" x2="6" y2="18"/></svg>',
};

// ------------------------------------------------------------------ //
// 通用工具
// ------------------------------------------------------------------ //
async function api(path, options = {}) {
  let res;
  try {
    res = await fetch(path, options);
  } catch (err) {
    throw new Error('无法连接到本地服务，请确认终端里的 gui.py 仍在运行');
  }
  let data = null;
  try {
    data = await res.json();
  } catch (err) { /* 非 JSON 响应 */ }
  if (!res.ok) {
    let msg = data && (data.detail || data.error || data.message);
    if (Array.isArray(msg)) msg = msg.map((m) => m.msg || JSON.stringify(m)).join('；');
    throw new Error(msg || `请求失败（HTTP ${res.status}）`);
  }
  return data;
}

function toast(msg, type = '', ms = 3400) {
  const wrap = $('#toast-wrap');
  const el = document.createElement('div');
  el.className = 'toast' + (type ? ' ' + type : '');
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transform = 'translateY(6px)';
    setTimeout(() => el.remove(), 260);
  }, ms);
}

function fmtBytes(n) {
  if (n == null || Number.isNaN(Number(n))) return '-';
  n = Number(n);
  if (n < 1024) return `${Math.round(n)} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let v = n;
  let i = -1;
  do { v /= 1024; i += 1; } while (v >= 1024 && i < units.length - 1);
  return `${v.toFixed(v >= 100 ? 0 : v >= 10 ? 1 : 2)} ${units[i]}`;
}

function fmtClock(sec) {
  sec = Math.max(0, Math.round(Number(sec) || 0));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const pad = (x) => String(x).padStart(2, '0');
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

function fmtViews(n) {
  if (typeof n !== 'number') return '';
  if (n >= 1e8) return `${(n / 1e8).toFixed(1)} 亿次观看`;
  if (n >= 1e4) return `${(n / 1e4).toFixed(1)} 万次观看`;
  return `${n} 次观看`;
}

function fmtDate(d) {
  const s = String(d || '');
  return s.length === 8 && /^\d+$/.test(s) ? `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6)}` : s;
}

function shortenUrl(url) {
  return String(url || '').replace(/^https?:\/\/(www\.)?/i, '');
}

function normalizeUrl(raw) {
  const u = (raw || '').trim();
  if (!u) return '';
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(u)) return u;
  if (/^(www\.)?(m\.|music\.)?(youtube\.com|youtu\.be)\//i.test(u)) return 'https://' + u;
  return u;
}

function parseUrls(text) {
  return String(text || '').split(/\s+/).map(normalizeUrl).filter(Boolean);
}

// ------------------------------------------------------------------ //
// 设置：模式切换、表单收集、本地持久化
// ------------------------------------------------------------------ //
function setMode(mode, persist = true) {
  state.mode = mode === 'audio' ? 'audio' : 'video';
  document.querySelectorAll('.seg-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.mode === state.mode);
  });
  document.querySelectorAll('.mode-video').forEach((el) => { el.hidden = state.mode !== 'video'; });
  document.querySelectorAll('.mode-audio').forEach((el) => { el.hidden = state.mode !== 'audio'; });
  if (persist) saveSettings();
}

function collectOptions() {
  return {
    audio_only: state.mode === 'audio',
    quality: val('#quality'),
    container: val('#container'),
    audio_format: val('#audio-format'),
    audio_quality: val('#audio-quality'),
    write_subs: $('#opt-subs').checked,
    auto_subs: $('#opt-auto-subs').checked,
    embed_subs: $('#opt-embed-subs').checked,
    sub_langs: val('#sub-langs'),
    embed_thumbnail: $('#opt-embed-thumbnail').checked,
    embed_metadata: $('#opt-embed-metadata').checked,
    playlist: $('#opt-playlist').checked,
    playlist_items: val('#playlist-items'),
    proxy: val('#proxy'),
    cookies_from_browser: val('#cookies-browser'),
    cookies_file: val('#cookies-file'),
    rate_limit: val('#rate-limit'),
    concurrent_fragments: parseInt(val('#fragments'), 10) || 4,
    output_dir: val('#output-dir'),
    filename_template: val('#filename-template'),
    archive: $('#opt-archive').checked,
    force: $('#opt-force').checked,
  };
}

function saveSettings() {
  const data = { mode: state.mode };
  for (const id of PERSIST_IDS) {
    const el = document.getElementById(id);
    if (!el) continue;
    data[id] = el.type === 'checkbox' ? el.checked : el.value;
  }
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(data)); } catch (err) { /* 忽略 */ }
}

function loadSettings() {
  let data = null;
  try { data = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null'); } catch (err) { data = null; }
  if (!data) return;
  if (data.mode === 'audio' || data.mode === 'video') setMode(data.mode, false);
  for (const id of PERSIST_IDS) {
    if (!(id in data)) continue;
    const el = document.getElementById(id);
    if (!el) continue;
    if (el.type === 'checkbox') el.checked = !!data[id];
    else el.value = data[id];
  }
}

// ------------------------------------------------------------------ //
// 环境状态与连通性检测
// ------------------------------------------------------------------ //
async function loadStatus() {
  try {
    const s = await api('/api/status');
    const ytdlp = $('#badge-ytdlp');
    ytdlp.textContent = `yt-dlp ${s.yt_dlp_version}`;
    ytdlp.title = `Python ${s.python_version} · 应用 v${s.app_version}`;

    const ff = $('#badge-ffmpeg');
    const ffDot = ff.querySelector('.dot');
    const ffText = ff.querySelector('span:last-child');
    if (s.ffmpeg_path) {
      ffDot.className = 'dot ok';
      ffText.textContent = 'ffmpeg 就绪';
      ff.title = `${s.ffmpeg_path}\n${s.ffmpeg_version || ''}`;
    } else {
      ffDot.className = 'dot warn';
      ffText.textContent = '未找到 ffmpeg';
      ff.title = '合成高清视频、提取音频需要 ffmpeg：brew install ffmpeg，或设置 FFMPEG_PATH';
    }

    $('#output-dir').placeholder = `留空使用默认：${s.default_output_dir}`;
    const envProxies = s.env_proxy ? Object.values(s.env_proxy) : [];
    if (envProxies.length) {
      $('#proxy').placeholder = `留空使用环境变量 ${envProxies[0]}（也可填 http://127.0.0.1:7890）`;
    }
    $('#footer-version').textContent = `v${s.app_version} · yt-dlp ${s.yt_dlp_version} · Python ${s.python_version}`;
  } catch (err) { /* 服务暂不可用，稍后轮询会重试 */ }
}

async function checkNetwork() {
  const btn = $('#btn-check-net');
  const dot = btn.querySelector('.dot');
  const txt = $('#net-text');
  dot.className = 'dot loading';
  txt.textContent = '检测网络中…';
  btn.disabled = true;
  try {
    const res = await api('/api/check', {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ proxy: val('#proxy') || null }),
    });
    if (res.ok) {
      dot.className = 'dot ok';
      txt.textContent = '网络正常';
      btn.title = res.message || '可以访问 YouTube';
    } else {
      dot.className = 'dot bad';
      txt.textContent = '无法访问 YouTube';
      btn.title = [res.message, res.detail].filter(Boolean).join('\n');
      toast('无法访问 YouTube：' + (res.message || '请检查网络或代理设置'), 'error', 5200);
    }
  } catch (err) {
    dot.className = 'dot bad';
    txt.textContent = '检测失败';
    btn.title = String(err.message || err);
  } finally {
    btn.disabled = false;
  }
}

// ------------------------------------------------------------------ //
// 查询视频信息
// ------------------------------------------------------------------ //
async function queryInfo() {
  const urls = parseUrls($('#urls').value);
  if (!urls.length) {
    toast('请先粘贴要查询的链接', 'error');
    $('#urls').focus();
    return;
  }
  const panel = $('#info-panel');
  panel.hidden = false;
  panel.className = 'info-panel';
  panel.innerHTML = '<div class="info-loading"><div class="spinner"></div>正在获取视频信息…</div>';
  const btn = $('#btn-info');
  btn.disabled = true;
  try {
    const res = await api('/api/info', {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({
        url: urls[0],
        proxy: val('#proxy') || null,
        cookies_from_browser: val('#cookies-browser') || null,
        cookies_file: val('#cookies-file') || null,
      }),
    });
    renderInfo(res);
  } catch (err) {
    panel.className = 'info-panel error';
    panel.textContent = err.message || String(err);
  } finally {
    btn.disabled = false;
  }
}

function renderInfo(data) {
  const panel = $('#info-panel');
  panel.hidden = false;
  panel.className = 'info-panel';
  panel.innerHTML = '';

  const head = document.createElement('div');
  head.className = 'info-head';
  const titleEl = document.createElement('div');
  titleEl.className = 'info-title';
  titleEl.textContent = data.title || '-';
  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'info-close';
  closeBtn.dataset.action = 'close-info';
  closeBtn.title = '关闭';
  closeBtn.textContent = '×';
  head.append(titleEl, closeBtn);
  panel.appendChild(head);

  const meta = document.createElement('div');
  meta.className = 'info-meta';
  const addMeta = (text) => {
    if (!text) return;
    const span = document.createElement('span');
    span.textContent = text;
    meta.appendChild(span);
  };
  if (data.kind === 'playlist') {
    addMeta('播放列表');
    addMeta(data.uploader ? `频道：${data.uploader}` : '');
    addMeta(`共 ${data.count} 个视频`);
  } else {
    if (data.uploader) addMeta(`频道：${data.uploader}`);
    if (data.duration) addMeta(`时长：${fmtClock(data.duration)}`);
    if (data.view_count != null) addMeta(fmtViews(data.view_count));
    if (data.upload_date) addMeta(`发布于 ${fmtDate(data.upload_date)}`);
  }
  if (meta.childNodes.length) panel.appendChild(meta);

  const chips = document.createElement('div');
  chips.className = 'info-chips';
  const addChip = (text, accent = false) => {
    const chip = document.createElement('span');
    chip.className = 'chip' + (accent ? ' accent' : '');
    chip.textContent = text;
    chips.appendChild(chip);
  };
  if (data.kind === 'playlist') {
    addChip('点击「开始下载」按当前设置下载列表中的视频');
    if (data.entries && data.entries.length) addChip(`已列出前 ${data.entries.length} 个`);
  } else {
    if (data.heights && data.heights.length) {
      addChip(`可用画质：${data.heights.map((h) => `${h}p`).join(' / ')}`, true);
    } else {
      addChip('未解析到可用画质');
    }
    addChip(data.subtitles && data.subtitles.length ? `人工字幕：${data.subtitles.slice(0, 6).join('、')}` : '无人工字幕');
    if (data.auto_sub_count) addChip(`自动字幕 ${data.auto_sub_count} 种语言`);
  }
  panel.appendChild(chips);

  if (data.kind === 'playlist' && data.entries && data.entries.length) {
    const ul = document.createElement('ul');
    ul.className = 'info-entries';
    for (const entry of data.entries) {
      const li = document.createElement('li');
      const idx = document.createElement('span');
      idx.className = 'idx';
      idx.textContent = entry.index;
      const t = document.createElement('span');
      t.className = 't';
      t.textContent = entry.title;
      t.title = entry.title;
      const dur = document.createElement('span');
      dur.className = 'dur';
      dur.textContent = entry.duration ? fmtClock(entry.duration) : '';
      li.append(idx, t, dur);
      ul.appendChild(li);
    }
    if (data.count > data.entries.length) {
      const li = document.createElement('li');
      const t = document.createElement('span');
      t.className = 't';
      t.textContent = `… 其余 ${data.count - data.entries.length} 个已省略`;
      li.appendChild(t);
      ul.appendChild(li);
    }
    panel.appendChild(ul);
  }
}

// ------------------------------------------------------------------ //
// 提交下载
// ------------------------------------------------------------------ //
async function startDownload() {
  const urls = parseUrls($('#urls').value);
  if (!urls.length) {
    toast('请先粘贴 YouTube 链接', 'error');
    $('#urls').focus();
    return;
  }
  const btn = $('#btn-start');
  const original = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = '提交中…';
  saveSettings();
  try {
    const res = await api('/api/tasks', {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ urls, options: collectOptions() }),
    });
    toast(`已加入下载队列：${res.tasks.length} 个任务`, 'success');
    $('#urls').value = '';
    $('#info-panel').hidden = true;
    await pollTasks();
  } catch (err) {
    toast('提交失败：' + err.message, 'error', 6200);
  } finally {
    btn.disabled = false;
    btn.innerHTML = original;
  }
}

// ------------------------------------------------------------------ //
// 任务队列渲染
// ------------------------------------------------------------------ //
function createTaskCard() {
  const el = document.createElement('article');
  el.className = 'task';
  el.innerHTML = `
    <div class="task-head">
      <div class="task-icon"></div>
      <div class="task-main">
        <div class="task-title"></div>
        <div class="task-sub"><span class="mini-tag"></span><span class="stage-text"></span></div>
      </div>
      <div class="task-actions"></div>
    </div>
    <div class="task-progress"><div class="task-bar"></div></div>
    <div class="task-meta"></div>
    <div class="task-error" hidden></div>
    <div class="task-files" hidden></div>
    <details class="task-logs" hidden><summary>查看日志</summary><pre></pre></details>
  `;
  el._iconStatus = null;
  el._actionsSig = null;
  el._filesSig = null;
  return el;
}

function renderActions(el, task) {
  if (el._actionsSig === task.status) return;
  el._actionsSig = task.status;
  const wrap = el.querySelector('.task-actions');
  wrap.innerHTML = '';
  let defs;
  if (task.status === 'queued' || task.status === 'running') {
    defs = [['cancel', '取消'], ['remove', '移除']];
  } else if (task.status === 'error' || task.status === 'canceled') {
    defs = [['retry', '重试'], ['remove', '移除']];
  } else {
    defs = [['remove', '移除']];
  }
  for (const [action, label] of defs) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn btn-ghost btn-sm' + (action === 'cancel' ? ' btn-danger-ghost' : '');
    b.dataset.action = action;
    b.textContent = label;
    wrap.appendChild(b);
  }
}

function updateTaskCard(el, task) {
  el.dataset.status = task.status;

  if (el._iconStatus !== task.status) {
    el._iconStatus = task.status;
    el.querySelector('.task-icon').innerHTML = ICONS[task.status] || ICONS.queued;
  }

  const titleEl = el.querySelector('.task-title');
  const title = task.title || shortenUrl(task.url);
  if (titleEl.textContent !== title) titleEl.textContent = title;
  titleEl.title = task.title || task.url;

  el.querySelector('.mini-tag').textContent = task.summary || '';
  el.querySelector('.stage-text').textContent = task.stage + (task.detail ? ` · ${task.detail}` : '');

  renderActions(el, task);

  const pct = Math.max(0, Math.min(100, Number(task.progress) || 0));
  const indeterminate = task.status === 'running' && pct <= 0;
  el.querySelector('.task-progress').classList.toggle('indeterminate', indeterminate);
  el.querySelector('.task-bar').style.width = `${indeterminate ? 38 : pct}%`;

  const metaEl = el.querySelector('.task-meta');
  let meta = '';
  if (task.status === 'running') {
    const parts = [];
    if (pct > 0) parts.push(`${pct.toFixed(1)}%`);
    if (task.total_bytes && task.downloaded_bytes != null) {
      parts.push(`${fmtBytes(task.downloaded_bytes)} / ${fmtBytes(task.total_bytes)}`);
    }
    if (task.speed) parts.push(`${fmtBytes(task.speed)}/s`);
    if (task.eta != null && task.eta >= 0) parts.push(`剩余 ${fmtClock(task.eta)}`);
    meta = parts.join('  ·  ');
  } else if (task.status === 'queued') {
    meta = '等待前面的任务完成…';
  } else if (task.status === 'done' && task.started_at && task.finished_at) {
    meta = `用时 ${fmtClock(Math.max(1, Math.round(task.finished_at - task.started_at)))}`;
  }
  if (metaEl.textContent !== meta) metaEl.textContent = meta;

  const errEl = el.querySelector('.task-error');
  if (task.error) {
    errEl.hidden = false;
    if (errEl.textContent !== task.error) errEl.textContent = task.error;
  } else {
    errEl.hidden = true;
    errEl.textContent = '';
  }

  const filesEl = el.querySelector('.task-files');
  const filesSig = JSON.stringify(task.files || []);
  if (el._filesSig !== filesSig) {
    el._filesSig = filesSig;
    filesEl.innerHTML = '';
    const files = task.files || [];
    filesEl.hidden = files.length === 0;
    for (const fp of files) {
      const row = document.createElement('div');
      row.className = 'task-file';
      const pathEl = document.createElement('span');
      pathEl.className = 'file-path';
      pathEl.textContent = fp;
      pathEl.title = fp;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-ghost btn-sm';
      btn.dataset.action = 'reveal';
      btn.dataset.path = fp;
      btn.textContent = '在访达中显示';
      row.append(pathEl, btn);
      filesEl.appendChild(row);
    }
  }

  const logsEl = el.querySelector('.task-logs');
  const preEl = logsEl.querySelector('pre');
  const logs = task.logs || [];
  logsEl.hidden = logs.length === 0;
  const logText = logs.join('\n');
  if (preEl.textContent !== logText) {
    preEl.textContent = logText;
    if (logsEl.open) preEl.scrollTop = preEl.scrollHeight;
  }
}

function renderCounts(counts) {
  const parts = [];
  if (counts.running) parts.push(`下载中 ${counts.running}`);
  if (counts.queued) parts.push(`排队 ${counts.queued}`);
  if (counts.done) parts.push(`已完成 ${counts.done}`);
  if (counts.error) parts.push(`失败 ${counts.error}`);
  if (counts.canceled) parts.push(`已取消 ${counts.canceled}`);
  $('#queue-counts').textContent = parts.join(' · ');
}

function renderTasks(tasks, counts) {
  const list = $('#task-list');
  const seen = new Set();
  let index = 0;
  for (const task of tasks) {
    seen.add(task.id);
    let el = taskEls.get(task.id);
    if (!el) {
      el = createTaskCard();
      el.dataset.id = task.id;
      taskEls.set(task.id, el);
    }
    updateTaskCard(el, task);
    const ref = list.children[index] || null;
    if (ref !== el) list.insertBefore(el, ref);
    index += 1;
  }
  for (const [id, el] of Array.from(taskEls.entries())) {
    if (!seen.has(id)) {
      el.remove();
      taskEls.delete(id);
    }
  }
  $('#queue-empty').hidden = tasks.length > 0;
  renderCounts(counts || {});
}

// ------------------------------------------------------------------ //
// 轮询任务状态
// ------------------------------------------------------------------ //
let pollBusy = false;
async function pollTasks() {
  if (pollBusy) return;
  pollBusy = true;
  try {
    const data = await api('/api/tasks');
    renderTasks(data.tasks || [], data.counts || {});
  } catch (err) {
    /* 服务暂时不可达时保持现有界面 */
  } finally {
    pollBusy = false;
  }
}

// ------------------------------------------------------------------ //
// 任务操作（事件委托）
// ------------------------------------------------------------------ //
async function onTaskListClick(event) {
  const btn = event.target.closest('button[data-action]');
  if (!btn) return;
  const action = btn.dataset.action;

  if (action === 'reveal') {
    btn.disabled = true;
    try {
      await api('/api/reveal', {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ path: btn.dataset.path }),
      });
    } catch (err) {
      toast('无法在访达中显示：' + err.message, 'error');
    } finally {
      btn.disabled = false;
    }
    return;
  }

  const card = btn.closest('.task');
  const id = card && card.dataset.id;
  if (!id) return;

  if (action === 'cancel') {
    btn.disabled = true;
    try {
      await api(`/api/tasks/${id}/cancel`, { method: 'POST' });
      toast('已请求取消下载');
    } catch (err) {
      toast('取消失败：' + err.message, 'error');
      btn.disabled = false;
    }
    pollTasks();
  } else if (action === 'retry') {
    btn.disabled = true;
    try {
      await api(`/api/tasks/${id}/retry`, { method: 'POST' });
      toast('已重新加入队列', 'success');
    } catch (err) {
      toast('重试失败：' + err.message, 'error');
      btn.disabled = false;
    }
    pollTasks();
  } else if (action === 'remove') {
    btn.disabled = true;
    try {
      await api(`/api/tasks/${id}`, { method: 'DELETE' });
      const el = taskEls.get(id);
      if (el) {
        el.remove();
        taskEls.delete(id);
      }
      pollTasks();
    } catch (err) {
      toast('移除失败：' + err.message, 'error');
      btn.disabled = false;
    }
  }
}

// ------------------------------------------------------------------ //
// 事件绑定与初始化
// ------------------------------------------------------------------ //
function bindEvents() {
  $('#btn-start').addEventListener('click', startDownload);
  $('#btn-info').addEventListener('click', queryInfo);
  $('#btn-clear-urls').addEventListener('click', () => {
    $('#urls').value = '';
    $('#info-panel').hidden = true;
    $('#urls').focus();
  });
  $('#urls').addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
      event.preventDefault();
      startDownload();
    }
  });
  $('#info-panel').addEventListener('click', (event) => {
    if (event.target.closest('[data-action="close-info"]')) {
      $('#info-panel').hidden = true;
      $('#info-panel').innerHTML = '';
    }
  });

  document.querySelectorAll('.seg-btn').forEach((btn) => {
    btn.addEventListener('click', () => setMode(btn.dataset.mode));
  });

  $('.settings-card').addEventListener('change', (event) => {
    saveSettings();
    if (event.target && event.target.id === 'proxy') checkNetwork();
  });
  $('.settings-card').addEventListener('input', () => saveSettings());

  $('#btn-check-net').addEventListener('click', checkNetwork);

  $('#btn-clear-finished').addEventListener('click', async () => {
    try {
      const res = await api('/api/tasks/clear-finished', { method: 'POST' });
      if (res.removed > 0) toast(`已清除 ${res.removed} 个已结束的任务`);
      else toast('没有可清除的已结束任务');
      pollTasks();
    } catch (err) {
      toast('清除失败：' + err.message, 'error');
    }
  });

  $('#btn-open-folder').addEventListener('click', async () => {
    try {
      const res = await api('/api/open-folder', {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ path: val('#output-dir') || null }),
      });
      toast('已在访达中打开：' + res.path, '', 2600);
    } catch (err) {
      toast('无法打开文件夹：' + err.message, 'error');
    }
  });

  $('#task-list').addEventListener('click', onTaskListClick);
}

function init() {
  loadSettings();
  bindEvents();
  loadStatus();
  checkNetwork();
  pollTasks();
  setInterval(pollTasks, 550);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) pollTasks();
  });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}