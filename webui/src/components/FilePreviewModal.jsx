import React from "react";
import * as api from "../api.js";
import { useFocusTrap } from "../useFocusTrap.js";

// 产物内联预览（UX）：调 /v1/files/preview 取 data_uri（图片）或文本内容，在当前页浮层预览。
// 不支持的格式给出「用系统应用打开 / 定位」出口；Esc / 点遮罩关闭。
export default function FilePreviewModal({ path, onClose }) {
  const [state, setState] = React.useState({ loading: true, data: null, err: "" });
  const cardRef = React.useRef(null);
  useFocusTrap(cardRef, !!path);
  const name = String(path || "").split(/[\\/]/).pop() || "预览";

  React.useEffect(() => {
    if (!path) return undefined;
    let alive = true;
    setState({ loading: true, data: null, err: "" });
    api.previewFile(path).then((d) => {
      if (!alive) return;
      if (d && d.error) setState({ loading: false, data: null, err: String(d.error) });
      else setState({ loading: false, data: d || null, err: "" });
    }).catch((e) => {
      if (alive) setState({ loading: false, data: null, err: (e && e.message) || "预览加载失败" });
    });
    return () => { alive = false; };
  }, [path]);

  React.useEffect(() => {
    if (!path) return undefined;
    const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); onClose && onClose(); } };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [path, onClose]);

  if (!path) return null;
  const d = state.data || {};
  const kind = String(d.kind || d.type || "");
  const hasImage = !!(d.data_uri && (kind === "image" || /^data:image\//.test(String(d.data_uri))));
  const content = typeof d.content === "string" ? d.content : (typeof d.text === "string" ? d.text : "");

  return (
    <div className="confirm-mask preview-mask" onClick={(e) => { if (e.target === e.currentTarget) onClose && onClose(); }}>
      <div ref={cardRef} className="preview-card" role="dialog" aria-modal="true" aria-label={`预览 ${name}`}>
        <div className="preview-head">
          <b title={path}>{name}</b>
          <span className="preview-meta">
            {d.size ? `${Math.max(1, Math.round(Number(d.size) / 1024))} KB` : ""}
            {d.truncated ? " · 内容过长已截断" : ""}
          </span>
          <span className="preview-actions">
            <button className="msg-op" onClick={() => api.openFile(path).catch(() => {})}>用系统应用打开</button>
            <button className="msg-op" onClick={() => api.openDir(path).catch(() => {})}>定位</button>
            <button className="confirm-x" title="关闭预览" aria-label="关闭预览" onClick={() => onClose && onClose()}>✕</button>
          </span>
        </div>
        <div className="preview-body">
          {state.loading && <div className="preview-hint">正在加载预览…</div>}
          {!state.loading && state.err && <div className="preview-hint is-err">⚠ {state.err}</div>}
          {!state.loading && !state.err && hasImage && (
            <img className="preview-img" src={d.data_uri} alt={name} />
          )}
          {!state.loading && !state.err && !hasImage && content && (
            <pre className="preview-text">{content}</pre>
          )}
          {!state.loading && !state.err && !hasImage && !content && (
            <div className="preview-hint">
              {d.reason || `该文件类型（${d.ext || kind || "未知"}）不支持页内预览，可点右上角「用系统应用打开」。`}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
