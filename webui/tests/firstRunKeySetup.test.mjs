// 首次启动 API Key 向导回归门禁：
// 1. 组件安装完成后进入 Key 步骤（不直接 finish 跳过）；
// 2. Key 步骤提供申请链接、密码输入、真实连通验证（验证通过才继续）、稍后配置跳过；
// 3. 验证成功后进入就绪步骤，示例可带入输入框；
// 4. 未配置 Key 时：辅助面板有可点击 CTA、会话页发送前拦截引导、设置页可定位聚焦输入框。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("首次启动 API Key 向导", () => {
  const first = read("components/FirstRunPage.jsx");
  const apiJs = read("api.js");
  const app = read("App.jsx");
  const aux = read("components/AuxPanel.jsx");
  const chat = read("components/ChatPage.jsx");
  const settings = read("components/SettingsPage.jsx");
  const css = read("app.css");

  it("安装成功后进入 Key 步骤，不再直接完成跳过 Key", () => {
    assert.ok(/setStep\("key"\)/.test(first), "安装成功应进入 key 步骤");
    assert.ok(!/finish\(\); \/\/ 全部成功/.test(first), "安装成功不得绕过 Key 步骤直接 finish");
  });

  it("Key 步骤提供申请链接、密文输入、验证与跳过", () => {
    assert.ok(first.includes("https://platform.deepseek.com"), "应给出申请 Key 的入口");
    assert.ok(first.includes('type={showKey ? "text" : "password"}'), "输入框默认密文且可切换显示");
    assert.ok(first.includes("api.testLlm("), "应走连通验证接口");
    assert.ok(first.includes("验证并继续"), "主按钮文案");
    assert.ok(first.includes("稍后配置，先进入"), "应允许跳过");
    assert.ok(first.includes("DPAPI"), "应说明本机加密保存");
  });

  it("验证通过才进入就绪步骤并展示示例", () => {
    assert.ok(/if \(r && r\.ok\)/.test(first), "只有 ok 才进入下一步");
    assert.ok(first.includes('setStep("ready")'));
    assert.ok(first.includes("READY_SAMPLES"), "就绪步骤应有示例任务");
    assert.ok(/setKeyErr\(/.test(first), "失败应展示可操作错误");
  });

  it("api.js 提供 testLlm，并给足真实请求超时", () => {
    assert.ok(apiJs.includes("export async function testLlm("));
    assert.ok(apiJs.includes("/v1/config/test_llm"));
    assert.ok(/AbortSignal\.timeout\(30000\)/.test(apiJs), "探测请求需 30s 超时");
  });

  it("首启完成可把示例带入输入框；会话页「去设置」可带目标字段", () => {
    assert.ok(/onDone=\{\(prompt\) =>/.test(app), "App 应接收向导示例");
    assert.ok(app.includes("setApplyPrompt(prompt.trim())"), "示例应带入会话输入框");
    assert.ok(app.includes("const goSettings = React.useCallback((opts) =>"), "统一去设置入口");
    assert.ok(app.includes("focusField={settingsFocus}"), "聚焦字段应传给设置页");
  });

  it("未配置 Key 有可点击 CTA，且发送前拦截引导", () => {
    assert.ok(aux.includes("px-key-banner"), "辅助面板应有醒目横幅而非静态 chip");
    assert.ok(aux.includes('onGoSettings({ tab: "model", focusField: "api_key" })'));
    assert.ok(chat.includes("onGoSettings={onGoSettings}"), "AuxPanel 需要拿到去设置回调");
    assert.ok(chat.includes("hasKey === false"), "发送前应判断未配置 Key");
    assert.ok(chat.includes("尚未配置 API Key"), "应有明确的引导文案");
  });

  it("设置页 API Key 输入框可被定位聚焦（简单/高级模式均支持）", () => {
    const hits = settings.match(/data-settings-field="api_key"/g) || [];
    assert.ok(hits.length >= 2, "简单/高级模式的 API Key 输入框都应可定位");
    assert.ok(settings.includes('document.querySelector(`[data-settings-field="${field}"]`)'));
    assert.ok(settings.includes("set-focus-attn"), "定位后应短暂高亮");
    assert.ok(css.includes(".px-key-banner"));
    assert.ok(css.includes(".set-focus-attn"));
  });
});
