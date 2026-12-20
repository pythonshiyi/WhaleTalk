// 自定义强调色（外观个性化）：预设色板 + 应用到 CSS 变量；存 localStorage。
// 通过 window 事件 "whaletalk:accent" 通知 App 即时生效（无需刷新）。
export const ACCENT_KEY = "whaletalk.accent";

export const ACCENTS = [
  { id: "default", name: "默认蓝", color: "", strong: "" },
  { id: "violet", name: "星云紫", color: "#8b5cf6", strong: "#c4b5fd" },
  { id: "emerald", name: "深海绿", color: "#10b981", strong: "#6ee7b7" },
  { id: "rose", name: "晚霞粉", color: "#f43f5e", strong: "#fda4af" },
  { id: "amber", name: "琥珀金", color: "#f59e0b", strong: "#fcd34d" },
  { id: "cyan", name: "极光青", color: "#06b6d4", strong: "#67e8f9" },
];

function hexToRgb(hex) {
  const m = /^#([0-9a-f]{6})$/i.exec(String(hex || ""));
  if (!m) return "";
  const n = parseInt(m[1], 16);
  return `${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}`;
}

export function getAccentId() {
  try { return localStorage.getItem(ACCENT_KEY) || "default"; } catch { return "default"; }
}

/** 把强调色写入 :root 内联变量（default 则清空，回到主题自带值）。返回是否找到预设。 */
export function applyAccent(id, root = (typeof document !== "undefined" ? document.documentElement : null)) {
  const item = ACCENTS.find((a) => a.id === id) || ACCENTS[0];
  if (root && root.style) {
    if (!item.color) {
      root.style.removeProperty("--brand");
      root.style.removeProperty("--brand-strong");
      root.style.removeProperty("--brand-rgb");
    } else {
      root.style.setProperty("--brand", item.color);
      root.style.setProperty("--brand-strong", item.strong);
      const rgb = hexToRgb(item.color);
      if (rgb) root.style.setProperty("--brand-rgb", rgb);
    }
  }
  return !!item;
}

export function setAccentId(id) {
  const ok = ACCENTS.some((a) => a.id === id);
  const real = ok ? id : "default";
  try { localStorage.setItem(ACCENT_KEY, real); } catch { /* ignore */ }
  applyAccent(real);
  try { window.dispatchEvent(new CustomEvent("whaletalk:accent", { detail: real })); } catch { /* ignore */ }
  return real;
}
