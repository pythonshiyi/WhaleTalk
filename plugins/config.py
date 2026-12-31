"""插件配置读写 / 迁移 / 动作清单（从 plugin_system.py 拆出的独立域模块）。

对宿主的可变状态（_RUNTIMES/_LOCK/启停进程）在函数内延迟 import plugin_system，
通过 ps.* 动态读取，保持测试 monkeypatch 与门面 re-export 语义不变。
"""
from __future__ import annotations

import copy
import json
import logging
import os
from datetime import datetime

logger = logging.getLogger("whaletalk.plugins")


def _config_defaults(manifest):
    schema = manifest.get("config_schema") if isinstance(manifest.get("config_schema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    out = {}
    for key, meta in props.items():
        if isinstance(meta, dict) and "default" in meta:
            out[str(key)] = copy.deepcopy(meta.get("default"))
    return out


def get_config(plugin_id):
    import plugin_system as ps
    pid = ps._safe_id(plugin_id)
    path = ps.plugin_dir(pid)
    if not os.path.isdir(path):
        return {}
    manifest = ps._read_manifest(path)
    cfg = _config_defaults(manifest)
    cfg_path = os.path.join(ps.plugin_data_dir(pid), "config.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            cfg.update(saved)
    except (OSError, ValueError):  # silent-except: 配置文件缺失/损坏时使用 schema 默认值
        pass
    return cfg


def _config_version(manifest):
    try:
        return max(0, int((manifest or {}).get("config_version") or 0))
    except (TypeError, ValueError, AttributeError):
        return 0


def _schema_props(manifest):
    schema = manifest.get("config_schema") if isinstance((manifest or {}).get("config_schema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    return props if isinstance(props, dict) else {}


def _clamp_config_value(value, meta):
    """按 schema 的 minimum/maximum 钳值。返回 (新值, 是否改动, 原因)。"""
    if not isinstance(meta, dict):
        return value, False, ""
    typ = str(meta.get("type") or meta.get("type", "")).lower()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value, False, ""
    if typ not in ("integer", "number", ""):
        return value, False, ""
    lo = meta.get("minimum", meta.get("min"))
    hi = meta.get("maximum", meta.get("max"))
    new_val, changed, reason = value, False, ""
    if lo is not None:
        try:
            lo_v = float(lo)
            if float(value) < lo_v:
                new_val = int(lo_v) if typ == "integer" or isinstance(lo, int) else lo_v
                changed, reason = True, f"低于下限 {lo}：{value} → {new_val}"
        # silent-except: schema 的 minimum 不是数字时忽略该边界，不阻断其他迁移
        except (TypeError, ValueError):
            pass
    if hi is not None:
        try:
            hi_v = float(hi)
            if float(new_val) > hi_v:
                new_val = int(hi_v) if typ == "integer" or isinstance(hi, int) else hi_v
                changed, reason = True, f"超过上限 {hi}：{value} → {new_val}"
        # silent-except: schema 的 maximum 不是数字时忽略该边界，不阻断其他迁移
        except (TypeError, ValueError):
            pass
    return new_val, changed, reason


def _read_saved_config(plugin_id):
    import plugin_system as ps
    cfg_path = os.path.join(ps.plugin_data_dir(plugin_id), "config.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):  # silent-except: 配置缺失/损坏时按无旧值处理
        return None


def _write_saved_config(plugin_id, cfg):
    import plugin_system as ps
    cfg_path = os.path.join(ps.plugin_data_dir(plugin_id), "config.json")
    try:
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        import persistence
        return bool(persistence.atomic_json_write(cfg_path, cfg, compact=True))
    except Exception as e:  # noqa: BLE001
        logger.warning("写入插件迁移配置失败 %s：%s", plugin_id, e)
        return False


def _migrate_config_locked(plugin_id, manifest, *, source="reload"):
    """按新 manifest 的 config_schema 迁移已保存配置（越界 clamp），写回并记 migration_log。

    返回 {"changes": [...], "config": {...}, "version": int}。
    调用方需持有 ps._LOCK。
    """
    import plugin_system as ps
    version = _config_version(manifest)
    props = _schema_props(manifest)
    saved = _read_saved_config(plugin_id)
    changes = []
    migrated = dict(saved) if isinstance(saved, dict) else {}
    if isinstance(saved, dict):
        for key, val in list(saved.items()):
            meta = props.get(key)
            if not isinstance(meta, dict):
                continue
            new_val, changed, reason = _clamp_config_value(val, meta)
            if changed:
                migrated[key] = new_val
                changes.append({
                    "key": key, "from": val, "to": new_val, "reason": reason,
                    "config_version": version, "source": source,
                    "at": datetime.now().isoformat(timespec="seconds"),
                })
        if changes:
            _write_saved_config(plugin_id, migrated)
    state = ps._load_state()
    entry = dict(state.get(plugin_id) or {}) if isinstance(state.get(plugin_id), dict) else {}
    old_version = entry.get("config_version")
    need_state = bool(changes) or old_version != version
    if need_state:
        if changes:
            log = list(entry.get("migration_log") or [])
            log.extend(changes)
            entry["migration_log"] = log[-50:]
        entry["config_version"] = version
        state[plugin_id] = entry
        ps._save_state(state)
    return {"changes": changes, "config": get_config(plugin_id), "version": version}


def _known_actions(plugin_id, proc=None):
    """插件已注册动作清单（优先运行中进程的 ready 上报，其次 state 中的上次上报）。"""
    import plugin_system as ps
    proc = proc if proc is not None else ps._RUNTIMES.get(plugin_id)
    proc_alive = bool(proc is not None and getattr(proc, "alive", lambda: False)())
    if proc_alive and isinstance(getattr(proc, "ready_info", None), dict):
        acts = proc.ready_info.get("actions")
        if isinstance(acts, list) and acts:
            return [str(a) for a in acts if str(a or "").strip()]
    try:
        entry = ps._load_state().get(plugin_id)
        if isinstance(entry, dict) and isinstance(entry.get("last_actions"), list):
            return [str(a) for a in entry["last_actions"] if str(a or "").strip()]
    # silent-except: 状态读取失败不影响插件信息展示，返回空 action 清单
    except Exception:
        pass
    return []


def _actions_info(plugin_id, proc=None):
    """返回 [{name, description, params}] 动作清单（供 plugin_info / 报错提示使用）。"""
    import plugin_system as ps
    proc = proc if proc is not None else ps._RUNTIMES.get(plugin_id)
    names = _known_actions(plugin_id, proc)
    meta = {}
    proc_alive = bool(proc is not None and getattr(proc, "alive", lambda: False)())
    if proc_alive and isinstance(getattr(proc, "ready_info", None), dict):
        raw = proc.ready_info.get("action_meta")
        if isinstance(raw, dict):
            meta = raw
    if not meta:
        try:
            entry = ps._load_state().get(plugin_id)
            if isinstance(entry, dict) and isinstance(entry.get("last_action_meta"), dict):
                meta = entry["last_action_meta"]
        except Exception:  # noqa: BLE001
            meta = {}
    out = []
    for name in names:
        m = meta.get(name) if isinstance(meta, dict) else None
        m = m if isinstance(m, dict) else {}
        out.append({
            "name": name,
            "description": str(m.get("description") or "")[:200],
            "params": list(m.get("params") or [])[:20] if isinstance(m.get("params"), list) else [],
        })
    return out


def _check_config_value(value, schema):
    typ = str((schema or {}).get("type") or "").lower()
    if typ == "boolean":
        return isinstance(value, bool)
    if typ == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if typ == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if typ == "string":
        return isinstance(value, str)
    if typ == "array":
        return isinstance(value, list)
    if typ == "object":
        return isinstance(value, dict)
    return True


def set_config(plugin_id, values):
    import plugin_system as ps
    pid = ps._safe_id(plugin_id)
    p = ps.plugin_dir(pid)
    if not os.path.isdir(p):
        return {"ok": False, "error": f"插件不存在：{pid}"}
    manifest = ps._read_manifest(p)
    schema = manifest.get("config_schema") if isinstance(manifest.get("config_schema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    if not isinstance(values, dict):
        return {"ok": False, "error": "config 必须是对象"}
    current = get_config(pid)
    next_cfg = dict(current)
    for key, value in values.items():
        if props and key not in props:
            return {"ok": False, "error": f"未知配置项：{key}"}
        if key in props and not _check_config_value(value, props[key]):
            return {"ok": False, "error": f"配置项 {key} 类型不符"}
        next_cfg[key] = value
    cfg_path = os.path.join(ps.plugin_data_dir(pid), "config.json")
    try:
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        import persistence
        if not persistence.atomic_json_write(cfg_path, next_cfg, compact=True):
            return {"ok": False, "error": "配置写入失败"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"配置写入失败：{e}"}
    # 运行中插件重启以应用新配置（能力包/无进程插件无需）
    if ps._is_enabled(pid) and ps.runtime_spec(manifest)["mode"] in ("worker", "oneshot"):
        with ps._LOCK:
            ps._stop_runtime_locked(pid)
            if ps.runtime_spec(manifest)["mode"] == "worker":
                ps._start_worker_locked(pid, manifest, p)
    return {"ok": True, "config": get_config(pid), "plugin": ps.plugin_info(pid)}
