"""插件 API 动作分发（从 plugin_system.py 拆出的独立域模块）。

``api_list`` / ``api_action`` 是 /v1/plugins* 路由与 CLI 的统一后端入口；
对宿主生命周期函数全部经 ``ps.*`` 延迟访问，避免循环导入并保持测试 monkeypatch 语义。
"""
from __future__ import annotations

import logging

logger = logging.getLogger("whaletalk.plugins")


def api_list():
    import plugin_system as ps
    plugins = ps.list_installed()
    return {"ok": True, "plugins": plugins, "root": ps.plugins_root(),
            "count": len(plugins), "host_services": ps.host_services()}


def api_action(body):
    """处理 /v1/plugins/action 的统一请求体。"""
    import plugin_system as ps
    if not isinstance(body, dict):
        return {"ok": False, "error": "请求体必须是 JSON 对象"}
    pid = str(body.get("plugin_id") or body.get("id") or "").strip()
    action = str(body.get("action") or "").strip().lower()
    try:
        if action in ("check_updates", "check_update"):
            return ps.check_plugin_updates(index_url=str(body.get("index_url") or ""),
                                           public_key=str(body.get("public_key") or ""))
        if not pid:
            return {"ok": False, "error": "缺少 plugin_id"}
        if action in ("update", "upgrade"):
            return ps.update_plugin(pid, index_url=str(body.get("index_url") or ""),
                                    public_key=str(body.get("public_key") or ""))
        if action == "enable":
            return ps.enable_plugin(pid)
        if action == "disable":
            return ps.disable_plugin(pid)
        if action in ("pin", "unpin"):
            return ps.set_plugin_pinned(pid, action == "pin")
        if action == "set_pinned":
            return ps.set_plugin_pinned(pid, bool(body.get("pinned", True)))
        if action == "start":
            return ps.start_plugin(pid)
        if action == "stop":
            return ps.stop_plugin(pid)
        if action == "reload":
            return ps.reload_plugin(pid)
        if action == "uninstall":
            if body.get("confirm") is not True:
                return {"ok": False, "error": "卸载是破坏性操作：需要显式传 confirm=true（默认删除私有数据，删除前自动备份到 data/backups/plugin_data/）"}
            return ps.uninstall_plugin(pid, keep_data=bool(body.get("keep_data")))
        if action == "config":
            cfg = body.get("config") if isinstance(body.get("config"), dict) else body.get("values")
            return ps.set_config(pid, cfg if isinstance(cfg, dict) else {})
        if action == "invoke":
            call_action = body.get("call_action") or body.get("call") or body.get("trigger_action") or ""
            args = body.get("args") if isinstance(body.get("args"), dict) else {}
            return ps.invoke(pid, call_action or None, args, trigger="api")
        if action == "export":
            return ps.export_plugin(pid)
        if action == "info":
            info = ps.plugin_info(pid)
            return ({"ok": True, "plugin": info} if info else {"ok": False, "error": f"插件不存在：{pid}"})
        if action in ("doctor", "diagnose"):
            return ps.plugin_doctor(pid, smoke=bool(body.get("smoke")))
        if action in ("install_deps", "deps"):
            return ps.install_dependencies(pid)
        if action in ("jobs", "list_jobs"):
            return {"ok": True, "jobs": ps.plugin_jobs(pid, limit=int(body.get("limit") or 50))}
        if action in ("cancel_job", "job_cancel"):
            return ps.cancel_plugin_job(pid, job_id=body.get("job_id"), kind=body.get("kind"))
        if action in ("resume_job", "job_resume"):
            return ps.resume_plugin_job(pid, body.get("job_id"), timeout=body.get("timeout"))
        if action in ("resume_unfinished", "resume_jobs"):
            return ps.resume_unfinished_jobs(pid, timeout=body.get("timeout"))
        return {"ok": False, "error": f"未知插件操作：{action}（enable/disable/start/stop/reload/uninstall/config/invoke/export/info/pin/unpin/doctor/install_deps/jobs/cancel_job/resume_job/resume_unfinished/check_updates/update）"}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.exception("插件操作失败 %s %s", pid, action)
        return {"ok": False, "error": str(e)}
