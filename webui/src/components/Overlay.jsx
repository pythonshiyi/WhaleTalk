import React from "react";
import { useFocusTrap } from "../useFocusTrap.js";

// ── 菜单弹出的 overlay 面板（对话框式）────────────────
export default function Overlay({ title, onClose, children, wide }) {
  const panelRef = React.useRef(null);
  useFocusTrap(panelRef, true);
  React.useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="overlay-mask" onClick={onClose}>
      <div ref={panelRef} className={`overlay-panel ${wide ? "overlay-wide" : ""}`} role="dialog" aria-modal="true" aria-labelledby="wt-overlay-title" onClick={(e) => e.stopPropagation()}>
        <div className="overlay-head">
          <b id="wt-overlay-title">{title}</b>
          <button className="icon-btn" onClick={onClose} title="关闭" aria-label="关闭">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M18 6L6 18M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div className="overlay-body">{children}</div>
      </div>
    </div>
  );
}