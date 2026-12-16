/* 左栏的对话列表：打开、置顶、重命名、归档、删除；以及切换中间显示哪个对话。 */
import { $, B, api, esc, json, post } from './util.js';
import { state } from './state.js';
import { closeMenu, showMenu } from './menu.js';
import { renderPicker } from './picker.js';
import { scheduleContext } from './panel.js';
import { render, scrollEnd } from './messages.js';

let convs = [];
let showArchived = false;

export async function loadConversations() {
  convs = await json('/api/conversations');
  renderConversations();
  const c = convs.find(v => v.id === state.cur);
  if (c) $('#convTitle').textContent = c.title;
}

function renderConversations() {
  const row = c =>
    `<div class="conv ${c.id === state.cur ? 'on' : ''}" data-id="${c.id}">` +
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

// ---------- 切换中间显示的对话 ----------
function show(id, title, html) {
  state.cur = id;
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

export function showHome() {
  show(null, 'homeLLM', '');
  loadConversations();
}

async function openConversation(id) {
  const c = await json('/api/conversations/' + id);
  if (state.models.some(m => m.id === c.model)) state.model = c.model; // 切回这个对话上次用的模型
  renderPicker();
  show(id, c.title, c.messages.map(render).join(''));
}

$('#newConv').onclick = showHome;

// ---------- 菜单里的操作 ----------
async function patch(c, body) {
  await post('/api/conversations/' + c.id, body, 'PATCH');
  await loadConversations();
}

async function toggleArchived(c) {
  await patch(c, { archived: !c.archived, pinned: false });
  if (state.cur === c.id && !c.archived) showHome();
}

async function remove(c) {
  await api('/api/conversations/' + c.id, { method: 'DELETE' });
  state.cur === c.id ? showHome() : loadConversations();
}

function conversationMenu(el, x, y, alignRight) {
  const c = convs.find(v => v.id === el.dataset.id);
  showMenu(x, y, alignRight, [
    [c.pinned ? '取消置顶' : '置顶', 'P', () => patch(c, { pinned: !c.pinned })],
    ['重命名', 'R', () => rename(c)],
    null,
    [c.archived ? '取消归档' : '归档', 'A', () => toggleArchived(c)],
    ['删除', 'D', () => remove(c), '确认删除']
  ]);
  el.classList.add('menu-open');
}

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
$('#convs').addEventListener('scroll', closeMenu);
