/* 聊天区里的消息：渲染一条消息，消息下面的复制 / 编辑 / 重新生成，点链接、看大图。 */
import { $, $$, I, esc, fileUrl } from './util.js';
import { state } from './state.js';
import { md } from './markdown.js';
import { go } from './browser.js';
import { grow, stream } from './chat.js';

export function scrollEnd() {
  const box = $('#scroll');
  box.scrollTop = box.scrollHeight;
}

// 一条消息（后端存的格式）→ HTML
export function render(m) {
  return m.role === 'user' ? renderUser(m) : renderAssistant(m);
}

function renderUser(m) {
  const atts = (m.attachments || [])
    .map(a =>
      (a.type || '').startsWith('image/')
        ? `<img src="${esc(fileUrl(a))}" alt="${esc(a.name)}">`
        : `<span class="fchip">📄 ${esc(a.name)}</span>`
    )
    .join('');
  const acts =
    `<button data-act="edit">${I.edit} 编辑</button>` +
    `<button data-act="copy" title="复制">${I.copy}</button>`;
  const text = m.content ? `<div class="b">${esc(m.content)}</div>` : '';
  return `<div class="m-user" data-mid="${m.id || ''}"><div>
      ${atts && `<div class="uatts">${atts}</div>`}${text}
      <div class="acts">${acts}</div>
    </div></div>`;
}

function renderAssistant(m) {
  const st = m.stats;
  const think = m.reasoning
    ? '<details class="think"><summary class="tag">思考过程</summary>' +
      `<div class="body">${esc(m.reasoning)}</div></details>`
    : '';
  const step = d => `<div class="step done">${I.step}<span>${esc(d)}</span></div>`;
  const steps = st?.steps?.length ? `<div class="steps">${st.steps.map(step).join('')}</div>` : '';
  const meta = [
    st?.tps && `${st.tps} tok/s · ${st.tokens} tokens · 首字 ${st.ttft}s`,
    st?.stopped && '已停止'
  ].filter(Boolean);
  const acts =
    `<button data-act="copy">${I.copy} 复制</button>` + `<button data-act="redo">${I.redo} 重新生成</button>`;
  return `<div class="m-ai" data-mid="${m.id || ''}">${think}${steps}<div class="c">${md(m.content)}</div>
    ${meta.length ? `<div class="meta">${meta.join(' · ')}</div>` : ''}
    <div class="acts">${acts}</div></div>`;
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
  } else if (state.busy) {
    return;
  } else if (act === 'redo') {
    $$('#msgs .m-ai').pop()?.remove();
    stream('regenerate', {});
  } else {
    // edit：把内容放回输入框，发送时先删掉这条及之后的
    state.editFrom = +wrap.dataset.mid;
    $('#text').value = text;
    $('#editing').hidden = false;
    $('#text').focus();
    grow();
  }
});
$('#zoom').onclick = () => $('#zoom').classList.remove('on');
$('#editCancel').onclick = () => {
  state.editFrom = null;
  $('#editing').hidden = true;
  $('#text').value = '';
  grow();
};
