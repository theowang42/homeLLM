/* 几个模块共用的状态。放在一个对象里，谁都能改（模块导出的变量别的模块不能重新赋值）。
 * 只有一个模块用的状态留在那个模块里。 */
export const state = {
  cur: null, // 打开着的对话 id；null 是首页
  models: [], // oMLX 报告的所有模型（/api/status 每 5 秒更新）
  model: '', // 输入框下方选中的模型
  omlxUp: true, // oMLX 是否在运行
  busy: false, // 正在生成回复
  editFrom: null // 正在编辑的那条消息的 id；发送时先删掉它和它之后的
};
