"""联网能力自检：判定当前网关是否真的支持原生服务端检索。

背景（实测，2026-11-29）：OpenCode Go 网关对
`tools: [{"type": "deepseek_web_search"}]` 返回 **HTTP 200 但静默丢弃**——
不报错、不搜索、`prompt_tokens` 不变、响应里没有 server_tool_use。
这比 400 危险得多：状态码看起来成功，模型却以为自己在联网，于是自信地答错
（实测把「11-18 起免费」答成「改成按次收费」）。

用法：
    python tools/check_web_search.py            # 自检并写结论
    python tools/check_web_search.py --json     # 机器可读

结论写入 DATA_DIR/native_search_probe.json，运行期由 dc._search_plan 读取：
非官方端点只有在自检通过时才允许 native/hybrid，否则一律走爬虫。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # silent-except: 控制台不支持 reconfigure 时保持默认编码
        pass

MARKERS = ("server_tool_use", "web_search_tool_result", "web_fetch_tool_result",
           "server_tool_calls", "annotations", "citations")


def _load_key(cfg):
    import crypto
    key = str(cfg.get("api_key") or "")
    if key.startswith("dpapi:"):
        key = crypto.decrypt(key)
    return key


def probe(base, key, model, session=None):
    import httpx

    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json",
               "User-Agent": "WhaleTalk/selfcheck"}
    if "opencode.ai" in base:
        headers["x-opencode-session"] = str(session or uuid.uuid4().hex)

    def post(tools, question, max_tokens=120):
        payload = {"model": model, "max_tokens": max_tokens, "stream": False,
                   "thinking": {"type": "disabled"},
                   "messages": [{"role": "user", "content": question}]}
        if tools:
            payload["tools"] = tools
        r = httpx.post(base + "/chat/completions", headers=headers, json=payload, timeout=120)
        return r

    # ① 基线：确认 key / 端点 / 模型本身可用
    base_r = post(None, "hi", max_tokens=1)
    if base_r.status_code != 200:
        return {"verdict": "endpoint_error", "status": base_r.status_code,
                "detail": base_r.text[:200]}

    # ② 原生：给一个必须联网才能回答的链接读取任务
    q = ("读取 https://example.com 页面，原样输出它的 H1 标题；"
         "如果无法访问外部网页，就只回答「无法访问」。")
    r = post([{"type": "deepseek_read_url"}, {"type": "deepseek_web_search"}], q)
    if r.status_code != 200:
        body = r.text[:200]
        verdict = "native_rejected" if "tool" in body.lower() else "request_error"
        return {"verdict": verdict, "status": r.status_code, "detail": body}

    data = r.json()
    raw = json.dumps(data, ensure_ascii=False)
    hit = [m for m in MARKERS if m in raw]
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    content = str(msg.get("content") or "")

    if hit:
        return {"verdict": "native_ok", "status": 200, "markers": hit,
                "content": content[:200]}
    if "无法访问" in content or "无法" in content[:20]:
        # 工具没被应用：模型按「没有联网」作答
        return {"verdict": "native_ignored", "status": 200, "markers": [],
                "content": content[:200]}
    return {"verdict": "native_unclear", "status": 200, "markers": [],
            "content": content[:200]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    import config_utils
    # 独立运行时 config_utils 还没被初始化过路径，必须显式指定（否则读到默认值、
    # 表现为「未配置 api_key」——这是所有离线工具的通用坑）。
    cfg_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "config.json")
    cfg = config_utils.load_config(cfg_path if os.path.exists(cfg_path) else None)
    base = str(cfg.get("base_url") or "").rstrip("/")
    model = str(cfg.get("model") or "")
    key = _load_key(cfg)
    if not key:
        print("未配置 api_key，无法自检")
        return 1

    result = probe(base, key, model)
    result.update({"base_url": base, "model": model, "ts": int(time.time())})

    # 落盘：运行期只读，不重复探测
    try:
        data_dir = os.environ.get("WHALETALK_DATA_DIR") or os.path.join("data")
        os.makedirs(data_dir, exist_ok=True)
        path = os.path.join(data_dir, "native_search_probe.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
    except Exception as e:  # noqa: BLE001
        print("写入探测结果失败：", e)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0 if result["verdict"] == "native_ok" else 0

    label = {
        "native_ok": "✅ 原生联网可用（服务端检索有响应）",
        "native_ignored": "⚠️ 网关接受但静默丢弃（返回 200，实际没搜索）",
        "native_rejected": "❌ 网关拒绝该工具类型（400）",
        "native_unclear": "⚠️ 无法判定（响应里没有检索标记）",
        "endpoint_error": "❌ 端点或 Key 不可用",
        "request_error": "❌ 请求失败",
    }.get(result["verdict"], result["verdict"])
    print(f"网关: {base}\n模型: {model}\n结论: {label}")
    if result.get("detail"):
        print("详情:", result["detail"])
    if result["verdict"] != "native_ok":
        print("→ 运行期将自动走爬虫（search_web），不会假装联网。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
