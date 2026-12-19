// 前端渲染性能基准（Node，纯 JS 无浏览器依赖）
// 覆盖：Markdown 全量 vs 流式增量解析、行内解析缓存、语法高亮缓存、chatStore 更新。
// 用法：npm run perf （或 node perf/bench.mjs）
import { performance } from "node:perf_hooks";
import { parseMarkdown, createStreamingMarkdownParser } from "../src/mdParser.js";
import { parseInline } from "../src/mdInline.js";
import { highlight } from "../src/mdHighlight.js";
import { createChatStore } from "../src/chatStore.js";

const now = () => performance.now();
const time = (fn) => { const t0 = now(); const r = fn(); return [now() - t0, r]; };
const fmt = (ms) => `${Math.round(ms * 100) / 100}ms`;

// 构造长文档（模拟长回答：标题+段落+列表+代码块+表格）
function makeDoc(sections = 90) {
  const parts = [];
  for (let i = 1; i <= sections; i++) {
    parts.push(`## 第 ${i} 节 · 模块说明`);
    parts.push("");
    parts.push(`这是第 ${i} 段说明，包含 **加粗**、*斜体*、\`inline_${i}\` 与 [链接](https://example.com/${i})，用于验证流式解析性能。`);
    parts.push("");
    parts.push(`- 要点 A-${i}：保持接口兼容`);
    parts.push(`- 要点 B-${i}：补充回归测试`);
    parts.push("");
    parts.push("```js");
    parts.push(`export function section${i}(x) {`);
    parts.push(`  return x + ${i} * 2; // cache`);
    parts.push("}");
    parts.push("```");
    parts.push("");
  }
  return parts.join("\n");
}

const results = [];
function record(name, ms, budgetMs, detail = "") {
  const ok = budgetMs == null ? true : ms <= budgetMs;
  results.push({ name, ms, budgetMs, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name.padEnd(34)} ${fmt(ms).padStart(9)}  ${budgetMs != null ? `< ${budgetMs}ms  ` : ""}${detail}`);
}

const doc = makeDoc(60);
console.log(`基准文档：${doc.length} 字符`);

// 1) 全量解析单次
{
  const [ms, out] = time(() => parseMarkdown(doc));
  record("parseMarkdown 全量（单次）", ms, 120, `blocks=${out.blocks.length}`);
}

// 2) 流式：全量重解析 vs 增量解析
const chunks = [];
for (let i = 0; i < doc.length; i += 48) chunks.push(doc.slice(i, i + 48));
let naiveTotal = 0, incTotal = 0;
{
  const [ms] = time(() => { let text = ""; for (const c of chunks) { text += c; parseMarkdown(text); } });
  naiveTotal = ms;
  record(`流式全量重解析（${chunks.length} 帧）`, ms, null);
}
{
  const parser = createStreamingMarkdownParser();
  const [ms, last] = time(() => { let text = "", out = null; for (const c of chunks) { text += c; out = parser.parse(text); } return out; });
  incTotal = ms;
  record(`流式增量解析（${chunks.length} 帧）`, ms, null);
  const same = JSON.stringify(last.blocks) === JSON.stringify(parseMarkdown(doc).blocks);
  record("增量解析结果与全量一致", 0, null, same ? "一致" : "不一致");
  if (!same) results[results.length - 1].ok = false;
  record("增量加速比（全量/增量）", 0, null, `×${(naiveTotal / Math.max(incTotal, 0.01)).toFixed(2)}`);
  if (!(incTotal < naiveTotal)) results[results.length - 1].ok = false;
}

// 3) parseInline 缓存（重复同一批行内片段）
{
  const line = "前 **粗体*斜体*** `code` [链接](https://example.com) ~~删除~~ ==高亮== $x^2$";
  for (let i = 0; i < 50; i++) parseInline(line); // 预热
  const [ms] = time(() => { for (let i = 0; i < 2000; i++) parseInline(line); });
  record("parseInline 缓存命中（2000 次）", ms, 80);
}

// 4) highlight 缓存
{
  const code = "export function compute(a, b) { // note\n  const s = `v=${a + b}`;\n  return s.length > 2 ? s : 'x';\n}";
  highlight(code, "js");
  const [ms] = time(() => { for (let i = 0; i < 1000; i++) highlight(code, "js"); });
  record("highlight 缓存命中（1000 次）", ms, 40);
}

// 5) chatStore 流式更新
{
  const store = createChatStore();
  let notified = 0;
  const off = store.subscribe(() => { notified += 1; });
  const [ms] = time(() => {
    store.setMsgs([{ role: "assistant", text: "", streaming: true }]);
    for (let i = 0; i < 2000; i++) {
      store.setMsgs((list) => {
        const last = list[list.length - 1];
        return [...list.slice(0, -1), { ...last, text: last.text + "x" }];
      });
    }
  });
  off();
  record("chatStore 2000 次增量更新", ms, 120, `notify=${notified}`);
  if (notified !== 2001) { results[results.length - 1].ok = false; }
}

const failed = results.filter((r) => !r.ok);
console.log(`\n${failed.length ? "FAILED" : "ALL PASS"}：${results.length - failed.length}/${results.length}`);
process.exit(failed.length ? 1 : 0);
