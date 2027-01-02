// 插件中心重设计回归（v3.37）：卡片网格 + 搜索筛选 + 右侧详情抽屉。
// 目标：插件一多也能快速定位；名称与操作分区，避免「名称在左、一排按钮在右」难辨认。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("插件中心重设计", () => {
  const page = read("components/PluginsPage.jsx");
  const css = read("app.css");
  const seg = css.slice(css.indexOf("v3.37 插件中心重设计"));

  it("卡片网格：图标 + 醒目名称 + 状态，卡片只保留主操作", () => {
    for (const kw of ["plug-shell", "plug-grid", "plug-card", "plug-card-body", "plug-icon", "plug-card-name",
      "plug-status", "plug-card-desc", "plug-card-tags", "plug-card-foot", "打开界面"]) {
      assert.ok(page.includes(kw), `PluginsPage 应包含 ${kw}`);
    }
    assert.ok(seg.includes(".plug-grid") && seg.includes(".plug-card-name") && seg.includes(".plug-card-foot"),
      "app.css 应提供插件卡片网格样式");
    assert.ok(page.includes("createPortal"), "详情抽屉应渲染到 body，避免被页面滚动容器裁剪");
  });

  it("查找：搜索框、状态筛选、排序、固定优先", () => {
    for (const kw of ["plug-search", "plug-filterbar", "plug-filter", "matchesFilter", "comparePlugins",
      "pluginHaystack", "已固定", "可更新", "全部", "有界面", "运行中", "已停用", "异常", "清除搜索与筛选"]) {
      assert.ok(page.includes(kw), `PluginsPage 应包含 ${kw}`);
    }
    assert.ok(page.includes("const pinCmp = Number(!!b.pinned) - Number(!!a.pinned)"), "默认排序应把已固定插件置顶");
    assert.ok(page.includes('e.key !== "/"'), "应支持按 / 聚焦搜索框");
  });

  it("详情抽屉：概览 / 调用 / 配置 / 日志页签，动作不丢失", () => {
    for (const kw of ["plug-drawer", "plug-drawer-mask", "plug-tabs", "plug-tab", "概览", "调用", "配置", "日志",
      '"check_updates"', '"pin"', '"unpin"', '"cancel_job"', '"resume_job"', '"config"']) {
      assert.ok(page.includes(kw), `PluginsPage 应包含 ${kw}`);
    }
    assert.ok(seg.includes(".plug-drawer") && seg.includes(".plug-tabs") && seg.includes(".plug-schema-row"),
      "app.css 应提供详情抽屉样式");
  });

  it("空状态与响应式：无插件引导 / 无结果提示 / 窄屏单列 / 减少动效", () => {
    assert.ok(page.includes("还没有安装插件") && page.includes("没有找到匹配的插件"));
    assert.ok(page.includes("plug-drop-mask") && page.includes("松开以安装插件"), "应支持拖拽 .wtp 安装");
    for (const kw of ["@media (max-width: 860px)", "@media (max-width: 560px)", "@media (prefers-reduced-motion: reduce)", ".plug-empty", ".plug-skel"]) {
      assert.ok(seg.includes(kw), `app.css 应包含 ${kw}`);
    }
    assert.ok(!/rgba\(14,\s*165,\s*233/.test(seg), "新样式应使用主题变量，不硬编码品牌色");
  });
});
