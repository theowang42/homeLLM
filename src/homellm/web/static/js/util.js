/* 小工具：取元素、请求后端、转义、格式化、本地偏好、图标、提示条、回车键。不依赖别的模块。 */

export const $ = s => document.querySelector(s);
export const $$ = s => [...document.querySelectorAll(s)];
export const B = document.body.classList; // 页面状态都记在 body 的 class 上，CSS 据此切换布局

// 请求后端。没登录（401）就跳去登录页
export async function api(url, options) {
  const r = await fetch(url, options);
  if (r.status === 401) {
    location.href = '/login';
    throw new Error('需要登录');
  }
  return r;
}
export const post = (url, body, method = 'POST', signal) =>
  api(url, { method, signal, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
export const json = async url => (await api(url)).json();
// 后端出错时的说明文字（FastAPI 放在 detail 里）
export async function why(r) {
  const t = await r.text();
  try {
    return JSON.parse(t).detail || t;
  } catch (_) {
    return t.slice(0, 160);
  }
}

// 往 HTML 里放任何外来文字（模型输出、文件名、标题…）前都要先过这个
export const esc = s =>
  String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
export const fileUrl = a => '/api/files/' + encodeURIComponent(a.file);

export const gb = n => (n ? (n / 1073741824).toFixed(1) + ' GB' : '0'); // 1024 进制，和活动监视器、oMLX 一致
// 1234 → 1.2k，56789 → 57k，1234567 → 1.2M
export function kf(n) {
  if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
  if (n >= 1e4) return Math.round(n / 1e3) + 'k';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return String(n);
}
// 运行了多久
export function ago(sec) {
  sec = Math.max(0, sec | 0);
  if (sec < 60) return sec + ' 秒';
  if (sec < 3600) return ((sec / 60) | 0) + ' 分钟';
  if (sec < 86400) return ((sec / 3600) | 0) + ' 小时';
  return ((sec / 86400) | 0) + ' 天';
}
// 还要多久
export const secs = n => (n < 90 ? Math.max(1, Math.round(n)) + ' 秒' : Math.round(n / 60) + ' 分钟');
export const hm = isoTime => isoTime.slice(11, 16);
export const mobile = () => matchMedia('(max-width:900px)').matches;

// 记在浏览器里的偏好（栏的开合、开关状态）
export const keep = {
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
export const I = {
  send: icon('<path d="M12 19V5M5 12l7-7 7 7"/>'),
  stop: icon('<rect x="6" y="6" width="12" height="12" rx="2"/>'),
  step: icon('<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>'),
  cube: icon('<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zM4 7.5l8 4.5 8-4.5M12 12v9"/>'),
  copy: icon('<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a1 1 0 0 1 1-1h10"/>'),
  redo: icon('<path d="M20 11a8 8 0 1 0 2 5.3M20 4v7h-7"/>'),
  edit: icon('<path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>')
};

let toastTimer;
export function toast(msg) {
  $('.toast')?.remove();
  document.body.insertAdjacentHTML('beforeend', `<div class="toast">${esc(msg)}</div>`);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('.toast')?.remove(), 4500);
}

// 回车触发 fn（Shift+回车换行）。中文输入法选字的那下回车不算：
// WebKit 在选字回车之前就触发 compositionend，isComposing 已经是 false，所以自己记时间
let composedAt = 0;
document.addEventListener('compositionend', () => (composedAt = Date.now()));
export function onEnter(selector, fn) {
  $(selector).addEventListener('keydown', e => {
    const composing = e.isComposing || e.keyCode === 229 || Date.now() - composedAt < 120;
    if (e.key !== 'Enter' || e.shiftKey || composing) return;
    e.preventDefault();
    if (!e.repeat) fn();
  });
}
