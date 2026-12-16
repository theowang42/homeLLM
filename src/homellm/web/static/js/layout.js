/* 布局：左右栏收放、右栏显示什么、状态面板卡片的开合。
 * body 上的 class：no-side / no-panel 收起左 / 右栏；mm、web 让右栏显示模型管理、浏览器；
 * 手机上两栏变抽屉，side-open / panel-open 表示抽屉拉开。 */
import { $, $$, B, keep, mobile } from './util.js';
import { loadRecommended, renderModelList } from './models.js';

// toggle 是要切换的 class；不给就只按现状刷新按钮的高亮
export function layout(toggle) {
  if (toggle) {
    B.toggle(toggle);
    keep.set('layout', { side: B.contains('no-side'), panel: B.contains('no-panel') });
  }
  $('#openSide').classList.toggle('on', !B.contains('no-side'));
  $('#openPanel').classList.toggle('on', !B.contains('no-panel'));
}

// 右栏显示什么：'web' 浏览器 | 'mm' 模型管理 | null 状态面板
export function pane(name) {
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
