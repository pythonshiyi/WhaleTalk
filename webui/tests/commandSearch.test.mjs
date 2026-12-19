// 命令面板检索纯函数回归 + 命令面板 3.0 结构守门
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { fuzzyScore, matchScore, splitHighlight, normalizeText } from "../src/commandSearch.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("commandSearch 模糊检索", () => {
  it("直接子串得分高于子序列，未命中为 0", () => {
    assert.ok(fuzzyScore("新建对话", "新建") > 0);
    assert.ok(fuzzyScore("新建对话", "xinjian") === 0, "纯中文标题不应被无别名的拼音命中");
    assert.ok(fuzzyScore("New Chat", "chat") > 0);
    assert.ok(fuzzyScore("New Chat", "chat") > fuzzyScore("New Chat", "nwt"));
    assert.equal(fuzzyScore("New Chat", "zzz"), 0);
    assert.equal(fuzzyScore("", "x"), 0);
    assert.equal(normalizeText("  A   B "), "a b");
  });

  it("支持拼音/别名字段匹配（matchScore）", () => {
    const it = { title: "切换主题", sub: "在 星穹黑 / 极地白 之间切换", py: "qiehuan zhuti shense qianse" };
    assert.ok(matchScore([it.title, it.sub, it.py], "zhuti") > 0);
    assert.ok(matchScore([it.title, it.sub, it.py], "qhzt") > 0);
    assert.equal(matchScore([it.title, it.sub, it.py], "buzhun"), 0);
  });

  it("splitHighlight 拆分直接命中与子序列命中片段", () => {
    const a = splitHighlight("新建对话", "对话");
    assert.deepEqual(a.map((x) => x.text).join(""), "新建对话");
    assert.ok(a.some((x) => x.hit && x.text === "对话"));
    const b = splitHighlight("New Chat", "nwt");
    assert.ok(b.filter((x) => x.hit).length >= 3);
    assert.equal(b.map((x) => x.text).join(""), "New Chat");
    assert.deepEqual(splitHighlight("abc", "zzz"), [{ text: "abc", hit: false }]);
    assert.deepEqual(splitHighlight("abc", ""), [{ text: "abc", hit: false }]);
  });
});

describe("命令面板 3.0 结构与动作", () => {
  const cp = read("components/CommandPalette.jsx");
  const app = read("App.jsx");
  const chat = read("components/ChatPage.jsx");
  it("包含最近使用 / 快捷动作 / 拼音模糊 / 高亮 / 焦点陷阱", () => {
    for (const kw of ["loadRecent", "saveRecent", "快捷动作", "新建对话", "切换主题", "useFocusTrap", "splitHighlight", "isComposing", "aria-activedescendant", "role=\"option\""]) {
      assert.ok(cp.includes(kw), `CommandPalette 缺少 ${kw}`);
    }
    assert.ok(cp.includes("py:"));
  });
  it("App / ChatPage 支持新对话与主题切换动作", () => {
    assert.ok(app.includes('dest.newChat') && app.includes('"__new__"'));
    assert.ok(app.includes('dest.theme === "__toggle__"'));
    assert.ok(chat.includes('openSessionId === "__new__"'));
  });
});
