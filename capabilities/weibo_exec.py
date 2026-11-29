"""微博能力包的执行体（python 执行体）。

接口契约提醒（实测得出）：
  capability._exec_python 用 inspect.signature 判断函数是否带 **kwargs：
    有 VAR_KEYWORD → fn(**args)；无 → fn(args)（整个字典当第一个位置参数）。
  因此**无参能力也必须写 `def f(**kwargs)`**，否则零参数能力会被当成 f(字典) 调用，
  报「takes 0 positional arguments but 1 was given」。

  exec.entry 的模块路径相对于能力包所在目录（base_dir），且 load_dir 只扫一层
  *.json —— 所以执行体 .py 与清单 .json 必须**平铺同一目录**，entry 写 "文件名:函数名"。

安全约定（与本项目「发布权在用户」一致）：
  · confirm 默认 True：只校验与预检，**不发任何网络请求**；
  · visible 默认 "1"（仅自己可见）；公开外发需同时 confirm=False 且 visible="0"；
  · Cookie 只从 config.weibo_cookie（DPAPI 解密）读，绝不返回、绝不写日志；
  · 18 分钟间隔 / 每日 20 条 / 同话题 7 天冷却三道闸门，状态存 data/weibo/state.json。

实测契约（2026-11-29 真机验证）：
  POST https://weibo.com/ajax/statuses/update
    data={"content": 正文, "visible": "0"|"1"}
  必带 Cookie(XSRF-TOKEN/SCF/SUB/SUBP/ALF/WBPSESS) + X-XSRF-TOKEN + Referer/Origin。
  **字段名必须是 content**——传 text 返回 400「微博内容不能为空」。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time

API_UPDATE = "https://weibo.com/ajax/statuses/update"
API_CONFIG = "https://weibo.com/ajax/statuses/config"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

MIN_INTERVAL_SEC = 18 * 60
MAX_PER_DAY = 20
TOPIC_COOLDOWN_DAYS = 7
MAX_TEXT_CHARS = 2000
MAX_COOKIE_CHARS = 4096

# 包所在目录 → 项目根（capabilities/weibo_publish.json 的上两级）
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
STATE_DIR = os.path.join(_ROOT, "data", "weibo")


def _cookie():
    """读 config.weibo_cookie（已由 config_utils 经 DPAPI 解密）。"""
    try:
        import config_utils
        return str(config_utils.load_config().get("weibo_cookie") or "").strip()
    except Exception:  # noqa: BLE001 读不到就当未配置
        return ""


def _xsrf(cookie):
    m = re.search(r"XSRF-TOKEN=([^;\s]+)", cookie or "")
    return m.group(1) if m else ""


def _valid_cookie(cookie):
    c = str(cookie or "")
    if not c:
        return False, "未配置微博 Cookie（设置 → 网络 → 微博 Cookie）"
    if len(c) > MAX_COOKIE_CHARS:
        return False, "Cookie 超长（疑似粘错内容）"
    if "SUB=" not in c:
        return False, "Cookie 缺少 SUB 字段（不是有效登录 Cookie）"
    return True, ""


def _session(cookie):
    import requests
    s = requests.Session()
    h = {
        "User-Agent": UA,
        "Cookie": cookie,
        "Referer": "https://weibo.com/",
        "Origin": "https://weibo.com",
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/plain, */*",
    }
    token = _xsrf(cookie)
    if token:
        h["X-XSRF-TOKEN"] = token
    s.headers.update(h)
    return s


def _state_path():
    return os.path.join(STATE_DIR, "state.json")


def _load_state():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(st):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = _state_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _state_path())
        return True
    except OSError:
        return False


def _check_gates(st, topic, now=None):
    now = now or time.time()
    last = float(st.get("last_publish_ts") or 0)
    if last and now - last < MIN_INTERVAL_SEC:
        return False, (f"间隔不足（{int((now - last) / 60)} 分钟 < "
                       f"{MIN_INTERVAL_SEC // 60} 分钟）")
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    counter = st.get("day_counter") or {}
    if str(counter.get("date") or "") != day:
        counter = {"date": day, "n": 0}
    if int(counter.get("n") or 0) >= MAX_PER_DAY:
        return False, f"今日已达上限 {MAX_PER_DAY} 条"
    seen = (st.get("topic_seen") or {}).get(topic)
    if seen and (now - float(seen)) < TOPIC_COOLDOWN_DAYS * 86400:
        days = (now - float(seen)) / 86400
        return False, f"话题已在 {days:.1f} 天前用过（冷却 {TOPIC_COOLDOWN_DAYS} 天）"
    return True, ""


def _err(msg):
    """统一失败文案（能力守卫靠「错误」前缀判失败）。"""
    return "错误：" + str(msg)


# ── 入口 1：发博 ──────────────────────────────────────────────

def publish(**kwargs):
    """发布微博。confirm=True（默认）只预检，不发任何网络请求。"""
    text = kwargs.get("text", "")
    visible = kwargs.get("visible", "1")
    confirm = kwargs.get("confirm", True)

    body = str(text or "").strip()
    if not body:
        return _err("text 不能为空")
    if len(body) > MAX_TEXT_CHARS:
        return _err(f"正文超长（{len(body)} 字 > 上限 {MAX_TEXT_CHARS} 字）")
    vis = str(visible if visible is not None else "1").strip()
    if vis not in ("0", "1"):
        return _err("visible 仅支持 0（公开）/ 1（仅自己可见）")

    cookie = _cookie()
    ok_c, why_c = _valid_cookie(cookie)

    st = _load_state()
    topic = body[:40]
    allowed, why = _check_gates(st, topic)

    if bool(confirm):
        vis_cn = "公开" if vis == "0" else "仅自己可见"
        cookie_cn = "格式有效" if ok_c else why_c
        gate_cn = "通过" if allowed else why
        return (f"预检通过（未发送）：正文 {len(body)} 字，可见范围={vis_cn}，"
                f"Cookie={cookie_cn}，闸门={gate_cn}。"
                "\n确认发布请再次调用并传 confirm=false。")

    if not ok_c:
        return _err(why_c)
    if not allowed:
        return _err(f"发布闸门未通过 —— {why}")

    s = _session(cookie)
    try:
        # 字段名必须是 content，传 text 会返回「微博内容不能为空」
        r = s.post(API_UPDATE, data={"content": body, "visible": vis}, timeout=30)
    except Exception as e:  # noqa: BLE001
        return _err(f"请求失败 {type(e).__name__}: {e}")
    if r.status_code != 200:
        hint = ""
        if r.status_code in (403, 432):
            hint = "（可能触发风控）"
        elif r.status_code in (302, 401):
            hint = "（Cookie 可能已失效）"
        return _err(f"HTTP {r.status_code}{hint}：{(r.text or '')[:160]}")
    try:
        d = r.json() or {}
    except ValueError:
        return _err(f"响应非 JSON：{(r.text or '')[:160]}")
    data = d.get("data")
    if not (isinstance(data, dict) and (data.get("id") or data.get("mblogid"))):
        return _err(f"发布失败 —— {str(d.get('message') or d)[:200]}")

    uid = (data.get("user") or {}).get("id")
    mblogid = data.get("mblogid") or ""
    now = time.time()
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    counter = st.get("day_counter") or {}
    if str(counter.get("date") or "") != day:
        counter = {"date": day, "n": 0}
    counter["n"] = int(counter.get("n") or 0) + 1
    st["day_counter"] = counter
    st["last_publish_ts"] = now
    st.setdefault("topic_seen", {})[topic] = now
    st.setdefault("history", []).append({
        "ts": int(now), "mid": str(data.get("id") or ""),
        "mblogid": mblogid, "uid": str(uid or ""),
        "text_sha": hashlib.sha256(body.encode("utf-8")).hexdigest()[:16],
    })
    st["history"] = st["history"][-200:]
    _save_state(st)
    url = f"https://weibo.com/{uid}/{mblogid}" if uid and mblogid else ""
    scope = "公开" if vis == "0" else "仅自己可见"
    return f"已发布（{scope}）：{url or mblogid}（mid={data.get('id')}）"


# ── 入口 2：登录探测 ────────────────────────────────────────

def check_login(**kwargs):
    """探测微博 Web 端登录态。无参，但必须收 **kwargs（见模块注释）。"""
    cookie = _cookie()
    ok_c, why_c = _valid_cookie(cookie)
    if not ok_c:
        return _err(why_c)
    s = _session(cookie)
    try:
        r = s.get(API_CONFIG, timeout=15)
    except Exception as e:  # noqa: BLE001
        return _err(f"探测失败 {type(e).__name__}: {e}")
    if r.status_code == 200 and "emoticon" in (r.text or "")[:5000]:
        return "微博登录态有效（web），可以发布"
    return _err(f"登录态无效或已过期（HTTP {r.status_code}），请重新粘贴 Cookie")
