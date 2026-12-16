/* ··· 菜单和右键菜单（对话、模型共用）。
 * items 每项是 [文字, 快捷键, 动作, 危险项的确认文字]，null 是分隔线。
 * 危险项（有确认文字的）第一次点只变红、换成确认文字，再点才执行。 */
import { $ } from './util.js';

let menu = null;

export function closeMenu() {
  menu?.remove();
  menu = null;
  $('.menu-open')?.classList.remove('menu-open');
}

// 在 (x, y) 打开；alignRight 时菜单右边对齐 x。会挪进窗口里，不超出边
export function showMenu(x, y, alignRight, items) {
  closeMenu();
  menu = document.createElement('div');
  menu.className = 'menu';
  menu.items = items;
  menu.innerHTML = items
    .map((it, i) =>
      it
        ? `<div class="item ${it[3] ? 'danger' : ''}" data-i="${i}">` +
          `<span>${it[0]}</span><span class="k">${it[1]}</span></div>`
        : '<div class="sep"></div>'
    )
    .join('');
  document.body.appendChild(menu);
  const w = menu.offsetWidth,
    h = menu.offsetHeight;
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
