// 生成错误的归类与「一键处置」映射（纯函数，无 React 依赖，便于 node 单测）。
//
// 后端 error 事件带 code（invalid_key / rate_limited / context_too_long /
// budget_exceeded / timeout / network / model_unavailable / server_error …）；
// 旧消息或 HTTP 层抛错可能只有中文文案 → 这里按关键词兜底归类，保证都能给动作。

/**
 * @param {string} [code] 后端错误 code
 * @param {string} [text] 错误文案
 * @returns {"auth"|"budget"|"context"|"rate_limit"|"timeout"|"network"|"model"|"server"|"generic"}
 */
export function resolveErrorKind(code, text) {
  const c = String(code || "").toLowerCase();
  const t = String(text || "");
  if (c) {
    /** @type {Record<string,string>} */
    const byCode = {
      invalid_key: "auth",
      missing_key: "auth",
      auth: "auth",
      rate_limited: "rate_limit",
      context_too_long: "context",
      budget_exceeded: "budget",
      timeout: "timeout",
      network: "network",
      unreachable: "network",
      model_unavailable: "model",
      bad_model: "model",
      server_error: "server",
    };
    if (byCode[c]) return byCode[c];
    // bad_request/failed/error 等泛化 code 继续按文案细化（如 400 实为上下文超限）
    if (c !== "bad_request" && c !== "failed" && c !== "error" && c !== "retry") return "generic";
  }
  if (/预算已用完|预算阻止|本月预算|block_on_budget/i.test(t)) return "budget";
  if (/上下文超出|上下文.{0,6}上限|context[_ ]length|maximum context|context window|too many tokens|reduce the length|exceeds the maximum|窗口上限/i.test(t)) return "context";
  if (/API Key 无效|未配置\s*API Key|invalid api key|incorrect api key|unauthorized|authentication|401/i.test(t)) return "auth";
  if (/429|请求过于频繁|限流|rate limit|too many requests/i.test(t)) return "rate_limit";
  if (/超时|timed out|timeout/i.test(t)) return "timeout";
  if (/无法连接|连接中断|网络|断网|connection|getaddrinfo|proxy|ssl|certificate|remote protocol|incomplete chunked|server disconnected|网关返回了网页/i.test(t)) return "network";
  if (/模型.{0,10}(不存在|不可用|不存在或不可用)|model.{0,20}(not found|does not exist)/i.test(t)) return "model";
  if (/\b5\d\d\b|服务异常|服务端错误/.test(t)) return "server";
  return "generic";
}

/**
 * 按错误类型给出处置按钮（第一个为主按钮）。
 * @param {string} kind
 * @returns {{id:string,label:string,primary:boolean}[]}
 */
export function errorActions(kind) {
  switch (kind) {
    case "auth":
      return [{ id: "go_key", label: "去填写 API Key", primary: true }];
    case "budget":
      return [{ id: "go_budget", label: "调高本月预算", primary: true }];
    case "context":
      return [
        { id: "compact_retry", label: "压缩上下文并重试", primary: true },
        { id: "new_chat", label: "新开会话", primary: false },
      ];
    case "rate_limit":
      return [{ id: "retry", label: "稍后重试", primary: true }];
    case "timeout":
    case "network":
    case "server":
      return [{ id: "retry", label: "重试", primary: true }];
    case "model":
      return [{ id: "go_model", label: "检查模型设置", primary: true }];
    default:
      return [{ id: "retry", label: "重试", primary: true }];
  }
}

/**
 * 生成中「自动重试」提示文案（后端 retry 事件）。
 * @param {{reason?:string, attempt?:number, max_retries?:number, wait_s?:number}} info
 */
export function retryTipText(info) {
  const i = info || {};
  const reason = String(i.reason || "");
  const labels = {
    rate_limit: "服务繁忙（429 限流）",
    network: "网络抖动",
    timeout: "请求超时",
    server: "网关服务异常",
    stream_dropped: "连接中断",
    fallback: "主网关失败，正在尝试备用网关",
    retry: "网关请求失败",
  };
  if (reason === "fallback") return "🔁 主网关失败，正在尝试备用网关…";
  const label = labels[reason] || "网关请求失败";
  const attempt = Math.max(0, Math.round(Number(i.attempt) || 0));
  const max = Math.max(0, Math.round(Number(i.max_retries) || 0));
  const wait = Math.max(0, Number(i.wait_s) || 0);
  if (max > 0 && attempt > 0) {
    const when = wait > 0 ? `约 ${wait} 秒后自动重试` : "正在自动重试";
    return `⏳ ${label} · ${when}（第 ${attempt}/${max} 次）`;
  }
  return `⏳ ${label} · 正在自动重试…`;
}
