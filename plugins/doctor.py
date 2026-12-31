"""插件体检（doctor）：静态校验 + 依赖检查 + 可选真实 smoke 动作调用。

面向 AI 许愿生成/调试闭环：create_plugin / plugin_manage(action="doctor") 返回
结构化诊断，模型可据此直接修复（缺依赖、入口缺失、动作报错、配置不合法等）。
不修改插件状态（除非 smoke 调用会启动 worker——与未启用时调用动作行为一致）。
"""
from __future__ import annotations

import os
from typing import Any, Dict, List


def _pick_smoke_action(manifest: Dict[str, Any], info: Dict[str, Any]) -> tuple:
    """选 smoke 动作：manifest.selftest 优先，其次第一个 command/event 触发器，最后首个 action。"""
    selftest = manifest.get("selftest") if isinstance(manifest.get("selftest"), dict) else {}
    if selftest.get("action"):
        args = selftest.get("args") if isinstance(selftest.get("args"), dict) else {}
        return str(selftest.get("action")), args
    for t in (info.get("triggers") or []):
        if isinstance(t, dict) and t.get("type") in ("command", "event") and t.get("action"):
            return str(t.get("action")), {}
    for a in (info.get("actions") or []):
        if isinstance(a, dict) and a.get("name") and not str(a.get("name")).startswith("__"):
            return str(a.get("name")), {}
    return "", {}


def doctor(plugin_id: str, *, smoke: bool = False) -> Dict[str, Any]:
    import plugin_system as ps
    checks: List[Dict[str, Any]] = []
    errors: List[str] = []
    warnings: List[str] = []

    def add(name: str, ok: bool, detail: str = "", *, error: bool = True):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail or "")})
        if not ok:
            (errors if error else warnings).append(f"{name}: {detail}" if detail else name)

    try:
        pid = ps._safe_id(plugin_id)
    except ValueError as e:
        return {"ok": False, "plugin_id": str(plugin_id), "checks": [], "errors": [str(e)],
                "warnings": [], "can_fix": False}

    p = ps.plugin_dir(pid)
    if not os.path.isdir(p):
        return {"ok": False, "plugin_id": pid, "checks": [{"name": "installed", "ok": False, "detail": "插件未安装"}],
                "errors": [f"插件不存在：{pid}"], "warnings": [], "can_fix": False}

    try:
        manifest = ps._read_manifest(p)
    except (OSError, ValueError) as e:
        return {"ok": False, "plugin_id": pid,
                "checks": [{"name": "manifest.read", "ok": False, "detail": str(e)}],
                "errors": [f"manifest 读取失败：{e}"], "warnings": [], "can_fix": False}
    add("manifest.read", True)

    ok_v, errs_v, _man = ps.validate_plugin_dir(p)
    add("manifest.validate", ok_v, "；".join(errs_v))
    info = ps.plugin_info(pid) or {}

    spec = ps.runtime_spec(manifest)
    if spec.get("mode") in ("worker", "oneshot"):
        entry = os.path.join(p, *str(spec.get("entry") or "main.py").split("/"))
        add("runtime.entry", os.path.isfile(entry), str(spec.get("entry") or "main.py"))
        add("runtime.actions", bool(info.get("actions")) or bool(manifest.get("triggers"))
            or bool(ps._capabilities_of(manifest)),
            "未发现任何触发器/贡献能力/动作（插件安装后不会响应任何调用）", error=False)
    else:
        add("runtime.mode", True, "none（仅声明/工具贡献）")

    ui = manifest.get("ui") if isinstance(manifest.get("ui"), dict) else None
    if ui and ui.get("entry"):
        ui_path = os.path.join(p, *str(ui.get("entry")).replace("\\", "/").split("/"))
        add("ui.entry", os.path.isfile(ui_path), str(ui.get("entry")))

    deps = ps.manifest_dependencies(manifest)
    if deps:
        missing = ps.missing_dependencies(manifest)
        add("dependencies", not missing,
            ("缺少依赖：" + "、".join(missing)) if missing else f"已满足 {len(deps)} 项")
    else:
        add("dependencies", True, "无声明依赖", error=False)

    status = str(info.get("status") or "")
    if status in ("invalid", "error"):
        add("status", False, f"{status}：{info.get('last_error') or '；'.join(info.get('errors') or [])}")
    else:
        add("status", True, status)

    result: Dict[str, Any] = {
        "ok": not errors,
        "plugin_id": pid,
        "status": status,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "dependencies": deps,
        "missing_dependencies": ps.missing_dependencies(manifest) if deps else [],
        "events": [{"id": t.get("id"), "topic": t.get("topic")} for t in (info.get("triggers") or [])
                   if isinstance(t, dict) and t.get("type") == "event"],
        "can_fix": bool(ps.missing_dependencies(manifest)) if deps else False,
        "next_actions": [],
    }
    if deps and result["missing_dependencies"]:
        result["next_actions"].append("plugin_manage(action='install_deps', plugin_id='%s')" % pid)

    if smoke:
        action, smoke_args = _pick_smoke_action(manifest, info)
        if not action:
            add("smoke", False, "没有可调用的 action（可在 manifest.selftest 指定 selftest.action）", error=False)
            result["smoke"] = {"ok": False, "skipped": True, "error": "没有可调用的 action"}
        else:
            if bool(info.get("enabled")) is False:
                result["smoke"] = {"ok": False, "action": action, "skipped": True,
                                   "error": "插件已停用，先 enable 再 smoke"}
                add("smoke", False, result["smoke"]["error"], error=False)
            else:
                res = ps.invoke(pid, action, smoke_args, trigger="doctor")
                ok_smoke = bool(res.get("ok"))
                result["smoke"] = {
                    "ok": ok_smoke, "action": action, "args": smoke_args,
                    "result": res.get("result", "") if ok_smoke else "",
                    "error": "" if ok_smoke else str(res.get("error") or ""),
                    "duration_ms": res.get("duration_ms", 0),
                }
                add("smoke", ok_smoke, "" if ok_smoke else f"动作 {action} 失败：{res.get('error') or ''}")
        result["ok"] = not errors
        result["errors"] = errors
    return result
