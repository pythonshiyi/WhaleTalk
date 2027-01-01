// ── 选区优先的复制/引用辅助 ─────────────────────────────────
// 现象：在消息或代码块里选中一段文字后，右键「复制」或点悬浮「复制」按钮，
// 实际复制的是整条消息/整段代码——因为按钮只认 msg.text / code，完全无视 DOM 选区。
// 这里统一提供：读取与目标容器相交的选区文本，有选区优先，没有才回退完整文本；
// 以及带 execCommand 兜底的剪贴板写入（file:// 或权限受限时 clipboard API 可能失败）。

export function normalizeSelectedText(raw) {
  const text = String(raw == null ? "" : raw).replace(/\r\n?/g, "\n");
  if (!text.trim()) return "";
  // 浏览器选区末尾常带一个换行，复制时去掉尾部空行，保留内部换行与缩进
  return text.replace(/\n+$/, "");
}

export function pickCopyText(selected, fallback) {
  const sel = normalizeSelectedText(selected);
  return sel || String(fallback == null ? "" : fallback);
}

function nodeContains(root, node) {
  if (!root || !node) return false;
  if (root === node) return true;
  try {
    return typeof root.contains === "function" ? root.contains(node) : false;
  } catch {
    return false;
  }
}

// 当前 Selection 是否与 root 相交：选区在节点内，或跨节点选区覆盖到该节点。
export function selectionTouchesRoot(selection, root) {
  if (!selection || !root) return false;
  let raw = "";
  try { raw = typeof selection.toString === "function" ? selection.toString() : ""; } catch { return false; }
  if (!normalizeSelectedText(raw)) return false;
  const count = Number(selection.rangeCount) || 0;
  if (count > 0 && typeof selection.getRangeAt === "function") {
    for (let i = 0; i < count; i++) {
      let range = null;
      try { range = selection.getRangeAt(i); } catch { continue; }
      if (!range) continue;
      if (typeof range.intersectsNode === "function") {
        try { if (range.intersectsNode(root)) return true; } catch { /* fall through */ }
      }
      if (nodeContains(root, range.startContainer) || nodeContains(root, range.endContainer)) return true;
    }
    return false;
  }
  return nodeContains(root, selection.anchorNode) || nodeContains(root, selection.focusNode);
}

export function getSelectedText(root) {
  if (typeof window === "undefined") return "";
  try {
    const sel = window.getSelection && window.getSelection();
    if (!selectionTouchesRoot(sel, root)) return "";
    return normalizeSelectedText(sel.toString());
  } catch {
    return "";
  }
}

// 点击复制/引用按钮前在 mousedown 捕获选区：有些浏览器在按钮按下时就会清空选区。
export function captureSelectionOnMouseDown(rootRef, selRef) {
  return () => {
    selRef.current = getSelectedText(rootRef && rootRef.current);
  };
}

// 优先用已捕获的选区（mousedown 时），其次读当前 DOM 选区，最后回退完整文本。
export function resolveCopyText(root, captured, fallback) {
  const cap = normalizeSelectedText(captured);
  if (cap) return cap;
  return pickCopyText(getSelectedText(root), fallback);
}

export async function writeClipboard(text) {
  const value = String(text == null ? "" : text);
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(value);
      return true;
    }
  } catch { /* 走 execCommand 兜底 */ }
  try {
    if (typeof document === "undefined") return false;
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    ta.style.opacity = "0";
    const host = document.body || document.documentElement;
    if (!host) return false;
    host.appendChild(ta);
    const active = document.activeElement;
    ta.select();
    if (typeof ta.setSelectionRange === "function") ta.setSelectionRange(0, value.length);
    const ok = typeof document.execCommand === "function" && document.execCommand("copy");
    ta.remove();
    if (active && typeof active.focus === "function") {
      try { active.focus({ preventScroll: true }); } catch { /* noop */ }
    }
    return !!ok;
  } catch {
    return false;
  }
}
