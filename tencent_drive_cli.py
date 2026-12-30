# -*- coding: utf-8 -*-
"""腾讯网盘 tdrive CLI 桥接（通道 / 外部服务 / tencent_drive 工具共用）。

约定：
- CLI 安装位置默认 %LOCALAPPDATA%\\Programs\\tdrive\\tdrive.exe（可用配置或环境变量 TDRIVE_CLI 覆盖）；
- 所有命令带 --json；上传/目录/删除等云端写操作带 --agent-name <配置的 Agent 名>；
- 只做本机 CLI 调用与配置读写，不直接联网、不保存任何 token/票据。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile

DEFAULT_AGENT = "鲸语AI"
DEFAULT_CONFIG = {
    "enabled": True,
    "agent_name": DEFAULT_AGENT,
    "cli_path": "",
    "default_remote_dir": "/",
}

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def config_path(data_dir):
    return os.path.join(str(data_dir or ""), "tencent_drive.json")


def _default_cli_candidates():
    cands = []
    env_cli = os.environ.get("TDRIVE_CLI", "").strip()
    if env_cli:
        cands.append(env_cli)
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            cands.append(os.path.join(local, "Programs", "tdrive", "tdrive.exe"))
    else:
        cands.append(os.path.expanduser("~/.local/bin/tdrive"))
    which = shutil.which("tdrive")
    if which:
        cands.append(which)
    return cands


def find_cli(cfg=None):
    cfg = cfg or {}
    explicit = str(cfg.get("cli_path") or "").strip()
    if explicit and os.path.isfile(explicit):
        return explicit
    for p in _default_cli_candidates():
        if p and os.path.isfile(p):
            return p
    return ""


def _normalize(cfg):
    src = cfg if isinstance(cfg, dict) else {}
    out = dict(DEFAULT_CONFIG)
    out.update({k: src[k] for k in DEFAULT_CONFIG if k in src})
    out["enabled"] = bool(out.get("enabled"))
    out["agent_name"] = str(out.get("agent_name") or DEFAULT_AGENT).strip()[:64] or DEFAULT_AGENT
    out["cli_path"] = str(out.get("cli_path") or "").strip()[:500]
    remote = str(out.get("default_remote_dir") or "/").strip() or "/"
    if not remote.startswith("tdrive:"):
        remote = "tdrive:" + (remote if remote.startswith("/") else "/" + remote)
    out["default_remote_dir"] = remote[:300]
    return out


def load_config(data_dir):
    p = config_path(data_dir)
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        raw = {}
    return _normalize(raw)


def save_config(data_dir, patch):
    cur = load_config(data_dir)
    if isinstance(patch, dict):
        for k in DEFAULT_CONFIG:
            if k in patch and patch[k] is not None:
                cur[k] = patch[k]
    cur = _normalize(cur)
    p = config_path(data_dir)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp.%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    except OSError:  # silent-except: 配置写盘失败时仍返回内存中的配置
        pass
    return cur


def _decode(raw):
    if isinstance(raw, bytes):
        for enc in ("utf-8", "utf-8-sig", "gb18030"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")
    return str(raw or "")


def _parse_output(text):
    text = _decode(text).strip()
    if not text:
        return None
    # 输出可能前面有日志行，取最后一段 JSON
    idx = text.rfind("{")
    while idx >= 0:
        try:
            obj = json.loads(text[idx:])
            if isinstance(obj, dict):
                return obj
        except ValueError:  # silent-except: 逐个尝试 JSON 起始位置，解析失败继续往前找
            pass
        idx = text.rfind("{", 0, idx)
    return None


def run_cli(data_dir, args, *, agent_name="", timeout=120, json_flag=True):
    """执行 tdrive 子命令，返回统一字典。"""
    cfg = load_config(data_dir)
    exe = find_cli(cfg)
    if not exe:
        return {"ok": False, "code": 127, "error": "未找到 tdrive CLI：请先安装腾讯网盘 Skill 或配置 tdrive 路径",
                "message": "未找到 tdrive CLI", "data": None, "raw": ""}
    cmd = [exe] + [str(a) for a in args]
    if json_flag and "--json" not in cmd:
        cmd.append("--json")
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=max(5, int(timeout or 120)),
                           stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": 4, "error": "腾讯网盘命令执行超时", "message": "命令执行超时", "data": None, "raw": ""}
    except OSError as e:
        return {"ok": False, "code": 1, "error": "无法执行 tdrive：%s" % e, "message": str(e), "data": None, "raw": ""}
    out = _parse_output(p.stdout)
    err = _parse_output(p.stderr)
    raw = _decode(p.stdout)
    if out is None and err is None:
        return {"ok": p.returncode == 0, "code": p.returncode,
                "message": (_decode(p.stderr) or raw or ("exit %d" % p.returncode))[:500],
                "error": "" if p.returncode == 0 else (_decode(p.stderr) or raw or "exit %d" % p.returncode)[:500],
                "data": None, "raw": raw[:4000]}
    obj = out if out is not None else err
    code = int(obj.get("code") if obj.get("code") is not None else (0 if p.returncode == 0 else p.returncode))
    res = {"ok": code == 0 and p.returncode == 0, "code": code,
           "message": str(obj.get("message") or ""), "data": obj.get("data"),
           "reason": str(obj.get("reason") or ""), "hint": str(obj.get("hint") or ""),
           "raw": raw[:4000]}
    if not res["ok"]:
        res["error"] = res["message"] or ("exit %d" % p.returncode)
    return res


def account(data_dir, agent_name="", local_only=True):
    """查询当前 Agent 授权状态（--agent-name 纯本地只读，不联网）。"""
    cfg = load_config(data_dir)
    name = str(agent_name or cfg["agent_name"])
    args = ["account", "--agent-name", name]
    res = run_cli(data_dir, args, agent_name=name)
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    cur = data.get("current_agent") if isinstance(data.get("current_agent"), dict) else {}
    ident = data.get("identity") if isinstance(data.get("identity"), dict) else {}
    res["connected"] = bool(cur.get("connected"))
    res["logged_in"] = bool(data.get("logged_in"))
    res["agent_name"] = name
    res["agent_display"] = str(ident.get("display") or "")
    res["user"] = str(ident.get("user") or "")
    res["identity_type"] = str(ident.get("type") or "")
    res["ticket_status"] = str(cur.get("ticket_status") or "")
    return res


def login_start(data_dir, agent_name="", timeout=20):
    """发起浏览器授权（--detach），返回授权链接。

    注意：detached 轮询子进程会继承 stdout 句柄，若用管道捕获会一直等到子进程退出；
    这里把输出重定向到临时文件，只等待前台 login 进程退出后读取。
    """
    cfg = load_config(data_dir)
    exe = find_cli(cfg)
    name = str(agent_name or cfg["agent_name"])
    if not exe:
        return {"ok": False, "error": "未找到 tdrive CLI，无法发起授权", "link": ""}
    cmd = [exe, "login", "-a", "--detach", "--agent-name", name, "--json"]
    out_path = err_path = ""
    try:
        fd, out_path = tempfile.mkstemp(prefix="tdrive-login-", suffix=".out")
        os.close(fd)
        fd, err_path = tempfile.mkstemp(prefix="tdrive-login-", suffix=".err")
        os.close(fd)
        with open(out_path, "wb") as fo, open(err_path, "wb") as fe:
            p = subprocess.Popen(cmd, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
            try:
                p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                return {"ok": False, "error": "发起授权超时，请重试", "link": ""}
        with open(out_path, "rb") as f:
            text = _decode(f.read())
        with open(err_path, "rb") as f:
            err_text = _decode(f.read())
    except OSError as e:
        return {"ok": False, "error": "无法执行 tdrive login：%s" % e, "link": ""}
    finally:
        for pth in (out_path, err_path):
            if pth:
                try:
                    os.remove(pth)
                except OSError:  # silent-except: 临时授权日志清理失败不影响结果
                    pass
    import re
    m = re.search(r"https://drive\.tencent\.com/\S+", text + "\n" + err_text)
    link = m.group(0).strip() if m else ""
    if not link:
        return {"ok": False, "error": (err_text or text or "未获取到授权链接").strip()[:300], "link": ""}
    return {"ok": True, "link": link, "message": text.strip(), "agent_name": name}


def public_status(data_dir):
    cfg = load_config(data_dir)
    exe = find_cli(cfg)
    acc = account(data_dir) if exe else {"ok": False, "connected": False, "logged_in": False,
                                          "agent_display": "", "message": "未找到 tdrive CLI"}
    return {
        "enabled": bool(cfg["enabled"]),
        "agent_name": cfg["agent_name"],
        "cli_path": cfg["cli_path"],
        "cli_found": bool(exe),
        "cli_exe": exe,
        "default_remote_dir": cfg["default_remote_dir"],
        "connected": bool(acc.get("connected")),
        "logged_in": bool(acc.get("logged_in")),
        "account": acc.get("agent_display") or "",
        "ticket_status": acc.get("ticket_status") or "",
        "message": acc.get("message") or acc.get("error") or "",
    }
