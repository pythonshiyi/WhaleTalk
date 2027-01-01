import React from "react";
import { Icon } from "./icons.jsx";
import { useFocusTrap } from "../useFocusTrap.js";

// 快捷键帮助（? 唤起；输入中不触发）。纯展示 + Esc/遮罩关闭。
const SHORTCUTS = [
  ["Ctrl / ⌘ + K", "全局命令面板（会话 / 工具 / 指令 / 角色 / 页面 / 设置）"],
  ["Ctrl / ⌘ + F", "会话内搜索：上一条 / 下一条命中消息（Enter / Shift+Enter）"],
  ["Ctrl / ⌘ + R 或 F5", "应用内刷新：拉取最新数据，保留当前页面、任务与已打开插件（Shift+F5 为浏览器强制刷新）"],
  ["Ctrl / ⌘ + B", "折叠 / 展开左侧导航栏"],
  ["Enter", "发送消息（Shift+Enter 换行；输入法选词回车不发送）"],
  ["Esc", "关闭当前弹窗 / 浮层 / 取消搜索"],
  ["j / k", "在消息间按条向下 / 向上定位（输入框外）"],
  ["?", "打开本快捷键面板（输入框外）"],
  ["Ctrl / ⌘ + Enter", "在输入框内快速发送"],
];

export default function ShortcutsHelp({ open, onClose }) {
  const cardRef = React.useRef(null);
  useFocusTrap(cardRef, !!open);
  React.useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); onClose && onClose(); } };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="confirm-mask shortcuts-mask" onClick={(e) => { if (e.target === e.currentTarget) onClose && onClose(); }}>
      <div ref={cardRef} className="shortcuts-card" role="dialog" aria-modal="true" aria-label="键盘快捷键">
        <div className="confirm-head">
          <b><Icon name="command" size={14} /> 键盘快捷键</b>
          <span className="confirm-head-right">
            <button className="confirm-x" title="关闭" aria-label="关闭快捷键面板" onClick={() => onClose && onClose()}>✕</button>
          </span>
        </div>
        <table className="shortcuts-table">
          <tbody>
            {SHORTCUTS.map(([k, desc]) => (
              <tr key={k}><td><kbd>{k}</kbd></td><td>{desc}</td></tr>
            ))}
          </tbody>
        </table>
        <div className="confirm-note">输入框聚焦时单键「?」不会触发；请先按 Esc 或点击空白处。</div>
      </div>
    </div>
  );
}
