// 选区优先复制/引用回归：选中一段文字后复制，不应退化为整条消息/整段代码。
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  normalizeSelectedText, pickCopyText, selectionTouchesRoot, resolveCopyText,
} from "../src/selectionText.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => fs.readFileSync(path.join(ROOT, p), "utf8");

test("normalizeSelectedText：保留内部换行/缩进，去掉尾部空行，纯空白视为未选中", () => {
  assert.equal(normalizeSelectedText("  第一行\n  第二行\n\n"), "  第一行\n  第二行");
  assert.equal(normalizeSelectedText("a\r\nb"), "a\nb");
  assert.equal(normalizeSelectedText("   \n\t"), "");
  assert.equal(normalizeSelectedText(null), "");
});

test("pickCopyText：有选区用选区，没有才回退完整文本", () => {
  assert.equal(pickCopyText("选中的段落", "完整消息\n第二段"), "选中的段落");
  assert.equal(pickCopyText("  \n", "完整消息"), "完整消息");
  assert.equal(pickCopyText("", ""), "");
});

test("selectionTouchesRoot：节点内 / 跨节点覆盖 / 其它消息的选区", () => {
  const textNode = { id: "text" };
  const root = { id: "msg1", contains: (n) => n === textNode || n === root };
  const otherRoot = { id: "msg2", contains: (n) => n === otherRoot };
  const makeSel = (text, range) => ({
    rangeCount: 1,
    getRangeAt: () => range,
    toString: () => text,
  });
  // 选区完全在目标消息内
  assert.equal(selectionTouchesRoot(makeSel("选中", {
    startContainer: textNode, endContainer: textNode,
    intersectsNode: (r) => r === root,
  }), root), true);
  // 选区跨越目标消息（intersectsNode 命中也应视为选中）
  assert.equal(selectionTouchesRoot(makeSel("跨消息", {
    startContainer: {}, endContainer: {},
    intersectsNode: (r) => r === root,
  }), root), true);
  // 选区在别的消息里
  assert.equal(selectionTouchesRoot(makeSel("别处", {
    startContainer: {}, endContainer: {},
    intersectsNode: (r) => r === otherRoot,
  }), root), false);
  // 空选区
  assert.equal(selectionTouchesRoot(makeSel("  \n", {
    startContainer: textNode, endContainer: textNode,
    intersectsNode: () => true,
  }), root), false);
});

test("resolveCopyText：mousedown 捕获的选区优先于当前 DOM 选区与完整文本", () => {
  assert.equal(resolveCopyText(null, "捕获的选区", "完整消息"), "捕获的选区");
  assert.equal(resolveCopyText(null, "", "完整消息"), "完整消息");
});

test("关键接线：消息复制/引用、右键菜单、代码块与步骤复制均接入选区优先", () => {
  const msg = read("src/components/Message.jsx");
  assert.ok(msg.includes("captureSelectionOnMouseDown(rootRef, selRef)"));
  assert.ok(msg.includes("resolveCopyText(rootRef.current, selRef.current"));
  assert.ok(msg.includes("if (onQuote) onQuote(selected)"));
  assert.ok(msg.includes("captureSelectionOnMouseDown(stepRef, selRef)"));
  const chat = read("src/components/ChatPage.jsx");
  assert.ok(chat.includes("getSelectedText(wrap)"));
  assert.ok(chat.includes('label: selected ? "复制选中内容" : "复制"'));
  assert.ok(chat.includes('label: "复制整条消息"'));
  assert.ok(chat.includes("onQuoteMsg(gi, selected)"));
  assert.ok(chat.includes("const onQuoteMsg = (idx, selected) =>"));
  const md = read("src/components/Markdown.jsx");
  assert.ok(md.includes("captureSelectionOnMouseDown(preRef, selRef)"));
  assert.ok(md.includes("resolveCopyText(preRef.current, selRef.current, code)"));
});
