// 安全截断：JS 字符串按 UTF-16 码元计数，slice 可能把代理对（emoji 等增补平面
// 字符）从中间劈开，留下孤立代理项（如 \\ud83c）。这类字符串一旦随请求发给后端，
// 后端 json.loads 会得到孤立代理，再编码 UTF-8 请求体即抛
// UnicodeEncodeError: surrogates not allowed → 整轮「生成中断」。
// safeSlice 截断到至多 end 个码元；若切点落在代理对中间则回退/前移一位，
// 保证结果里不产生孤立代理项。
export function safeSlice(s, start = 0, end) {
  const str = String(s == null ? "" : s);
  const n = str.length;
  let a = Number.isFinite(start) ? Math.trunc(start) : 0;
  if (a < 0) a = Math.max(0, n + a);
  if (a > n) a = n;
  let b = end === undefined ? n : (Number.isFinite(end) ? Math.trunc(end) : n);
  if (b < 0) b = Math.max(0, n + b);
  if (b > n) b = n;
  if (b < a) b = a;
  if (b > a && b < n) {
    const c = str.charCodeAt(b - 1);
    const d = str.charCodeAt(b);
    if (c >= 0xd800 && c <= 0xdbff && d >= 0xdc00 && d <= 0xdfff) b -= 1;
  }
  if (a > 0 && a < n) {
    const c = str.charCodeAt(a - 1);
    const d = str.charCodeAt(a);
    if (c >= 0xd800 && c <= 0xdbff && d >= 0xdc00 && d <= 0xdfff) a += 1;
  }
  return str.slice(a, b);
}

// 清除字符串中残留的孤立代理项（替换为 U+FFFD），合法代理对不受影响。
export function stripLoneSurrogates(s) {
  const str = String(s == null ? "" : s);
  let out = "";
  for (let i = 0; i < str.length; i++) {
    const c = str.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff) {
      const d = str.charCodeAt(i + 1);
      if (d >= 0xdc00 && d <= 0xdfff) {
        out += str[i] + str[i + 1];
        i++;
      } else {
        out += "\ufffd";
      }
    } else if (c >= 0xdc00 && c <= 0xdfff) {
      out += "\ufffd";
    } else {
      out += str[i];
    }
  }
  return out;
}
