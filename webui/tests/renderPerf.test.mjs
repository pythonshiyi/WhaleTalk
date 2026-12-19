// 渲染性能回归：
// 1) Markdown 解析缓存（块级 / 行内 / 高亮 / 公式）在相同输入下返回缓存引用
// 2) 长会话滚动与流式刷新：被动滚动监听、子组件 memo 跳过重渲染
// 3) 页面切换过渡（View Transitions）与懒加载页面空闲预取
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { parseMarkdown } from "../src/mdParser.js";
import { parseInline } from "../src/mdInline.js";
import { highlight } from "../src/mdHighlight.js";
import { parseMath } from "../src/mdMath.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("Markdown 解析缓存", () => {
  it("parseMarkdown 相同文本命中缓存并返回同一引用", () => {
    const md = "## 标题\n\n- 列表 A\n- 列表 B\n\n```js\nconst x = 1;\n```\n";
    const a = parseMarkdown(md);
    const b = parseMarkdown(md);
    assert.equal(a, b);
    assert.notEqual(parseMarkdown(md + "\n补充"), a);
    assert.ok(a.blocks.length >= 3);
  });

  it("parseInline 相同片段复用同一 token 数组（含嵌套）", () => {
    const text = "前 **粗体*斜体*** `code` [链接](https://example.com) 后";
    const a = parseInline(text);
    const b = parseInline(text);
    assert.equal(a, b);
    assert.ok(a.some((t) => t.t === "b"));
    // 不同文本不会误命中
    assert.notEqual(parseInline(text + "!"), a);
  });

  it("highlight / parseMath 结果正确且缓存稳定", () => {
    const code = "const a = 1; // note";
    const h1 = highlight(code, "js");
    const h2 = highlight(code, "js");
    assert.equal(h1, h2);
    assert.ok(h1.includes('class="hl-kw"'));
    const m1 = parseMath("x^2 + \\frac{a}{b}");
    const m2 = parseMath("x^2 + \\frac{a}{b}");
    assert.equal(m1, m2);
    assert.ok(Array.isArray(m1));
  });

  it("解析器源文件包含有界缓存（防止无界增长）", () => {
    assert.ok(read("mdParser.js").includes("PARSE_CACHE_MAX"));
    assert.ok(read("mdInline.js").includes("INLINE_CACHE_MAX"));
    assert.ok(read("mdInline.js").includes("RE_BY_DEPTH"));
    assert.ok(read("mdHighlight.js").includes("HL_CACHE_MAX"));
    assert.ok(read("mdMath.js").includes("MATH_CACHE_MAX"));
  });
});

describe("流式渲染与长会话滚动优化", () => {
  const md = read("components/Markdown.jsx");
  const chat = read("components/ChatPage.jsx");
  const composer = read("components/Composer.jsx");
  const sess = read("components/SessionList.jsx");

  it("Markdown 组件记忆化：复用已渲染元素树与代码块", () => {
    assert.ok(md.includes("const rendered = useMemo"));
    assert.ok(md.includes("export default React.memo(Markdown"));
    assert.ok(md.includes("React.memo(CodeBlockImpl)"));
  });

  it("滚动监听为原生 passive + rAF，不再挂 React onScroll", () => {
    assert.ok(chat.includes('addEventListener("scroll", onScroll, { passive: true })'));
    assert.ok(!chat.includes("onScroll={onScrollThrottled}"));
    assert.ok(!chat.includes("onScrollThrottled"));
  });

  it("流式刷新时 SessionList / Composer 通过稳定回调 + memo 跳过重渲染", () => {
    assert.ok(chat.includes("composerOnSend"));
    assert.ok(chat.includes("onSend={composerOnSend}"));
    assert.ok(chat.includes("slStable"));
    assert.ok(chat.includes("onPick={slStable.onPick}"));
    assert.ok(composer.includes("export default React.memo(ComposerInner)"));
    assert.ok(sess.includes("export default React.memo(SessionListInner)"));
  });

  it("renderStart 只在跨窗口边界时更新状态", () => {
    assert.ok(chat.includes("renderStartRef"));
    assert.ok(chat.includes("if (changed) {"));
  });
});

describe("页面切换过渡（View Transitions）", () => {
  const app = read("App.jsx");
  const css = read("app.css");
  it("App 使用 startViewTransition + flushSync，并支持减少动效/降级", () => {
    assert.ok(app.includes('import { flushSync } from "react-dom"'));
    assert.ok(app.includes("document.startViewTransition"));
    assert.ok(app.includes("prefers-reduced-motion: reduce"));
    assert.ok(app.includes("runPageChange"));
    assert.ok(app.includes("onPage={goPage}"));
    assert.ok(!/setPage\("/.test(app.replace(/setPage\(next\)/g, "")), "页面切换应统一走 runPageChange");
  });
  it("懒加载页面空闲预取", () => {
    assert.ok(app.includes("requestIdleCallback"));
    assert.ok(app.includes('import("./components/Pages.jsx")'));
    assert.ok(app.includes('import("./components/CreatePage.jsx")'));
  });
  it("CSS 定义页面过渡伪元素动画并兼容减少动效", () => {
    assert.ok(css.includes("view-transition-name: app-page"));
    assert.ok(css.includes("::view-transition-old(app-page)"));
    assert.ok(css.includes("::view-transition-new(app-page)"));
    assert.ok(css.includes("@keyframes vtPageIn"));
    assert.ok(css.includes("@keyframes vtPageOut"));
  });
});
