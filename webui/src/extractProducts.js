// ── 产物路径提取（共享）──
// 从助手回复 / 工具结果 / 工具参数中提取产物绝对路径（Windows 盘符路径）。
// limit<=0 表示不限条数；默认给一个宽松上限，避免异常长文本失控。
const EXTS = [
  "md", "markdown", "txt", "json", "jsonl", "csv", "tsv",
  "xlsx", "xls", "docx", "doc", "pptx", "ppt", "pdf",
  "png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "ico",
  "html", "htm", "css", "js", "mjs", "ts", "jsx", "tsx", "vue",
  "zip", "rar", "7z", "tar", "gz",
  "py", "log", "yaml", "yml", "toml", "ini", "sql", "db", "sqlite",
  "wav", "mp3", "mp4", "srt", "whl", "exe",
].join("|");
// 前缀断言 `(?<![A-Za-z0-9])`：盘符必须是「独立的盘符」，前面不能紧跟字母数字。
// 否则 URL 里的 scheme 会被当成盘符——实测 `http://x/a.png` 曾提取出伪路径
// `p://x/a.png`、`https://cdn.example.com/img/photo.png` 提取出 `s://cdn...`，
// 污染「本会话产物」列表（回归测试 tests/extractProducts.test.mjs 锁定）。
const ABS_PATH_RE = new RegExp(
  `(?<![A-Za-z0-9])[A-Za-z]:[\\\\/][^\\s"“”“<>|,，；;]*?\\.(?:${EXTS})\\b`, "gi");

export default function extractProducts(text, limit = 200) {
  if (!text) return [];
  const found = [];
  const seen = new Set();
  for (const m of String(text).matchAll(ABS_PATH_RE)) {
    const raw = m[0].replace(/[),，;；。]+$/, "").trim();
    if (raw.length < 8 || seen.has(raw)) continue;
    seen.add(raw);
    found.push(raw);
    if (limit > 0 && found.length >= limit) break;
  }
  return found;
}

// 工具参数中视为产物来源的「路径类」键（与 ChatPage 的 PRODUCT_PATH_KEYS / 后端
// _SESSION_PRODUCT_ARG_KEYS 保持同一口径）。
export const PRODUCT_PATH_KEYS = ["path", "output", "file", "filename", "dst", "dest", "target", "dir", "out"];

// 只读工具：其参数里的路径几乎都是「输入」（read_file path / search dir 等），
// 不作为本回合产物来源。与 Message.jsx 历史口径一致。
const READONLY_TOOL_RE = /^(read_|list_|get_|search_|find_|query_|show_|environment_|usage_|self_report|capability_|knowledge_|recall_|clipboard_get|database_query|pdf_extract|pdf_visual_check|ocr_|image_understand|screen_|chart_read|net_diagnose|verify_|project_map|find_symbol|code_lookup|list_dir|list_processes)/;

/**
 * 汇总单个回合的产物路径：产出型工具的「结果 + 参数(路径键/code)」+ 正文。
 *
 * 背景：图片/视频/音频/文档大多由 run_python 脚本生成——产物绝对路径只写在
 * args.code 里，工具的 result 只有「执行成功」，正文也未必重复路径。此前 Message.jsx
 * 只扫 result + 正文（为避免误收 read_file 的输入路径而一刀切排除 args），
 * 结果这些产物全部漏掉，只剩 write_file/edit_file 这类在 result 里回显路径的 .py。
 * 这里只对「产出型工具」扫 args，既补回产物，又不把只读工具的输入误当产物。
 */
export function extractTurnArtifacts(tools, text, limit = 12) {
  const parts = [];
  for (const t of tools || []) {
    if (!t || (t.tool && READONLY_TOOL_RE.test(t.tool))) continue;
    if (t.result != null) parts.push(String(t.result));
    const a = t.args;
    if (a && typeof a === "object") {
      for (const k of PRODUCT_PATH_KEYS) {
        if (a[k]) parts.push(String(a[k]));
      }
      if (Array.isArray(a.paths)) parts.push(a.paths.join("\n"));
      // run_python / write_code_project 等：产物路径写在脚本代码里
      if (typeof a.code === "string") parts.push(a.code);
    }
  }
  if (text) parts.push(String(text));
  return extractProducts(parts.join("\n"), limit);
}
