/* 把模型回复渲染成 HTML。只支持模型常用的几样：
 * 段落、### 标题、列表、``` 代码块、`行内代码`、**粗体**、链接。
 * 安全的关键：每段文字都先 esc() 再加标签，模型输出里的 < > 永远只是字。 */
import { esc } from './util.js';

const LIST_ITEM = /^\s*([-*•]|\d+[.、)])\s+/;

export function md(src) {
  // 按 ``` 切开：奇数段在代码块里面，偶数段是普通文字
  const parts = src.split(/```/);
  return parts.map((part, i) => (i % 2 ? codeBlock(part) : paragraphs(part))).join('');
}

// 普通文字按空行分块
function paragraphs(text) {
  return text
    .split(/\n{2,}/)
    .map(block)
    .join('');
}

// ``` 里面的一段：第一行是语言名
function codeBlock(part) {
  const nl = part.indexOf('\n');
  const lang = esc(part.slice(0, Math.max(nl, 0)).trim() || '代码');
  const code = esc(part.slice(nl + 1).replace(/\n$/, ''));
  const head = `<div class="ph"><span>${lang}</span><button data-act="code">复制</button></div>`;
  return `<pre>${head}<code>${code}</code></pre>`;
}

// 空行隔开的一块：整块都是列表项就是列表，单行 # 开头是标题，否则是段落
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
