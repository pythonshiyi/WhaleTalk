// 会话内搜索（Ctrl+F）纯函数：从消息提取可检索文本 / 返回命中消息下标列表。
// 无 DOM 依赖，可被 node:test 直接导入。

export function messageSearchText(m) {
  if (!m || typeof m !== "object") return "";
  const parts = [];
  if (m.text) parts.push(String(m.text));
  if (m.think) parts.push(String(m.think));
  if (Array.isArray(m.tools)) {
    for (const t of m.tools) {
      if (!t) continue;
      if (t.tool) parts.push(String(t.tool));
      if (t.result) parts.push(String(t.result));
      if (t.args) {
        try { parts.push(typeof t.args === "string" ? t.args : JSON.stringify(t.args)); } catch { /* ignore */ }
      }
    }
  }
  if (Array.isArray(m.plan)) {
    for (const s of m.plan) if (s && s.name) parts.push(String(s.name));
  }
  return parts.join("\n");
}

/** 返回命中的消息下标（升序）；query 为空返回 []。忽略大小写，按子串匹配。 */
export function findMessageMatches(msgs, query) {
  const q = String(query || "").trim().toLowerCase();
  if (!q || !Array.isArray(msgs)) return [];
  const out = [];
  msgs.forEach((m, i) => {
    if (messageSearchText(m).toLowerCase().includes(q)) out.push(i);
  });
  return out;
}

/** 当前匹配在命中列表中的下一个/上一个位置（循环）。 */
export function stepMatch(matches, current, dir = 1) {
  if (!Array.isArray(matches) || !matches.length) return -1;
  const idx = matches.indexOf(current);
  if (idx < 0) return dir >= 0 ? matches[0] : matches[matches.length - 1];
  const next = (idx + (dir >= 0 ? 1 : -1) + matches.length) % matches.length;
  return matches[next];
}
