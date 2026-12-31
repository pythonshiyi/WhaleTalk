"""插件分发：.wtp 完整性/Ed25519 签名、索引检查与一键更新。

- 包签名/索引签名统一使用 Ed25519（复用 update_verify.verify_ed25519）；
- ``load_index`` 读取索引：本地路径 / file:// / http(s)，支持可选公钥验签
  （索引签名对象是去掉 signature 字段后的规范化 JSON）；
- ``check_updates`` 对比已安装版本；``update_plugin`` 下载 → 校验 sha256/签名 →
  ``install_archive(overwrite=True)``（保留原 enable 状态，失败回滚由安装器负责）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import time
from typing import Any, Dict, Tuple

logger = logging.getLogger("whaletalk.plugins")

# 内置默认插件索引（推荐源）：config.plugin_index_url 留空时使用；可用 config 覆盖
DEFAULT_PLUGIN_INDEX_URL = "https://raw.githubusercontent.com/pythonshiyi/WhaleTalk/main/plugin_index.json"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def version_tuple(v: Any) -> Tuple[int, ...]:
    nums = re.findall(r"\d+", str(v or ""))
    return tuple(int(x) for x in nums[:4]) if nums else (0,)


def sign_package(data: bytes, private_key_text: str) -> str:
    """用 Ed25519 私钥对包字节签名，返回 base64 签名。

    private_key_text 支持 base64 的 32 字节原始私钥或 PKCS8 PEM。
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    raw = str(private_key_text or "").strip()
    if not raw:
        raise ValueError("私钥为空")
    if "BEGIN PRIVATE KEY" in raw:
        key = serialization.load_pem_private_key(raw.encode("utf-8"), password=None)
    else:
        blob = base64.b64decode(raw + "=" * ((-len(raw)) % 4))
        if len(blob) != 32:
            raise ValueError(f"原始私钥必须是 32 字节（收到 {len(blob)}）")
        key = Ed25519PrivateKey.from_private_bytes(blob)
    return base64.b64encode(key.sign(data)).decode("ascii")


def verify_package(data: bytes, *, sha256: str = "", signature: str = "",
                   public_key: str = "") -> Tuple[bool, str]:
    """校验 .wtp 字节：sha256（若给出）+ Ed25519 签名（若给出公钥，缺签名即失败）。"""
    if sha256:
        import update_verify
        ok, reason = update_verify.verify_sha256(data, sha256)
        if not ok:
            return False, reason
    key = str(public_key or "").strip()
    if key:
        sig = str(signature or "").strip()
        if not sig:
            return False, "已配置公钥但插件包缺少 signature"
        import update_verify
        return update_verify.verify_ed25519(data, sig, key)
    return True, ""


def _read_bytes(url: str, *, timeout: float = 60.0) -> bytes:
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("地址为空")
    if raw.startswith("file://"):
        raw = raw[len("file://"):]
    if os.path.isfile(raw):
        with open(raw, "rb") as f:
            return f.read()
    low = raw.lower()
    if low.startswith("http://") or low.startswith("https://"):
        import httpx
        with httpx.Client(timeout=timeout, follow_redirects=True) as c:
            r = c.get(raw)
            r.raise_for_status()
            return r.content
    raise FileNotFoundError(f"插件包/索引地址不可用：{url}")


def _resolve_index_cfg(index_url: str, public_key: str) -> Tuple[str, str]:
    url = str(index_url or "").strip()
    key = str(public_key or "").strip()
    if not url or not key:
        try:
            import config_utils
            cfg = config_utils.load_config()
            if not url:
                url = str(cfg.get("plugin_index_url") or "").strip()
            if not key:
                key = str(cfg.get("plugin_index_public_key") or "").strip()
        except Exception as e:  # noqa: BLE001 - 配置读取失败时回退显式参数
            logger.debug("读取插件索引配置失败：%s", e)
    if not url:
        url = DEFAULT_PLUGIN_INDEX_URL
    return url, key


def load_index(index_url: str = "", public_key: str = "", *,
               timeout: float = 30.0) -> Dict[str, Any]:
    """读取并（配置公钥时）验签插件索引。返回 {ok, index?, plugins?, error?}。"""
    url, key = _resolve_index_cfg(index_url, public_key)
    if not url:
        return {"ok": False, "error": "未配置插件索引地址（config.plugin_index_url 或参数 index_url）"}
    try:
        raw = _read_bytes(url, timeout=timeout)
        data = json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001 - 网络/解析失败统一返回可读错误
        return {"ok": False, "error": f"读取插件索引失败：{e}"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "插件索引必须是 JSON 对象"}
    if key:
        sig = str(data.get("signature") or "").strip()
        if not sig:
            return {"ok": False, "error": "已配置索引公钥但索引缺少 signature"}
        import update_verify
        try:
            body = update_verify.canonical_bytes(data)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        ok, reason = update_verify.verify_ed25519(body, sig, key)
        if not ok:
            return {"ok": False, "error": f"索引验签失败：{reason}"}
    plugins = data.get("plugins")
    if not isinstance(plugins, list):
        return {"ok": False, "error": "插件索引缺少 plugins 数组"}
    by_id: Dict[str, Dict[str, Any]] = {}
    for item in plugins:
        if isinstance(item, dict) and str(item.get("id") or "").strip():
            by_id[str(item["id"]).strip()] = item
    return {"ok": True, "index": data, "plugins": by_id, "verified": bool(key), "url": url}


def install_from_url(url: str, *, sha256: str = "", signature: str = "",
                     public_key: str = "", overwrite: bool = True,
                     enable: bool = True, source: str = "index") -> Dict[str, Any]:
    """下载/读取 .wtp → 校验 sha256/签名 → 安装。"""
    try:
        data = _read_bytes(url)
    except Exception as e:  # noqa: BLE001 - 下载失败返回可读错误
        return {"ok": False, "error": f"读取插件包失败：{e}"}
    ok, reason = verify_package(data, sha256=sha256, signature=signature, public_key=public_key)
    if not ok:
        return {"ok": False, "error": f"插件包校验失败：{reason}", "errors": [reason]}
    import plugin_system as ps
    res = ps.install_archive(data, overwrite=overwrite, enable=enable, source=source)
    if res.get("ok"):
        res["sha256"] = sha256_hex(data)
        res["verified"] = bool(str(sha256 or "").strip() or str(signature or "").strip())
    return res


def check_updates(index_url: str = "", public_key: str = "") -> Dict[str, Any]:
    """检查已安装插件相对索引的可用更新。"""
    loaded = load_index(index_url, public_key)
    if not loaded.get("ok"):
        return {"ok": False, "error": loaded.get("error") or "索引不可用",
                "updates": [], "index_url": loaded.get("url", "")}
    import plugin_system as ps
    installed = {}
    for info in ps.list_installed():
        if isinstance(info, dict) and info.get("id"):
            installed[str(info["id"])] = info
    updates = []
    for pid, entry in loaded["plugins"].items():
        latest = str(entry.get("version") or "")
        cur = str((installed.get(pid) or {}).get("version") or "")
        if not latest:
            continue
        if (not cur) or version_tuple(latest) > version_tuple(cur):
            updates.append({
                "id": pid,
                "name": str(entry.get("name") or pid),
                "installed": cur,
                "latest": latest,
                "url": str(entry.get("url") or ""),
                "sha256": str(entry.get("sha256") or ""),
                "signature": str(entry.get("signature") or ""),
                "description": str(entry.get("description") or ""),
                "installed_locally": pid in installed,
            })
    return {"ok": True, "updates": updates, "index_url": loaded.get("url", ""),
            "verified": bool(loaded.get("verified")),
            "index_meta": {k: v for k, v in loaded["index"].items()
                           if k not in ("plugins", "signature") and not isinstance(v, (dict, list))},
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def update_plugin(plugin_id: str, index_url: str = "", public_key: str = "") -> Dict[str, Any]:
    """按索引把指定插件更新到最新版本（保留原启用状态；目录类插件仍由安装器同步 origin）。"""
    import plugin_system as ps
    try:
        pid = ps._safe_id(plugin_id)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    info = ps.plugin_info(pid)
    if not info:
        return {"ok": False, "error": f"插件不存在：{pid}"}
    loaded = load_index(index_url, public_key)
    if not loaded.get("ok"):
        return {"ok": False, "error": loaded.get("error") or "索引不可用"}
    key = str(public_key or "").strip()
    if not key:
        try:
            import config_utils
            key = str(config_utils.load_config().get("plugin_index_public_key") or "").strip()
        except Exception as e:  # noqa: BLE001 - 配置读取失败按未配置公钥处理
            logger.debug("读取索引公钥配置失败：%s", e)
    entry = loaded["plugins"].get(pid)
    if entry is None:
        return {"ok": False, "error": f"索引中没有插件：{pid}"}
    latest = str(entry.get("version") or "")
    cur = str(info.get("version") or "")
    if latest and version_tuple(latest) <= version_tuple(cur):
        return {"ok": True, "plugin_id": pid, "up_to_date": True,
                "installed": cur, "latest": latest}
    res = install_from_url(
        str(entry.get("url") or ""),
        sha256=str(entry.get("sha256") or ""),
        signature=str(entry.get("signature") or ""),
        public_key=key,
        overwrite=True, enable=bool(info.get("enabled", True)), source="index",
    )
    res["plugin_id"] = pid
    res["previous_version"] = cur
    res["latest_version"] = latest
    return res
