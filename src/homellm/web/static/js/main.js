/* homeLLM 网页前端的入口。没有框架、没有构建步骤：浏览器直接加载这些 ES 模块，改了刷新就生效。
 *
 * 页面分三栏：左边对话列表 | 中间聊天 | 右边侧栏（状态面板 / 模型管理 / 内置浏览器 三选一）。
 * 每个模块管一块，加载时绑好自己那块的事件：
 *   util.js           小工具：取元素、请求后端、转义、格式化、本地偏好、图标
 *   state.js          几个模块共用的状态（当前对话、模型列表、选中的模型…）
 *   markdown.js       把模型回复渲染成 HTML（先整体转义再加标签，模型输出不能注入脚本）
 *   layout.js         左右栏收放、右栏切换
 *   panel.js          状态面板：内存、模型、服务、上下文、最近调用、设置；每 5 秒刷新
 *   picker.js         输入框下方选模型的下拉
 *   models.js         模型管理：已安装、搜索、下载
 *   browser.js        内置浏览器：经 /api/view 代理打开网页
 *   menu.js           ··· 菜单和右键菜单
 *   conversations.js  左栏对话列表：打开、置顶、重命名、归档、删除
 *   messages.js       一条消息的渲染，复制 / 编辑 / 重新生成，看大图
 *   attachments.js    附件：选文件、粘贴、拖进来，先上传再随消息发送
 *   chat.js           发消息、读流式回复、停止
 * 模块之间互相引用的只有函数，都在用户操作或启动之后才调用，所以循环引用没关系。
 */
import './layout.js';
import './browser.js';
import './messages.js';
import { setBusy } from './chat.js';
import { renderPicker } from './picker.js';
import { loadSettings, refresh } from './panel.js';
import { pollPull } from './models.js';
import { loadConversations } from './conversations.js';

setBusy(false);
renderPicker();
refresh();
setInterval(refresh, 5000);
loadSettings();
pollPull();
loadConversations();
