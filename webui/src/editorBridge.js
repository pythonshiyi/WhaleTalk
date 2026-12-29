/* 编辑器插件 ⇄ 鲸语主对话 的前端桥接状态（跨 iframe / ChatPage / App 共享）
 *
 * 数据流：
 *   1) 编辑器插件 UI → window.whale.call("editor.send_to_chat", {...})
 *      → PluginAppFrame 派发 window CustomEvent "whaletalk:editor-to-chat"
 *      → App 调 setEditorTarget(...) + openChatTab() + sendChatFromEditor(message)
 *      → ChatPage 在真实会话里发送这条消息；
 *   2) 主对话某条回复点「插入到编辑器」→ ChatPage 调 wechat_pub save_article
 *      → 派发 "whaletalk:editor-insert" → App 切到插件标签并派发
 *        "whaletalk:plugin-command"（iframe 未挂载时先 queuePluginCommand，挂载后由
 *        PluginAppFrame postInit 补发 article_updated）。
 */
const targetListeners = new Set();
let editorTarget = null;
let chatSender = null;
const pendingCommands = new Map();

export function getEditorTarget() {
  return editorTarget;
}

export function setEditorTarget(next) {
  editorTarget = next && next.articleId
    ? {
        pluginId: String(next.pluginId || "wechat_pub"),
        articleId: String(next.articleId),
        title: String(next.title || ""),
      }
    : null;
  targetListeners.forEach((fn) => {
    try { fn(editorTarget); } catch { /* ignore */ }
  });
}

export function subscribeEditorTarget(fn) {
  targetListeners.add(fn);
  return () => targetListeners.delete(fn);
}

export function registerChatSender(fn) {
  chatSender = fn;
  return () => { if (chatSender === fn) chatSender = null; };
}

export function sendChatFromEditor(text, opts = {}) {
  if (typeof chatSender !== "function") return false;
  try { return !!chatSender(String(text || ""), opts || {}); } catch { return false; }
}

export function queuePluginCommand(pluginId, command, payload) {
  const key = String(pluginId || "");
  if (!key) return;
  const arr = pendingCommands.get(key) || [];
  arr.push({ command: String(command || ""), payload: payload || {} });
  pendingCommands.set(key, arr);
}

export function takePendingPluginCommands(pluginId) {
  const key = String(pluginId || "");
  const arr = pendingCommands.get(key) || [];
  pendingCommands.delete(key);
  return arr;
}
