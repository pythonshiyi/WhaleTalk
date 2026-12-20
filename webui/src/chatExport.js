// 会话 / 单条消息导出为 Markdown（纯函数 + 浏览器下载壳）。纯函数可在 node:test 中验证。
import { unwrapLongText } from "./longTextUtil.js";

function stripLongText(s) {
  try { return unwrapLongText(String(s || "")); } catch { return String(s || ""); }
}

export function messageToMarkdown(msg) {
  if (!msg || typeof msg !== "object") return "";
  const role = msg.role === "user" ? "用户" : msg.role === "assistant" ? "助手" : (msg.role || "消息");
  const out = [`### ${role}${msg.time ? ` · ${msg.time}` : ""}`, ""];
  const text = stripLongText(msg.text || "");
  if (text) out.push(text, "");
  if (msg.think) {
    out.push("<details><summary>思考过程</summary>", "", stripLongText(msg.think), "", "</details>", "");
  }
  if (Array.isArray(msg.tools) && msg.tools.length) {
    out.push("**工具调用**", "");
    for (const t of msg.tools) {
      if (!t) continue;
      out.push(`- \`${t.tool || "?"}\`${t.status ? ` (${t.status})` : ""}${t.duration ? ` · ${t.duration}` : ""}`);
    }
    out.push("");
  }
  return out.join("\n").trim() + "\n";
}

export function sessionToMarkdown(msgs, title = "会话记录") {
  const head = [`# ${title || "会话记录"}`, "", `> 导出时间：${new Date().toLocaleString()}`, ""];
  const body = (msgs || []).filter((m) => m && !m.local && (m.text || m.think || (m.tools && m.tools.length)))
    .map(messageToMarkdown);
  return head.join("\n") + "\n" + body.join("\n---\n\n");
}

export function safeFileName(name, ext = ".md") {
  const base = String(name || "whaletalk").replace(/[\\/:*?"<>|\r\n]+/g, "_").trim().slice(0, 60) || "whaletalk";
  return base.endsWith(ext) ? base : base + ext;
}

/** 浏览器下载（SSR/测试环境无 document 时不做任何事） */
export function downloadText(filename, text, mime = "text/markdown;charset=utf-8") {
  if (typeof document === "undefined" || typeof Blob === "undefined") return false;
  try {
    const blob = new Blob([text], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => { try { URL.revokeObjectURL(url); } catch { /* ignore */ } }, 500);
    return true;
  } catch {
    return false;
  }
}
