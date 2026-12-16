/* 输入框和发送：发消息、读流式回复画进气泡、停止；联网 / 思考两个开关。 */
import { $, I, esc, json, keep, onEnter, post, api, secs, toast, why } from './util.js';
import { state } from './state.js';
import { md } from './markdown.js';
import { refresh, scheduleContext } from './panel.js';
import { loadConversations } from './conversations.js';
import { render, scrollEnd } from './messages.js';
import { firstName, hasAttachments, stillUploading, takeAttachments } from './attachments.js';

let aborter = null; // 用来掐断正在进行的流式请求

// 输入框随内容长高，最高 220px
export function grow() {
  const t = $('#text');
  t.style.height = 'auto';
  t.style.height = Math.min(220, t.scrollHeight) + 'px';
}

export function setBusy(on) {
  state.busy = on;
  $('#send').classList.toggle('stop', on);
  $('#send').innerHTML = on ? I.stop : I.send;
  $('#send').title = on ? '停止' : '发送';
  $('#live').textContent = on ? '生成中…' : '';
}

// 停止：先请后端停（它会存下已生成的部分），3 秒还没收尾就直接断开。
// 只断这一次的请求，别误伤紧接着的重新生成
function stopGenerating() {
  api(`/api/conversations/${state.cur}/stop`, { method: 'POST' }).catch(() => {});
  $('#live').textContent = '正在停止…';
  const mine = aborter;
  setTimeout(() => mine.abort(), 3000);
}

async function send() {
  if (state.busy) return; // 生成中回车不发送也不停止，只有点方块按钮才停
  const text = $('#text').value.trim();
  if (!text && !hasAttachments()) return;
  if (!state.model) return toast('还没有模型，先点右上角的方块图标下载一个');
  if (stillUploading()) return toast('附件还在上传，稍等');
  if (!state.cur) {
    // 首页发的第一句：先建对话
    state.cur = (await (await post('/api/conversations', { model: state.model })).json()).id;
    $('#msgs').innerHTML = '';
    $('#convTitle').textContent = (text || firstName()).slice(0, 30);
  }
  if (state.editFrom) await dropEdited();
  const attachments = takeAttachments();
  $('#hello').hidden = true;
  $('.main').classList.remove('blank');
  $('#text').value = '';
  grow();
  $('#msgs').insertAdjacentHTML('beforeend', render({ role: 'user', content: text, attachments }));
  stream('chat', { content: text, attachments });
}

// 编辑后发送：先删掉被编辑的那条及之后的（后端和页面上都删），再当新消息发
async function dropEdited() {
  await api(`/api/conversations/${state.cur}/messages/${state.editFrom}`, { method: 'DELETE' });
  let hit = false;
  for (const el of [...$('#msgs').children]) {
    hit = hit || +el.dataset.mid === state.editFrom;
    if (hit) el.remove();
  }
  state.editFrom = null;
  $('#editing').hidden = true;
}

// 发请求并把 SSE 流画到一个新的回复气泡里。kind = 'chat' | 'regenerate'
export async function stream(kind, extra) {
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
    cid = state.cur,
    t0 = Date.now();
  let chunks = 0,
    raw = '',
    follow = true,
    finished = false;
  // 模型不在内存：第一个字之前先显示"正在加载"
  let cold = state.models.find(x => x.id === state.model && !x.loaded);
  if (cold) {
    const wait = secs(cold.load_seconds || 15);
    q('.steps').innerHTML = `<div class="step">${I.cube}<span>正在把模型加载进内存，约 ${wait}…</span></div>`;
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
  const onEvent = ev => {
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
  };

  aborter = new AbortController();
  try {
    const body = { ...extra, model: state.model, thinking: $('#think').checked, web: $('#web').checked };
    const resp = await post(`/api/conversations/${cid}/${kind}`, body, 'POST', aborter.signal);
    if (resp.ok) await readEvents(resp, onEvent);
    else fail(await why(resp));
  } catch (e) {
    if (e.name !== 'AbortError') fail(e.message);
  }
  scroller.removeEventListener('scroll', onScroll);
  aborter = null;
  setBusy(false);
  await afterReply(cid, bubble, finished, follow);
}

// 读 SSE 流，每收到一条事件调一次 onEvent
async function readEvents(resp, onEvent) {
  const reader = resp.body.getReader(),
    decoder = new TextDecoder();
  let buf = '',
    end;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buf += decoder.decode(value, { stream: true });
    while ((end = buf.indexOf('\n\n')) >= 0) {
      // 一条 SSE 事件以空行结束
      const line = buf.slice(0, end).trim();
      buf = buf.slice(end + 2);
      if (line.startsWith('data:')) onEvent(JSON.parse(line.slice(5)));
    }
  }
}

// 回复结束后，从后端重新拉一遍这个对话：拿到消息 id（编辑、重新生成要用）和统计。
// 出错提示是只在页面上的，拉完再放回去
async function afterReply(cid, bubble, finished, follow) {
  if (!finished) await new Promise(r => setTimeout(r, 800)); // 被打断时后端要一小会儿才存好
  if (state.cur === cid) {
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

$('#send').onclick = () => (state.busy ? stopGenerating() : send());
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
