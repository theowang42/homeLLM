/* homeLLM 网页前端。没有框架、没有构建步骤：改了刷新就生效。
 *
 * 页面分三栏：左边对话列表 | 中间聊天 | 右边侧栏（状态面板 / 模型管理 / 内置浏览器 三选一）。
 * 本文件从上到下：
 *   1. 小工具         取元素、请求后端、转义、格式化
 *   2. Markdown       把模型回复渲染成 HTML（先整体转义，再加标签，所以模型输出不能注入脚本）
 *   3. 布局           左右栏收放、右侧切换
 *   4. 状态面板       内存、模型、服务、上下文、最近调用；每 5 秒刷新
 *   5. 模型选择器     输入框下方选模型的那个下拉
 *   6. 模型管理       已安装列表、搜索、下载
 *   7. 内置浏览器     经 /api/view 代理打开网页
 *   8. 右键菜单       对话和模型的 ··· 菜单
 *   9. 对话列表       左栏：打开、置顶、重命名、归档、删除
 *  10. 消息           渲染一条消息、复制 / 编辑 / 重新生成、看大图
 *  11. 附件           选文件、粘贴、拖进来，先上传再随消息发送
 *  12. 发送和接收     发消息、读流式回复、停止
 *  13. 启动
 */

/* ========== 1. 小工具 ========== */
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const B = document.body.classList; // 页面状态都记在 body 的 class 上，CSS 据此切换布局

// 请求后端。没登录（401）就跳去登录页
async function api(url, options) {
  const r = await fetch(url, options);
  if (r.status === 401) {
    location.href = '/login';
    throw new Error('需要登录');
  }
  return r;
}
const post = (url, body, method = 'POST', signal) =>
  api(url, { method, signal, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
const json = async url => (await api(url)).json();
// 后端出错时的说明文字（FastAPI 放在 detail 里）
async function why(r) {
  const t = await r.text();
  try {
    return JSON.parse(t).detail || t;
  } catch (_) {
    return t.slice(0, 160);
  }
}

// 往 HTML 里放任何外来文字（模型输出、文件名、标题…）前都要先过这个
const esc = s =>
  String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const fileUrl = a => '/api/files/' + encodeURIComponent(a.file);

const gb = n => (n ? (n / 1073741824).toFixed(1) + ' GB' : '0'); // 1024 进制，和活动监视器、oMLX 一致
function kf(n) {
  // 1234 → 1.2k，56789 → 57k，1234567 → 1.2M
  if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
  if (n >= 1e4) return Math.round(n / 1e3) + 'k';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return String(n);
}
function ago(sec) {
  // 运行了多久
  sec = Math.max(0, sec | 0);
  if (sec < 60) return sec + ' 秒';
  if (sec < 3600) return ((sec / 60) | 0) + ' 分钟';
  if (sec < 86400) return ((sec / 3600) | 0) + ' 小时';
  return ((sec / 86400) | 0) + ' 天';
}
const secs = n => (n < 90 ? Math.max(1, Math.round(n)) + ' 秒' : Math.round(n / 60) + ' 分钟'); // 还要多久
const hm = isoTime => isoTime.slice(11, 16);
const mobile = () => matchMedia('(max-width:900px)').matches;

// 记在浏览器里的偏好（栏的开合、开关状态）
const keep = {
  get(k, fallback) {
    try {
      return JSON.parse(localStorage.getItem('homellm.' + k)) ?? fallback;
    } catch (_) {
      return fallback;
    }
  },
  set(k, v) {
    try {
      localStorage.setItem('homellm.' + k, JSON.stringify(v));
    } catch (_) {}
  }
};

const icon = d => `<svg class="icon" viewBox="0 0 24 24">${d}</svg>`;
const I = {
  send: icon('<path d="M12 19V5M5 12l7-7 7 7"/>'),
  stop: icon('<rect x="6" y="6" width="12" height="12" rx="2"/>'),
  step: icon('<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>'),
  cube: icon('<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zM4 7.5l8 4.5 8-4.5M12 12v9"/>'),
  copy: icon('<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a1 1 0 0 1 1-1h10"/>'),
  redo: icon('<path d="M20 11a8 8 0 1 0 2 5.3M20 4v7h-7"/>'),
  edit: icon('<path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>')
};

let toastTimer;
function toast(msg) {
  $('.toast')?.remove();
  document.body.insertAdjacentHTML('beforeend', `<div class="toast">${esc(msg)}</div>`);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('.toast')?.remove(), 4500);
}

// 回车触发 fn（Shift+回车换行）。中文输入法选字的那下回车不算：
// WebKit 在选字回车之前就触发 compositionend，isComposing 已经是 false，所以自己记时间
let composedAt = 0;
document.addEventListener('compositionend', () => (composedAt = Date.now()));
function onEnter(selector, fn) {
  $(selector).addEventListener('keydown', e => {
    const composing = e.isComposing || e.keyCode === 229 || Date.now() - composedAt < 120;
    if (e.key !== 'Enter' || e.shiftKey || composing) return;
    e.preventDefault();
    if (!e.repeat) fn();
  });
}

// 全局状态
let cur = null; // 打开着的对话 id；null 是首页
let models = []; // oMLX 报告的所有模型（/api/status 每 5 秒更新）
let model = ''; // 输入框下方选中的模型
let busy = false; // 正在生成回复
let convs = []; // 左栏的对话列表
let showArchived = false;
let editFrom = null; // 正在编辑的那条消息的 id
let pending = []; // 输入框里还没发出去的附件
let aborter = null; // 用来掐断正在进行的流式请求

/* ========== 2. Markdown ==========
 * 只支持模型常用的几样：段落、### 标题、列表、``` 代码块、`行内代码`、**粗体**、链接。
 * 安全的关键：每段文字都先 esc() 再加标签，模型输出里的 < > 永远只是字。 */
function md(src) {
  const LIST_ITEM = /^\s*([-*•]|\d+[.、)])\s+/;
  return src
    .split(/```/)
    .map((part, i) => {
      if (i % 2) {
        // 奇数段在 ``` 里面：第一行是语言名
        const nl = part.indexOf('\n');
        const lang = esc(part.slice(0, Math.max(nl, 0)).trim() || '代码');
        const code = esc(part.slice(nl + 1).replace(/\n$/, ''));
        return `<pre><div class="ph"><span>${lang}</span><button data-act="code">复制</button></div><code>${code}</code></pre>`;
      }
      return part
        .split(/\n{2,}/)
        .map(block)
        .join('');
    })
    .join('');

  function block(b) {
    b = b.trim();
    if (!b) return '';
    const lines = b.split('\n');
    if (lines.every(l => LIST_ITEM.test(l))) {
      const tag = /^\s*\d/.test(b) ? 'ol' : 'ul';
      return `<${tag}>${lines.map(l => `<li>${inline(l.replace(LIST_ITEM, ''))}</li>`).join('')}</${tag}>`;
    }
    const heading = lines.length === 1 && b.match(/^#{1,3}\s+(.*)$/);
    return heading ? `<h3>${inline(heading[1])}</h3>` : `<p>${lines.map(inline).join('<br>')}</p>`;
  }
}

function inline(s) {
  // 先把 [文字](网址) 和裸网址换成占位符，最后放回去，免得网址里的 * ` 被当成粗体、代码
  const links = [];
  const hold = (url, text) =>
    '\u0000' + (links.push(`<a href="${url}" target="_blank" rel="noopener">${text}</a>`) - 1) + '\u0000';
  return esc(s)
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (m, text, url) => hold(url, text))
    .replace(
      /(^|[^"'>\w])(https?:\/\/[^\s<)\]）】，。、；：]+)/g,
      (m, before, url) => before + hold(url, url)
    )
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\u0000(\d+)\u0000/g, (m, i) => links[i]);
}

/* ========== 3. 布局 ==========
 * body 上的 class：no-side / no-panel 收起左 / 右栏；mm、web 让右栏显示模型管理、浏览器；
 * 手机上两栏变抽屉，side-open / panel-open 表示抽屉拉开。 */
function layout(toggle) {
  if (toggle) {
    B.toggle(toggle);
    keep.set('layout', { side: B.contains('no-side'), panel: B.contains('no-panel') });
  }
  $('#openSide').classList.toggle('on', !B.contains('no-side'));
  $('#openPanel').classList.toggle('on', !B.contains('no-panel'));
}

function pane(name) {
  // 右栏显示什么：'web' 浏览器 | 'mm' 模型管理 | null 状态面板
  B.toggle('web', name === 'web');
  B.toggle('mm', name === 'mm');
  B.remove('panel-open');
  $('#openWeb').classList.toggle('on', name === 'web');
  $('#openModels').classList.toggle('on', name === 'mm');
  if (name === 'mm') {
    renderModelList();
    loadRecommended();
  }
}

const savedLayout = keep.get('layout', {});
if (savedLayout.side) B.add('no-side');
if (savedLayout.panel) B.add('no-panel');
layout();
if (/homeLLM\//.test(navigator.userAgent)) B.add('inapp'); // Mac App 里打开：窗口标题已有名字，左上角不再重复

$('#openSide').onclick = () => (mobile() ? B.add('side-open') : layout('no-side'));
$('#openPanel').onclick = () => {
  const showingOther = B.contains('web') || B.contains('mm');
  pane(null);
  if (mobile()) B.add('panel-open');
  else if (showingOther) {
    // 右栏开着别的：切回状态面板，而不是收起
    B.remove('no-panel');
    layout();
  } else layout('no-panel');
};
$('#openModels').onclick = () => pane(B.contains('mm') ? null : 'mm');
$('#openWeb').onclick = () => pane(B.contains('web') ? null : 'web');
$('#mClose').onclick = $('#bClose').onclick = () => pane(null);
$('#toModels').onclick = e => {
  e.preventDefault();
  pane('mm');
};
$('#scrim').onclick = () => B.remove('side-open', 'panel-open');

// 状态面板里每张卡片的开合，记住
const savedCards = keep.get('cards', {});
for (const card of $$('.card')) {
  if (card.dataset.card in savedCards) card.classList.toggle('open', savedCards[card.dataset.card]);
  card.querySelector('.h').onclick = () => {
    card.classList.toggle('open');
    keep.set(
      'cards',
      Object.fromEntries($$('.card').map(c => [c.dataset.card, c.classList.contains('open')]))
    );
  };
}

/* ========== 4. 状态面板 ========== */
let clock = 0; // 服务器时间 − 本机时间（秒），算"已经加载了多久"用
let idleAfter = null; // oMLX 闲置多少秒自动卸载模型；null = 不卸
let omlxUp = true;

// 在内存的模型离自动卸载还剩几秒；不在内存或不会自动卸载时为 null
function secondsLeft(x) {
  if (!idleAfter || !x.loaded) return null;
  const idle = x.last_access ? Date.now() / 1000 + clock - x.last_access : 0;
  return Math.max(0, idleAfter - idle);
}
const dot = x => `<span class="dot ${x.loading ? 'busy' : x.loaded ? 'ok' : ''}"></span>`;
const where = x => dot(x) + (x.loading ? '加载中' : x.loaded ? '在内存' : '在硬盘');

// 模型卡片上的一行字：现在在哪、接下来会怎样
function stateLine(x) {
  if (x.loading) {
    const since = x.loading_since ? '，已经 ' + secs(Date.now() / 1000 + clock - x.loading_since) : '';
    return `${dot(x)}正在加载进内存${since}`;
  }
  if (!x.loaded) return `${dot(x)}在硬盘 · ${gb(x.size)} · 加载约 ${secs(x.load_seconds || 15)}`;
  const left = secondsLeft(x);
  const later = left === null ? '不会自动卸载' : left ? secs(left) + '后卸载' : '马上卸载';
  return `${dot(x)}<b>在内存</b> · ${gb(x.size)} · ${later}`;
}
// 在内存的模型下面一条慢慢变短的线：离自动卸载还剩多少
function leftBar(x) {
  const left = secondsLeft(x);
  return left === null
    ? ''
    : `<div class="bar left"><i style="width:${(left / idleAfter) * 100}%"></i></div>`;
}

// 一张"占用"卡片（内存、上下文）：大数字 + 分段条 + 每段一行。parts = [[名字, 颜色, 数值]…]，最后自动补一行剩余
function usage(id, total, parts, restName, fmt) {
  const used = parts.reduce((sum, p) => sum + p[2], 0);
  const share = v => (v / total) * 100;
  const pct = v => {
    if (v && share(v) < 0.05) return '<0.1%';
    return (v && share(v) < 1 ? share(v).toFixed(1) : Math.round(share(v))) + '%';
  };
  const bar = parts.map(
    p => `<i style="width:${Math.max(share(p[2]), p[2] ? 0.4 : 0)}%;background:${p[1]}"></i>`
  );
  const rows = [...parts, [restName, 'var(--fill2)', total - used]].map(
    p =>
      `<div class="row"><span><span class="sq" style="background:${p[1]}"></span>${p[0]}</span>` +
      `<span class="v">${fmt(p[2])}</span><span class="pct">${pct(p[2])}</span></div>`
  );
  $(id + 'Sum').textContent = fmt(used) + ' / ' + fmt(total);
  $(id + 'Body').innerHTML =
    `<div class="big"><b>已使用 ${pct(used)}</b><span>${fmt(used)} / ${fmt(total)}</span></div>` +
    `<div class="bar">${bar.join('')}</div>${rows.join('')}`;
}

function setModel(id) {
  model = id;
  renderPicker();
  scheduleContext();
}

async function refresh() {
  let s;
  try {
    s = await json('/api/status');
  } catch (e) {
    $('#svc').innerHTML = '<span class="tag bad">后端离线</span>';
    return;
  }
  const o = s.omlx;
  models = s.models;
  clock = s.now - Date.now() / 1000;
  idleAfter = s.idle_timeout;
  omlxUp = !!o;

  // 内存
  const inModels = o ? o.model_memory || 0 : 0;
  usage(
    '#mem',
    s.memory.total,
    [
      ['模型', 'var(--blue)', inModels],
      ['其他程序和系统', '#b4b4b4', Math.max(0, s.memory.used - inModels)]
    ],
    '可用',
    gb
  );

  // 服务
  $('#svc').innerHTML = o
    ? `<span class="tag ok">${o.active_requests ? '生成中' : '运行 ' + ago(o.uptime)}</span>`
    : '<span class="tag bad">oMLX 离线</span>';
  $('#ver').textContent = o ? 'oMLX ' + o.version : '—';
  $('#reqs').textContent = o ? o.total_requests : '—';
  $('#avg').textContent = o ? Math.round(o.avg_tps || 0) + ' tok/s' : '—';

  // 模型
  const loaded = models.filter(x => x.loaded);
  const loading = models.find(x => x.loading);
  if (loading) $('#mdlSum').innerHTML = '<span class="tag">加载中</span>';
  else if (loaded.length) $('#mdlSum').innerHTML = `<span class="tag ok">${loaded.length} 个在内存</span>`;
  else $('#mdlSum').textContent = models.length ? '都在硬盘' : '';
  $('#idleNote').textContent = idleAfter ? `${secs(idleAfter)}没人用就自动卸载` : '';
  if (loading) setTimeout(refresh, 1000); // 加载时一秒看一次
  $('#models').innerHTML =
    models
      .map(
        x => `
    <div class="mdl" data-id="${esc(x.id)}">
      <div class="top"><div class="id" title="${esc(x.id)}">${esc(x.id)}</div>
        <button class="btn" data-act="${x.loaded ? 'unload' : 'load'}" ${x.loading ? 'disabled' : ''}>${x.loaded ? '卸载' : x.loading ? '加载中' : '加载'}</button></div>
      <div class="s">${stateLine(x)}</div>${leftBar(x)}
    </div>`
      )
      .join('') || '<div class="empty">还没有模型</div>';
  if (B.contains('mm')) renderModelList();
  // 选中的模型没了（被删、还没选过）就换一个：优先在内存的
  if (models.some(x => x.id === model)) renderPicker();
  else if (models.length || model) setModel((loaded[0] || models[0] || { id: '' }).id);

  // 最近调用
  $('#callsSum').textContent = s.calls.length
    ? Math.round(s.calls[0].tps) + ' tok/s · ' + hm(s.calls[0].time)
    : '无';
  $('#calls').innerHTML =
    s.calls
      .map(
        c => `
    <div class="call"><span>${hm(c.time)}</span><span class="c" title="${esc(c.model)}">${esc(c.model)}</span>
      <span class="v">${Math.round(c.tps)} tok/s</span></div>`
      )
      .join('') || '<div class="empty">还没有调用</div>';
}

// 上下文卡片：这个对话占了模型多少上下文。切模型、换对话、发完消息、切联网时重算（300ms 防抖）
let contextTimer;
function scheduleContext() {
  clearTimeout(contextTimer);
  contextTimer = setTimeout(async () => {
    if (!model) return;
    const q = new URLSearchParams({ model, web: $('#web').checked });
    if (cur) q.set('cid', cur);
    const c = await json('/api/context?' + q).catch(() => ({}));
    if (!c.max) {
      $('#ctxSum').textContent = c.error ? '算不出' : '模型加载后显示';
      $('#ctxBody').innerHTML = '';
      return;
    }
    usage(
      '#ctx',
      c.max,
      [
        ['系统提示', '#b4b4b4', c.system],
        ['你的消息', '#8ab8ff', c.user],
        ['模型回复', 'var(--blue)', c.assistant]
      ],
      '剩余',
      kf
    );
  }, 300);
}

$('#pwShow').onclick = async e => {
  e.preventDefault();
  const pw = (await json('/api/password')).password;
  $('#pwRow').innerHTML = `<span style="user-select:all;-webkit-user-select:all">${esc(pw)}</span>`;
};

$('#omlxRestart').onclick = async () => {
  const button = $('#omlxRestart'),
    msg = $('#omlxRestartMsg');
  button.disabled = true;
  msg.textContent = '重启中，模型要重新加载…';
  const r = await api('/api/omlx/restart', { method: 'POST' });
  msg.textContent = r.ok ? '已重启' : '失败：' + (await why(r));
  button.disabled = false;
  refresh();
  setTimeout(() => (msg.textContent = ''), 4000);
};

// 局域网开关（只管这个网页；oMLX 的 API 端口不受它控制）。
// 自己正从局域网访问时，关掉等于把自己关在门外，所以要点两次
const loadSettings = async () => $('#lanSw').classList.toggle('on', (await json('/api/config')).lan);
$('#lanSw').onclick = async () => {
  const sw = $('#lanSw'),
    on = !sw.classList.contains('on');
  const fromLan = !/^(localhost|127\.|100\.|\[)/.test(location.hostname);
  if (!on && fromLan && !sw.dataset.sure) {
    sw.dataset.sure = 1;
    return toast('你现在就是从局域网打开的，关掉后这一页会立刻打不开。确定就再点一次。');
  }
  delete sw.dataset.sure;
  await post('/api/config', { lan: on });
  loadSettings();
};

/* ========== 5. 模型选择器 ========== */
function renderPicker() {
  const m = models.find(x => x.id === model);
  const hello = $('#helloSub');
  hello.className = 'tag ' + (!omlxUp ? 'bad' : m && m.loaded ? 'ok' : '');
  if (!omlxUp) hello.textContent = 'oMLX 没在运行';
  else if (!m) hello.textContent = '还没有模型，点右上角的方块下载一个';
  else if (m.loading) hello.textContent = '正在加载进内存…';
  else if (m.loaded) hello.textContent = '在内存，立刻就能答';
  else hello.textContent = `在硬盘，第一句先加载约 ${secs(m.load_seconds || 15)}`;
  $('#pickCur').innerHTML =
    (m ? dot(m) : '<span class="dot"></span>') +
    `<span class="nm">${m ? esc(m.id) : '选择模型'}</span><span class="car"></span>`;
}

$('#picker').onclick = e => {
  const item = e.target.closest('.it'),
    open = $('.pop');
  open?.remove();
  if (item) return setModel(item.dataset.id);
  if (e.target.closest('.foot')) return pane('mm');
  if (open) return; // 再点一下是收起
  const items = models.map(
    x => `
    <div class="it ${x.id === model ? 'on' : ''}" data-id="${esc(x.id)}">
      <span class="n">${esc(x.id)}</span><span class="s">${where(x)} · ${gb(x.size)}</span></div>`
  );
  $('#picker').insertAdjacentHTML(
    'beforeend',
    `<div class="pop">${items.join('')}<div class="foot">管理模型</div></div>`
  );
};

/* ========== 6. 模型管理 ========== */
function renderModelList() {
  $('#mSum').textContent = models.length
    ? `${models.length} 个 · ${models.filter(x => x.loaded).length} 个在内存`
    : '';
  $('#mList').innerHTML =
    models
      .map(
        x => `
    <div class="mi" data-id="${esc(x.id)}">
      <div class="top"><div class="name">${esc(x.id)}</div><button class="ib" data-act="more" title="更多">···</button></div>
      <div class="sub">${stateLine(x)}${x.context ? ' · 上下文 ' + kf(x.context) : ''}</div>${leftBar(x)}
      <div class="ops">
        <button class="btn" data-act="${x.loaded ? 'unload' : 'load'}" ${x.loading ? 'disabled' : ''}>${x.loaded ? '卸载' : '加载进内存'}</button>
        <button class="btn" data-act="use">在聊天里用</button></div>
    </div>`
      )
      .join('') || '<div class="empty">还没有模型，在下面搜一个下载</div>';
}

// 模型管理页和状态面板里的模型列表共用这一个点击处理
async function onModelClick(e) {
  const button = e.target.closest('button');
  if (!button) return;
  if (button.dataset.repo) {
    // 搜索结果里的"下载"
    const r = await post('/api/models/pull', { repo: button.dataset.repo });
    if (!r.ok) toast(await why(r));
    return pollPull();
  }
  const id = button.closest('[data-id]')?.dataset.id,
    act = button.dataset.act;
  if (!id) return;
  const url = '/api/models/' + encodeURIComponent(id);
  if (act === 'use') {
    setModel(id);
    return pane(null);
  }
  if (act === 'more') {
    e.stopPropagation();
    const r = button.getBoundingClientRect();
    return showMenu(r.right, r.bottom + 4, true, [
      ['复制名字', '', () => navigator.clipboard.writeText(id).catch(() => {})],
      null,
      [
        '删除模型',
        '',
        async () => {
          toast('正在删除 ' + id + '…');
          const r = await api(url, { method: 'DELETE' });
          toast(r.ok ? id + ' 已移到废纸篓' : await why(r));
          refresh();
        },
        '确认删除（进废纸篓）'
      ]
    ]);
  }
  // load / unload
  button.disabled = true;
  button.textContent = act === 'load' ? '加载中' : '…';
  setTimeout(refresh, 500); // 让卡片尽快显示"正在加载"
  const r = await api(`${url}/${act}`, { method: 'POST' });
  if (!r.ok) toast(await why(r));
  refresh();
}
$('#mBody').onclick = $('#models').onclick = onModelClick;

// HuggingFace 搜索结果 / 推荐的一行
function hubRows(list) {
  const installed = new Set(models.map(m => m.id));
  return list
    .map(x => {
      const [author, ...rest] = x.id.split('/');
      const size = x.est_gb ? ' · 约 ' + x.est_gb + ' GB' : '';
      const note = x.note ? ` · <span class="warn">${esc(x.note)}</span>` : '';
      const action = installed.has(x.local_id)
        ? '<span class="hint">已安装</span>'
        : `<button class="btn" data-repo="${esc(x.id)}">下载</button>`;
      return (
        `<div class="mr"><div class="n"><span class="au">${esc(author)}</span><b>${esc(rest.join('/'))}</b>` +
        `<div class="d">${kf(x.downloads)} 次下载${size}${note}</div></div>${action}</div>`
      );
    })
    .join('');
}

async function loadRecommended() {
  if (loadRecommended.done) return; // 推荐只拉一次
  loadRecommended.done = true;
  $('#mReco').innerHTML = '<div class="empty">正在拉推荐…</div>';
  const list = await json('/api/models/recommend').catch(() => []);
  $('#mReco').innerHTML = list.length
    ? '<div class="msec">推荐 · 按下载量，估算能装进这台机器的</div>' + hubRows(list)
    : '';
}

async function searchHub() {
  const q = $('#mSearch').value.trim();
  if (!q) return;
  $('#mResults').innerHTML = '<div class="empty">搜索中…</div>';
  const r = await api('/api/models/search?q=' + encodeURIComponent(q));
  if (!r.ok) return ($('#mResults').innerHTML = `<div class="empty err">${esc(await why(r))}</div>`);
  $('#mReco').innerHTML = '';
  $('#mResults').innerHTML = hubRows(await r.json()) || '<div class="empty">没搜到，换个词</div>';
}
$('#mSearchBtn').onclick = searchHub;
onEnter('#mSearch', searchHub);

// 下载进度：下载在后端跑，这里每 1.5 秒问一次
async function pollPull() {
  const p = await json('/api/models/pull'),
    box = $('#pullProg');
  box.hidden = p.state === 'idle';
  if (p.state === 'running') {
    const pct = p.total ? Math.round((p.done / p.total) * 100) : 0;
    box.innerHTML =
      `下载 ${esc(p.id)} · ${gb(p.done)} / ${gb(p.total)} · ${pct}%` +
      `<div class="bar"><i style="width:${pct}%;background:var(--blue)"></i></div>`;
    setTimeout(pollPull, 1500);
  } else if (p.state === 'error') {
    box.innerHTML = `<span class="err">下载失败：${esc(p.error)}</span>`;
  } else if (p.state === 'done') {
    const after = p.loaded ? ' · 已加载进内存，直接聊就行' : p.note ? ' · ' + p.note : '';
    box.textContent = `${p.skipped ? '已经有了' : '下好了'} ${p.id} · ${gb(p.size)}${after}`;
    if (pollPull.seen !== p.started) {
      // 每次下载完只切一次模型
      pollPull.seen = p.started;
      await refresh();
      if (models.some(m => m.id === p.id)) setModel(p.id);
    }
  }
}

/* ========== 7. 内置浏览器 ==========
 * 网页经 /api/view 代理后放进 iframe。iframe 没有 allow-same-origin，网页的脚本碰不到本站。
 * 网页里点链接时，注进去的脚本会 postMessage 告诉这里，由这里再经代理打开。 */
const browserHistory = { urls: [], i: -1 };
function go(url, push = true) {
  if (!/^https?:\/\//i.test(url)) url = 'https://' + url;
  if (push) {
    browserHistory.urls = [...browserHistory.urls.slice(0, browserHistory.i + 1), url];
    browserHistory.i = browserHistory.urls.length - 1;
  }
  $('#bUrl').value = url;
  $('#bFrame').src = '/api/view?url=' + encodeURIComponent(url);
  B.add('bhas');
  $('#bBack').disabled = browserHistory.i <= 0;
  $('#bFwd').disabled = browserHistory.i >= browserHistory.urls.length - 1;
  pane('web');
}
$('#bBack').onclick = () => go(browserHistory.urls[--browserHistory.i], false);
$('#bFwd').onclick = () => go(browserHistory.urls[++browserHistory.i], false);
$('#bExt').onclick = () =>
  browserHistory.urls[browserHistory.i] &&
  window.open(browserHistory.urls[browserHistory.i], '_blank', 'noopener');
onEnter('#bUrl', () => {
  const v = $('#bUrl').value.trim();
  if (v) go(v);
});
window.addEventListener('message', e => {
  const fromFrame = e.source === $('#bFrame').contentWindow;
  if (fromFrame && e.data?.homellm === 'nav' && /^https?:/.test(e.data.url)) go(e.data.url);
});

/* ========== 8. 右键菜单 ==========
 * items 每项是 [文字, 快捷键, 动作, 危险项的确认文字]，null 是分隔线。
 * 危险项（有确认文字的）第一次点只变红、换成确认文字，再点才执行。 */
let menu = null;
function closeMenu() {
  menu?.remove();
  menu = null;
  $('.menu-open')?.classList.remove('menu-open');
}
function showMenu(x, y, alignRight, items) {
  closeMenu();
  menu = document.createElement('div');
  menu.className = 'menu';
  menu.items = items;
  menu.innerHTML = items
    .map((it, i) =>
      it
        ? `<div class="item ${it[3] ? 'danger' : ''}" data-i="${i}"><span>${it[0]}</span><span class="k">${it[1]}</span></div>`
        : '<div class="sep"></div>'
    )
    .join('');
  document.body.appendChild(menu);
  const w = menu.offsetWidth,
    h = menu.offsetHeight; // 别超出窗口
  menu.style.left = Math.max(8, Math.min(alignRight ? x - w : x, innerWidth - w - 8)) + 'px';
  menu.style.top = (y + h > innerHeight - 8 ? Math.max(8, y - h) : y) + 'px';
  menu.onclick = e => {
    const el = e.target.closest('.item');
    if (el) pick(el);
  };
}
function pick(el) {
  const it = menu.items[el.dataset.i];
  if (it[3] && !el.classList.contains('arm')) {
    el.classList.add('arm');
    el.firstElementChild.textContent = it[3];
    return;
  }
  closeMenu();
  it[2]();
}
document.addEventListener('click', e => {
  // 点别处关掉菜单和模型下拉
  if (menu && !menu.contains(e.target)) closeMenu();
  if (!e.target.closest('#picker')) $('.pop')?.remove();
});
document.addEventListener('keydown', e => {
  // 菜单开着时：Esc 关，字母键直接选
  if (!menu) return;
  if (e.key === 'Escape') return closeMenu();
  const i = menu.items.findIndex(it => it && it[1] && it[1].toLowerCase() === e.key.toLowerCase());
  if (i >= 0) {
    e.preventDefault();
    pick(menu.querySelector(`[data-i="${i}"]`));
  }
});
window.addEventListener('resize', closeMenu);
$('#convs').addEventListener('scroll', closeMenu);

/* ========== 9. 对话列表 ========== */
async function loadConversations() {
  convs = await json('/api/conversations');
  renderConversations();
  const c = convs.find(v => v.id === cur);
  if (c) $('#convTitle').textContent = c.title;
}

function renderConversations() {
  const row = c =>
    `<div class="conv ${c.id === cur ? 'on' : ''}" data-id="${c.id}">` +
    `<span class="t">${esc(c.title)}</span><button class="more" title="更多">···</button></div>`;
  const pinned = convs.filter(c => c.pinned && !c.archived);
  const recent = convs.filter(c => !c.pinned && !c.archived);
  const archived = convs.filter(c => c.archived);
  let html = '';
  if (pinned.length) html += '<div class="sect">置顶</div>' + pinned.map(row).join('');
  html +=
    '<div class="sect">最近</div>' + (recent.map(row).join('') || '<div class="empty">还没有对话</div>');
  if (archived.length) {
    html += `<div class="sect tog">${showArchived ? '▾' : '▸'} 已归档 ${archived.length}</div>`;
    if (showArchived) html += archived.map(row).join('');
  }
  $('#convs').innerHTML = html;
}

async function patch(c, body) {
  await post('/api/conversations/' + c.id, body, 'PATCH');
  await loadConversations();
}

function conversationMenu(el, x, y, alignRight) {
  const c = convs.find(v => v.id === el.dataset.id);
  showMenu(x, y, alignRight, [
    [c.pinned ? '取消置顶' : '置顶', 'P', () => patch(c, { pinned: !c.pinned })],
    ['重命名', 'R', () => rename(c)],
    null,
    [
      c.archived ? '取消归档' : '归档',
      'A',
      async () => {
        await patch(c, { archived: !c.archived, pinned: false });
        if (cur === c.id && !c.archived) showHome();
      }
    ],
    [
      '删除',
      'D',
      async () => {
        await api('/api/conversations/' + c.id, { method: 'DELETE' });
        cur === c.id ? showHome() : loadConversations();
      },
      '确认删除'
    ]
  ]);
  el.classList.add('menu-open');
}

$('#convs').onclick = e => {
  if (e.target.closest('.tog')) {
    showArchived = !showArchived;
    return renderConversations();
  }
  const el = e.target.closest('.conv');
  if (!el || e.target.closest('input')) return;
  if (e.target.closest('.more')) {
    e.stopPropagation();
    const r = e.target.getBoundingClientRect();
    conversationMenu(el, r.right, r.bottom + 4, true);
  } else openConversation(el.dataset.id);
};
$('#convs').oncontextmenu = e => {
  const el = e.target.closest('.conv');
  if (el) {
    e.preventDefault();
    conversationMenu(el, e.clientX, e.clientY);
  }
};

// 原地把标题换成输入框。回车或点别处保存，Esc 放弃
function rename(c) {
  const title = $(`.conv[data-id="${c.id}"] .t`);
  if (!title) return;
  const input = document.createElement('input');
  input.value = c.title;
  title.replaceWith(input);
  input.focus();
  input.select();
  let done = false;
  const finish = save => {
    if (done) return;
    done = true;
    const v = input.value.trim();
    save && v && v !== c.title ? patch(c, { title: v }) : renderConversations();
  };
  input.onkeydown = e => {
    if (e.key === 'Enter' && !e.isComposing) finish(true);
    else if (e.key === 'Escape') finish(false);
  };
  input.onblur = () => finish(true);
}

function show(id, title, html) {
  cur = id;
  $('#convTitle').textContent = title;
  $('#msgs').innerHTML = html;
  $('#hello').hidden = !!id;
  $('.main').classList.toggle('blank', !id);
  if (id) scrollEnd();
  renderConversations();
  B.remove('side-open', 'panel-open');
  scheduleContext();
  $('#text').focus();
}
function showHome() {
  show(null, 'homeLLM', '');
  loadConversations();
}
async function openConversation(id) {
  const c = await json('/api/conversations/' + id);
  if (models.some(m => m.id === c.model)) model = c.model; // 切回这个对话上次用的模型
  renderPicker();
  show(id, c.title, c.messages.map(render).join(''));
}
$('#newConv').onclick = showHome;

/* ========== 10. 消息 ========== */
function scrollEnd() {
  const box = $('#scroll');
  box.scrollTop = box.scrollHeight;
}

function render(m) {
  if (m.role === 'user') {
    const atts = (m.attachments || [])
      .map(a =>
        (a.type || '').startsWith('image/')
          ? `<img src="${esc(fileUrl(a))}" alt="${esc(a.name)}">`
          : `<span class="fchip">📄 ${esc(a.name)}</span>`
      )
      .join('');
    return `<div class="m-user" data-mid="${m.id || ''}"><div>
      ${atts && `<div class="uatts">${atts}</div>`}${m.content ? `<div class="b">${esc(m.content)}</div>` : ''}
      <div class="acts"><button data-act="edit">${I.edit} 编辑</button><button data-act="copy" title="复制">${I.copy}</button></div>
    </div></div>`;
  }
  const st = m.stats;
  const think = m.reasoning
    ? `<details class="think"><summary class="tag">思考过程</summary><div class="body">${esc(m.reasoning)}</div></details>`
    : '';
  const steps = st?.steps?.length
    ? `<div class="steps">${st.steps.map(d => `<div class="step done">${I.step}<span>${esc(d)}</span></div>`).join('')}</div>`
    : '';
  const meta = [
    st?.tps && `${st.tps} tok/s · ${st.tokens} tokens · 首字 ${st.ttft}s`,
    st?.stopped && '已停止'
  ].filter(Boolean);
  return `<div class="m-ai" data-mid="${m.id || ''}">${think}${steps}<div class="c">${md(m.content)}</div>
    ${meta.length ? `<div class="meta">${meta.join(' · ')}</div>` : ''}
    <div class="acts"><button data-act="copy">${I.copy} 复制</button><button data-act="redo">${I.redo} 重新生成</button></div></div>`;
}

$('#msgs').addEventListener('click', async e => {
  // 链接：普通点击在内置浏览器打开，⌘ / Ctrl / Shift 点击才开新标签
  const link = e.target.closest('a[href^="http"]');
  if (link && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
    e.preventDefault();
    return go(link.href);
  }
  // 图片：点开看大图。用 DOM 设 src，不拼 HTML
  const img = e.target.closest('.uatts img');
  if (img) {
    const big = new Image();
    big.src = img.src;
    $('#zoom').replaceChildren(big);
    return $('#zoom').classList.add('on');
  }
  const button = e.target.closest('.acts button,.ph button');
  if (!button) return;
  const act = button.dataset.act,
    wrap = e.target.closest('[data-mid]');
  const text =
    (act === 'code' ? button.closest('pre').querySelector('code') : wrap?.querySelector('.c,.b'))
      ?.innerText || '';
  if (act === 'copy' || act === 'code') {
    if (!text) return;
    await navigator.clipboard.writeText(text).catch(() => {});
    const old = button.innerHTML;
    button.textContent = '已复制';
    setTimeout(() => (button.innerHTML = old), 1200);
  } else if (busy) {
    return;
  } else if (act === 'redo') {
    $$('#msgs .m-ai').pop()?.remove();
    stream('regenerate', {});
  } else {
    // edit：把内容放回输入框，发送时先删掉这条及之后的
    editFrom = +wrap.dataset.mid;
    $('#text').value = text;
    $('#editing').hidden = false;
    $('#text').focus();
    grow();
  }
});
$('#zoom').onclick = () => $('#zoom').classList.remove('on');
$('#editCancel').onclick = () => {
  editFrom = null;
  $('#editing').hidden = true;
  $('#text').value = '';
  grow();
};

/* ========== 11. 附件 ==========
 * 选中就上传，后端返回一个名字（file）；发消息时只带这个名字。上传完之前不让发。 */
function renderAttachments() {
  $('#atts').innerHTML = pending
    .map(
      (a, i) =>
        `<div class="att ${a.file ? '' : 'up'}">` +
        `${a.preview ? `<img src="${a.preview}">` : '📄'}<span class="fn">${esc(a.name)}</span>` +
        `<span class="rm" data-i="${i}">×</span></div>`
    )
    .join('');
}
$('#atts').onclick = e => {
  if (e.target.dataset.i) {
    pending.splice(+e.target.dataset.i, 1);
    renderAttachments();
  }
};

async function addFiles(files) {
  for (const f of files) {
    const a = {
      name: f.name,
      type: f.type,
      preview: f.type.startsWith('image/') ? URL.createObjectURL(f) : null
    };
    pending.push(a);
    renderAttachments();
    const form = new FormData();
    form.append('file', f);
    const r = await api('/api/upload', { method: 'POST', body: form }).catch(() => null);
    if (r?.ok) Object.assign(a, await r.json());
    else {
      pending = pending.filter(x => x !== a);
      toast('上传失败：' + (r ? await why(r) : '网络断了'));
    }
    renderAttachments();
  }
}
$('#attach').onclick = () => $('#file').click();
$('#file').onchange = e => {
  addFiles([...e.target.files]);
  e.target.value = '';
};
$('#text').addEventListener('paste', e => {
  const files = [...(e.clipboardData?.files || [])];
  if (files.length) {
    e.preventDefault();
    addFiles(files);
  }
});
document.addEventListener('dragover', e => e.preventDefault());
document.addEventListener('drop', e => {
  e.preventDefault();
  addFiles([...(e.dataTransfer?.files || [])]);
});

/* ========== 12. 发送和接收 ========== */
function grow() {
  // 输入框随内容长高，最高 220px
  const t = $('#text');
  t.style.height = 'auto';
  t.style.height = Math.min(220, t.scrollHeight) + 'px';
}

function setBusy(on) {
  busy = on;
  $('#send').classList.toggle('stop', on);
  $('#send').innerHTML = on ? I.stop : I.send;
  $('#send').title = on ? '停止' : '发送';
  $('#live').textContent = on ? '生成中…' : '';
}

// 停止：先请后端停（它会存下已生成的部分），3 秒还没收尾就直接断开。
// 只断这一次的请求，别误伤紧接着的重新生成
function stopGenerating() {
  api(`/api/conversations/${cur}/stop`, { method: 'POST' }).catch(() => {});
  $('#live').textContent = '正在停止…';
  const mine = aborter;
  setTimeout(() => mine.abort(), 3000);
}

async function send() {
  if (busy) return; // 生成中回车不发送也不停止，只有点方块按钮才停
  const text = $('#text').value.trim();
  if (!text && !pending.length) return;
  if (!model) return toast('还没有模型，先点右上角的方块图标下载一个');
  if (pending.some(a => !a.file)) return toast('附件还在上传，稍等');
  if (!cur) {
    // 首页发的第一句：先建对话
    cur = (await (await post('/api/conversations', { model })).json()).id;
    $('#msgs').innerHTML = '';
    $('#convTitle').textContent = (text || pending[0].name).slice(0, 30);
  }
  if (editFrom) {
    // 编辑：删掉那条及之后的，再当新消息发
    await api(`/api/conversations/${cur}/messages/${editFrom}`, { method: 'DELETE' });
    let hit = false;
    for (const el of [...$('#msgs').children]) {
      hit = hit || +el.dataset.mid === editFrom;
      if (hit) el.remove();
    }
    editFrom = null;
    $('#editing').hidden = true;
  }
  const attachments = pending.map(a => ({ file: a.file, name: a.name, type: a.type }));
  pending = [];
  renderAttachments();
  $('#hello').hidden = true;
  $('.main').classList.remove('blank');
  $('#text').value = '';
  grow();
  $('#msgs').insertAdjacentHTML('beforeend', render({ role: 'user', content: text, attachments }));
  stream('chat', { content: text, attachments });
}

// 发请求并把 SSE 流画到一个新的回复气泡里。kind = 'chat' | 'regenerate'
async function stream(kind, extra) {
  setBusy(true);
  $('#msgs').insertAdjacentHTML(
    'beforeend',
    `<div class="m-ai">
    <details class="think" open hidden><summary class="tag">思考中</summary><div class="body"></div></details>
    <div class="steps"></div><div class="c"></div><div class="meta"></div></div>`
  );
  const bubble = $('#msgs').lastElementChild,
    q = s => bubble.querySelector(s);
  const scroller = $('#scroll'),
    cid = cur,
    t0 = Date.now();
  let chunks = 0,
    raw = '',
    follow = true,
    finished = false;
  let cold = models.find(x => x.id === model && !x.loaded); // 模型不在内存：第一个字之前先显示"正在加载"
  if (cold) {
    q('.steps').innerHTML =
      `<div class="step">${I.cube}<span>正在把模型加载进内存，约 ${secs(cold.load_seconds || 15)}…</span></div>`;
    $('#live').textContent = '加载模型中…';
    setTimeout(refresh, 800);
  }
  scrollEnd();
  // 用户往上翻了就别再自动滚到底
  const onScroll = () => (follow = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80);
  scroller.addEventListener('scroll', onScroll);
  const fail = msg => q('.c').insertAdjacentHTML('beforeend', `<p class="err">出错：${esc(msg)}</p>`);
  const handle = {
    // 每种事件怎么画，见 chat.py 开头的说明
    r: d => {
      q('.think').hidden = false;
      q('.think .body').textContent += d;
      q('.think .body').scrollTop = 1e9;
    },
    c: d => {
      raw += d;
      chunks++;
      q('.c').innerHTML = md(raw);
    },
    tool: d =>
      q('.steps').insertAdjacentHTML('beforeend', `<div class="step">${I.step}<span>${esc(d)}…</span></div>`),
    tool_done: d => {
      const last = q('.steps').lastElementChild;
      last.classList.add('done');
      last.querySelector('span').textContent = d;
    },
    error: fail,
    done: () => (finished = true)
  };

  aborter = new AbortController();
  try {
    const body = { ...extra, model, thinking: $('#think').checked, web: $('#web').checked };
    const resp = await post(`/api/conversations/${cid}/${kind}`, body, 'POST', aborter.signal);
    if (!resp.ok) fail(await why(resp));
    else {
      const reader = resp.body.getReader(),
        decoder = new TextDecoder();
      let buf = '',
        end;
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        while ((end = buf.indexOf('\n\n')) >= 0) {
          // 一条 SSE 事件以空行结束
          const line = buf.slice(0, end).trim();
          buf = buf.slice(end + 2);
          if (!line.startsWith('data:')) continue;
          const ev = JSON.parse(line.slice(5));
          if (cold) {
            cold = null;
            q('.step').classList.add('done');
            q('.step span').textContent = `模型已加载进内存，用了 ${secs((Date.now() - t0) / 1000)}`;
            refresh();
          }
          handle[ev.t]?.(ev.d);
          if (chunks) $('#live').textContent = Math.round(chunks / ((Date.now() - t0) / 1000)) + ' 块/秒';
          else $('#live').textContent = ev.t === 'tool' ? '' : '等首字…';
          if (follow) scrollEnd();
        }
      }
    }
  } catch (e) {
    if (e.name !== 'AbortError') fail(e.message);
  }
  scroller.removeEventListener('scroll', onScroll);
  aborter = null;
  setBusy(false);

  // 从后端重新拉一遍这个对话：拿到消息 id（编辑、重新生成要用）和统计。被打断时后端要一小会儿才存好
  if (!finished) await new Promise(r => setTimeout(r, 800));
  if (cur === cid) {
    const c = await json('/api/conversations/' + cid),
      errors = bubble.querySelectorAll('.err');
    $('#msgs').innerHTML = c.messages.map(render).join('');
    $('#msgs').append(...errors);
    if (follow) scrollEnd();
  }
  loadConversations();
  refresh();
  scheduleContext();
  $('#text').focus();
  setTimeout(loadConversations, 3500); // 模型起标题要一两秒，稍后再拉一次
}

$('#send').onclick = () => (busy ? stopGenerating() : send());
onEnter('#text', send);
$('#text').addEventListener('input', grow);

// 联网、思考两个开关，记住上次的选择（联网默认开）
for (const k of ['web', 'think']) {
  $('#' + k).checked = !!keep.get(k, k === 'web');
  $('#' + k).onchange = e => {
    keep.set(k, e.target.checked);
    if (k === 'web' && e.target.checked && !$('#think').checked) {
      // 联网要多步推理，顺手把思考打开
      $('#think').checked = true;
      keep.set('think', true);
    }
    if (k === 'web') scheduleContext(); // 联网会多一段系统提示
  };
}

/* ========== 13. 启动 ========== */
setBusy(false);
renderPicker();
refresh();
setInterval(refresh, 5000);
loadSettings();
pollPull();
loadConversations();
