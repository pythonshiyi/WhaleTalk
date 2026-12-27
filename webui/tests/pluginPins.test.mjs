// 插件底座：固定常用插件到左侧栏（位于插件中心下方），支持固定/取消固定。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(__dirname, "../src");
const read = (rel) => fs.readFileSync(path.join(SRC, rel), "utf8");

describe("左侧栏固定插件", () => {
  const sidebar = read("components/Sidebar.jsx");
  const app = read("App.jsx");
  const plugins = read("components/PluginsPage.jsx");
  const css = read("app.css");

  it("App 加载插件列表并把已固定且可用的插件传给侧栏", () => {
    for (const kw of ["installedPlugins", "getPlugins", "togglePinnedPlugin", "pinnedPlugins", "pinned_at",
      'action: target ? "pin" : "unpin"', "onOpenPlugin={openPluginApp}", "onTogglePin={togglePinnedPlugin}"]) {
      assert.ok(app.includes(kw), `App.jsx 应包含 ${kw}`);
    }
    assert.ok(/p\.pinned\s*&&\s*p\.enabled\s*&&\s*p\.valid\s*&&\s*p\.ui\s*&&\s*p\.ui\.url/.test(app),
      "只有已固定/已启用/有效/有界面的插件才显示在侧栏");
  });

  it("Sidebar 在插件中心下方渲染固定插件，并提供取消固定按钮与打开回调", () => {
    for (const kw of ["pinnedPlugins", "activePluginId", "onOpenPlugin", "onUnpinPlugin",
      "sb-pin-item", "sb-pin-unpin", "sb-item-plugin", "取消固定"]) {
      assert.ok(sidebar.includes(kw), `Sidebar.jsx 应包含 ${kw}`);
    }
    const navPlugins = sidebar.indexOf('{ id: "plugins"');
    const pinRender = sidebar.indexOf("pinnedPlugins.map");
    assert.ok(navPlugins > 0 && pinRender > navPlugins && sidebar.includes('if (n.id !== "plugins")'),
      "固定插件应在渲染插件中心这一项之后插入（即插件中心下方）");
    assert.ok(sidebar.includes("fallback=\"puzzle\""), "插件图标无效时回退到 puzzle");
  });

  it("插件中心提供固定到侧栏 / 取消固定按钮", () => {
    for (const kw of ["onTogglePin", "固定到侧栏", "取消固定", 'Icon name="pin"', "togglePin"]) {
      assert.ok(plugins.includes(kw), `PluginsPage.jsx 应包含 ${kw}`);
    }
  });

  it("侧栏固定项样式（hover 显示取消固定；折叠时隐藏按钮）", () => {
    for (const kw of [".sb-pin-item", ".sb-pin-unpin", ".sidebar-collapsed .sb-pin-unpin"]) {
      assert.ok(css.includes(kw), `app.css 应包含 ${kw}`);
    }
  });
});
