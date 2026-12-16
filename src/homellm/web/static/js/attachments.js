/* 输入框里的附件：选文件、粘贴、拖进来。选中就上传，后端返回一个名字（file），
 * 发消息时只带这个名字。上传完之前不让发。 */
import { $, api, esc, toast, why } from './util.js';

let pending = []; // 还没发出去的附件：{name, type, preview, file（上传完才有）}

export const hasAttachments = () => pending.length > 0;
export const stillUploading = () => pending.some(a => !a.file);
export const firstName = () => pending[0]?.name || '';

// 发送时取走全部附件，输入框里清空
export function takeAttachments() {
  const out = pending.map(a => ({ file: a.file, name: a.name, type: a.type }));
  pending = [];
  renderAttachments();
  return out;
}

function renderAttachments() {
  const chip = (a, i) =>
    `<div class="att ${a.file ? '' : 'up'}">` +
    `${a.preview ? `<img src="${a.preview}">` : '📄'}<span class="fn">${esc(a.name)}</span>` +
    `<span class="rm" data-i="${i}">×</span></div>`;
  $('#atts').innerHTML = pending.map(chip).join('');
}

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

$('#atts').onclick = e => {
  if (e.target.dataset.i) {
    pending.splice(+e.target.dataset.i, 1);
    renderAttachments();
  }
};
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
