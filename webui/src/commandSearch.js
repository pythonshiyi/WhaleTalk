// 命令面板检索工具：直接子串 / 子序列模糊匹配 / 命中片段拆分（纯函数，可单测）。
// 中文条目通过条目自带的 py 字段（全拼/首字母）参与匹配，无需引入拼音库。

export function normalizeText(v) {
  return String(v == null ? "" : v).toLowerCase().replace(/\s+/g, " ").trim();
}

/**
 * 模糊评分：命中返回 >0，分数越高越靠前；未命中返回 0。
 * 直接子串优先（越靠前、占比越高分数越高）；否则按顺序子序列匹配并按连续命中加分。
 */
export function fuzzyScore(text, query) {
  const t = normalizeText(text);
  const q = normalizeText(query);
  if (!q) return 1;
  if (!t) return 0;
  const direct = t.indexOf(q);
  if (direct >= 0) {
    return 1200 - direct * 3 + Math.min(200, Math.round((q.length / Math.max(t.length, 1)) * 200));
  }
  let qi = 0;
  let last = -2;
  let streak = 0;
  let score = 0;
  for (let ti = 0; ti < t.length && qi < q.length; ti++) {
    if (t[ti] !== q[qi]) continue;
    streak = ti === last + 1 ? streak + 1 : 1;
    score += 12 + Math.min(streak, 5) * 6;
    last = ti;
    qi += 1;
  }
  if (qi < q.length) return 0;
  return Math.max(1, score - Math.max(0, t.length - q.length) * 0.15);
}

export function matchScore(fields, query) {
  let best = 0;
  for (const f of fields || []) {
    const s = fuzzyScore(f, query);
    if (s > best) best = s;
  }
  return best;
}

/**
 * 把文本按命中位置拆成 [{ text, hit }]，供高亮渲染。
 * 直接子串标记整段；否则标记子序列命中的字符（空格不参与子序列匹配）。
 */
export function splitHighlight(text, query) {
  const src = String(text == null ? "" : text);
  const qRaw = normalizeText(query);
  if (!qRaw) return [{ text: src, hit: false }];
  const low = src.toLowerCase();
  const direct = low.indexOf(qRaw);
  if (direct >= 0) {
    const out = [];
    if (direct > 0) out.push({ text: src.slice(0, direct), hit: false });
    out.push({ text: src.slice(direct, direct + qRaw.length), hit: true });
    if (direct + qRaw.length < src.length) out.push({ text: src.slice(direct + qRaw.length), hit: false });
    return out;
  }
  const q = qRaw.replace(/\s+/g, "");
  if (!q) return [{ text: src, hit: false }];
  const hits = new Set();
  let qi = 0;
  for (let i = 0; i < low.length && qi < q.length; i++) {
    if (low[i] === q[qi]) { hits.add(i); qi += 1; }
  }
  if (qi < q.length) return [{ text: src, hit: false }];
  const out = [];
  let buf = "";
  let bufHit = null;
  for (let i = 0; i < src.length; i++) {
    const h = hits.has(i);
    if (buf && h !== bufHit) {
      out.push({ text: buf, hit: bufHit });
      buf = "";
    }
    buf += src[i];
    bufHit = h;
  }
  if (buf) out.push({ text: buf, hit: bufHit });
  return out;
}
