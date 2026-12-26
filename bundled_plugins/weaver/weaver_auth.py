# -*- coding: utf-8 -*-
"""织网者登录态存储：AuthStore（域名绑定、DPAPI 加密、使用审计）。"""
from __future__ import annotations

import json
import os
import threading
import time

from weaver_util import normalize_domains


_CRYPTO_CACHE = {"checked": False, "mod": None}


def _host_crypto():
    if _CRYPTO_CACHE["checked"]:
        return _CRYPTO_CACHE["mod"]
    _CRYPTO_CACHE["checked"] = True
    try:
        import crypto as _crypto
    except Exception:  # noqa: BLE001 - 宿主加密模块不可用时降级明文存储
        return None
    try:
        probe = _crypto.encrypt("weaver-crypto-probe")
        if isinstance(probe, str) and probe.startswith("dpapi:"):
            _CRYPTO_CACHE["mod"] = _crypto
    # silent-except: 探测加密能力失败按不可用处理
    except Exception:  # noqa: BLE001
        pass
    return _CRYPTO_CACHE["mod"]


def auth_crypto_available():
    return _host_crypto() is not None


def _encrypt_text(text):
    mod = _host_crypto()
    if mod is None:
        return None
    try:
        return mod.encrypt(str(text))
    # silent-except: 加密失败时由调用方回退明文保存
    except Exception:  # noqa: BLE001
        return None


def _decrypt_text(token):
    mod = _host_crypto()
    if mod is None or not isinstance(token, str):
        return None
    try:
        return mod.decrypt(token)
    # silent-except: 解密失败时返回 None 由调用方按解密失败处理
    except Exception:  # noqa: BLE001
        return None


class AuthStore:
    """登录态档案：data_dir/auth.json，按名字存档（cookies + headers + domains + 审计）。

    有宿主 DPAPI 加密模块时整份档案加密落盘（`encrypted: true + blob`），
    解不开时拒绝覆盖写入，避免误清空已有登录态。
    """

    def __init__(self, data_dir, *, encrypt=True):
        self.data_dir = str(data_dir or ".")
        os.makedirs(self.data_dir, exist_ok=True)
        self.path = os.path.join(self.data_dir, "auth.json")
        self._lock = threading.Lock()
        self.encrypt = bool(encrypt)

    def _load(self):
        failed = False
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        if data.get("encrypted"):
            blob = data.get("blob")
            text = _decrypt_text(blob) if isinstance(blob, str) else None
            if text is None:
                failed = True
                data = {}
            else:
                try:
                    inner = json.loads(text)
                    data = inner if isinstance(inner, dict) else {}
                except (TypeError, ValueError):
                    failed = True
                    data = {}
        profiles = data.get("profiles")
        profiles = profiles if isinstance(profiles, dict) else {}
        audit = data.get("audit")
        audit = audit if isinstance(audit, list) else []
        out = {"profiles": profiles, "audit": audit}
        if failed:
            out["_decrypt_failed"] = True
        return out

    def _save(self, data):
        if data.get("_decrypt_failed"):
            raise ValueError("登录态文件解密失败，拒绝覆盖写入")
        payload = {
            "profiles": data.get("profiles") if isinstance(data.get("profiles"), dict) else {},
            "audit": data.get("audit") if isinstance(data.get("audit"), list) else [],
        }
        blob = _encrypt_text(json.dumps(payload, ensure_ascii=False)) if self.encrypt else None
        if blob:
            out = {"v": 2, "encrypted": True, "blob": blob}
        else:
            out = {"v": 2, "encrypted": False, "profiles": payload["profiles"],
                   "audit": payload["audit"]}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        # silent-except: Windows chmod 只尽力设置只读标记，失败不影响登录态保存
        except OSError:
            pass

    def list_profiles(self):
        """列表只暴露元信息，不回传 cookie 值。"""
        with self._lock:
            data = self._load()
        if data.get("_decrypt_failed"):
            return []
        out = []
        now = time.time()
        for name, prof in sorted(data.get("profiles", {}).items()):
            if not isinstance(prof, dict):
                continue
            exp_raw = prof.get("cookie_expiry") if isinstance(prof.get("cookie_expiry"), dict) else {}
            exps = []
            for v in exp_raw.values():
                try:
                    exps.append(float(v))
                except (TypeError, ValueError):
                    continue
            out.append({
                "name": name,
                "cookie_count": len(prof.get("cookies") or {}),
                "header_count": len(prof.get("headers") or {}),
                "domains": list(prof.get("domains") or []),
                "note": str(prof.get("note") or ""),
                "expires_at": min(exps) if exps else 0,
                "expired_cookies": sum(1 for e in exps if e < now),
                "updated_at": prof.get("updated_at") or 0,
            })
        return out

    def get(self, name):
        name = str(name or "").strip()
        with self._lock:
            data = self._load()
        if data.get("_decrypt_failed"):
            return None
        prof = data.get("profiles", {}).get(name)
        if not isinstance(prof, dict):
            return None
        return {
            "cookies": dict(prof.get("cookies") or {}),
            "headers": dict(prof.get("headers") or {}),
            "domains": list(prof.get("domains") or []),
            "cookie_expiry": dict(prof.get("cookie_expiry") or {}),
            "note": str(prof.get("note") or ""),
            "updated_at": prof.get("updated_at") or 0,
        }

    def save(self, name, *, cookies=None, headers=None, note="", domains=None,
             cookie_expiry=None):
        name = str(name or "").strip()
        if not name:
            raise ValueError("缺少档案名")
        if len(name) > 64:
            raise ValueError("档案名过长（≤64）")
        with self._lock:
            data = self._load()
            if data.get("_decrypt_failed"):
                raise ValueError("登录态文件解密失败，拒绝覆盖写入")
            existing = data["profiles"].get(name)
            existing = existing if isinstance(existing, dict) else {}
            if domains is None:
                doms = list(existing.get("domains") or [])
            else:
                doms = normalize_domains(domains)
            cookies_map = {str(k): str(v) for k, v in (cookies or {}).items()}
            if cookie_expiry is None:
                exp_src = existing.get("cookie_expiry") if isinstance(existing.get("cookie_expiry"), dict) else {}
            else:
                exp_src = cookie_expiry if isinstance(cookie_expiry, dict) else {}
            exp = {}
            for k, v in exp_src.items():
                if str(k) not in cookies_map:
                    continue
                try:
                    exp[str(k)] = float(v)
                except (TypeError, ValueError):
                    continue
            prof = {
                "cookies": cookies_map,
                "headers": {str(k): str(v) for k, v in (headers or {}).items()},
                "domains": doms,
                "cookie_expiry": exp,
                "note": str(note or "")[:200],
                "updated_at": time.time(),
            }
            data["profiles"][name] = prof
            self._save(data)
        return {"name": name, "cookies": len(prof["cookies"]), "headers": len(prof["headers"]),
                "domains": doms, "cookie_expiry": exp, "updated_at": prof["updated_at"]}

    def delete(self, name):
        name = str(name or "").strip()
        with self._lock:
            data = self._load()
            if data.get("_decrypt_failed"):
                raise ValueError("登录态文件解密失败，拒绝覆盖写入")
            existed = name in data.get("profiles", {})
            data.get("profiles", {}).pop(name, None)
            self._save(data)
        return existed

    def add_audit(self, name, action, host="", note=""):
        """追加凭据使用审计（最多保留 200 条，随档案一起加密存储）。"""
        with self._lock:
            data = self._load()
            if data.get("_decrypt_failed"):
                return False
            audit = list(data.get("audit") or [])
            audit.append({
                "at": time.time(),
                "name": str(name or "")[:64],
                "action": str(action or "")[:32],
                "host": str(host or "")[:120],
                "note": str(note or "")[:200],
            })
            data["audit"] = audit[-200:]
            try:
                self._save(data)
            # silent-except: 审计写入失败不影响主流程
            except (OSError, ValueError):  # noqa: BLE001
                return False
        return True

    def list_audit(self, limit=50):
        try:
            limit = max(1, min(int(limit or 50), 200))
        except (TypeError, ValueError):
            limit = 50
        with self._lock:
            data = self._load()
        if data.get("_decrypt_failed"):
            return []
        audit = list(data.get("audit") or [])
        return list(reversed(audit[-limit:]))
