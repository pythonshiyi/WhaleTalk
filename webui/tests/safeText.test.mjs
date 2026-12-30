// 孤立代理项回归：JS slice 截断 emoji 会产生 '\ud83c'，随请求发给后端后
// json.loads 得到孤立代理，UTF-8 编码直接抛 UnicodeEncodeError → 生成中断。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { safeSlice, stripLoneSurrogates } from "../src/safeText.js";
import { buildMessageChain } from "../src/chatChain.js";

function loneSurrogateOffsets(s) {
  const out = [];
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff) {
      const d = s.charCodeAt(i + 1);
      if (!(d >= 0xdc00 && d <= 0xdfff)) out.push(i);
    } else if (c >= 0xdc00 && c <= 0xdfff) {
      const p = s.charCodeAt(i - 1);
      if (!(p >= 0xd800 && p <= 0xdbff)) out.push(i);
    }
  }
  return out;
}

describe("safeSlice 不劈开代理对", () => {
  const emoji = "😀"; // 2 个 UTF-16 码元

  it("切点落在高/低代理之间时回退一位", () => {
    const s = `ab${emoji}cd`;
    assert.equal(s.length, 6);
    const cut = safeSlice(s, 0, 3);
    assert.equal(cut, "ab");
    assert.deepEqual(loneSurrogateOffsets(cut), []);
  });

  it("start 落在代理对中间时前移，不产生半个 emoji", () => {
    const s = `ab${emoji}cd`;
    assert.equal(safeSlice(s, 3), "cd");
    assert.equal(safeSlice(s, 2, 4), emoji);
    assert.equal(safeSlice(s, 0, 4), `ab${emoji}`);
    assert.equal(safeSlice(s, 0, 6), s);
    assert.equal(safeSlice(s, -2), "cd");
    assert.equal(safeSlice(s, 0, -2), `ab${emoji}`);
  });

  it("负数/越界/空值安全", () => {
    assert.equal(safeSlice(null, 0, 10), "");
    assert.equal(safeSlice("abc", 5, 10), "");
    assert.equal(safeSlice("abc", 2, 1), "");
    assert.equal(safeSlice("abc", -10, 2), "ab");
    assert.equal(safeSlice("abc", 0, 100), "abc");
  });
});

describe("chatChain 工具结果截断不产生孤立代理", () => {
  it("4000 码元边界处是 emoji 时回退，不留下孤立高代理", () => {
    const result = "a".repeat(3999) + "😀" + "tail";
    const chain = buildMessageChain(
      [{ role: "assistant", text: "", tools: [{ tool: "t", args: {}, result }] }],
      { includeTools: true }
    );
    const toolMsg = chain.find((m) => m.role === "tool");
    assert.ok(toolMsg);
    assert.deepEqual(loneSurrogateOffsets(toolMsg.content), []);
    assert.equal(toolMsg.content.length, 3999);
    // 序列化后不应出现落单的 \ud83c 转义
    assert.ok(!/\\ud83c(?!\\ud)/i.test(JSON.stringify(toolMsg.content)));
  });
});

describe("stripLoneSurrogates", () => {
  it("替换孤立代理项，保留合法代理对", () => {
    const fixed = stripLoneSurrogates(`a\ud83cb\ud83c\udf00c`);
    assert.ok(fixed.includes("a\ufffdb"));
    assert.ok(fixed.includes("🌀"));
    assert.deepEqual(loneSurrogateOffsets(fixed), []);
  });
});
