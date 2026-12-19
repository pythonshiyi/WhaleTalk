// 视觉与动效升级回归守卫（v3.30）：防止后续改动意外抹掉关键 UI 增强。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("UI 视觉与动效升级", () => {
  const css = read("app.css");
  const chat = read("components/ChatPage.jsx");
  const msg = read("components/Message.jsx");

  it("空态：轨道鲸鱼 + 极光 + 引导徽标 + 图标 chips", () => {
    assert.ok(chat.includes("empty-kicker"));
    assert.ok(chat.includes("sc-icon"));
    assert.ok(chat.includes('"--i": i'));
    const base = css.indexOf("v3.30 视觉与动效升级");
    assert.ok(base > 0, "缺少 UI 升级样式段");
    const seg = css.slice(base);
    for (const k of [".empty-whale::before", "orbSpin", "emptyAura", "chipRise", ".empty-kicker", ".sc-icon"]) {
      assert.ok(seg.includes(k), `缺少空态动效样式 ${k}`);
    }
  });

  it("消息：流式呼吸（msg-streaming 顶边扫光）与卡片化", () => {
    assert.ok(msg.includes('msg.streaming ? " msg-streaming"'));
    const seg = css.slice(css.indexOf("v3.30 视觉与动效升级"));
    for (const k of ["streamTopLine", ".msg-streaming", "msgEnter", ".msg-assistant > .msg-body"]) {
      assert.ok(seg.includes(k), `缺少消息动效样式 ${k}`);
    }
  });

  it("侧栏 / 会话列表 / 输入区 / 状态栏具备微交互与主题自适应 token", () => {
    const seg = css.slice(css.indexOf("v3.30 视觉与动效升级"));
    assert.ok(seg.includes(".sb-logo:hover"));
    assert.ok(seg.includes(".sl-item-on::before"));
    assert.ok(seg.includes(".sl-new-btn:hover"));
    assert.ok(seg.includes(".composer:focus-within"));
    assert.ok(seg.includes(".st-activity"));
    assert.ok(!/v3\.30[^]*?rgba\(14,\s*165,\s*233/.test(seg), "样式段应使用主题变量而非硬编码品牌色");
  });

  it("尊重减少动效偏好", () => {
    const seg = css.slice(css.indexOf("v3.30 视觉与动效升级"));
    assert.ok(seg.includes("@media (prefers-reduced-motion: reduce)"));
    assert.ok(seg.includes("animation: none !important"));
  });
});
