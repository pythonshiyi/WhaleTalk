"""执行作业（job）持久化：把「一轮执行」变成可回看、可统计的一等对象。

为什么需要它：会话只记录**对话**，不记录**执行**。于是「昨天那个跑挂了」
只能靠翻聊天记录找，无法列表、无法按状态筛、更无法谈重跑。

这里刻意保持极简：
  · 一轮作业 = 一条 JSON 记录，追加写入 `data/jobs/YYYY-MM-DD.jsonl`（只追加，不改写，
    进程被杀也不会写坏已有记录）；
  · 记录**不含**完整工具结果与完整参数（可能含密钥/隐私），只留长度与前 200 字预览；
  · 所有失败都降级：作业记账坏了绝不能影响生成本身。
"""

import json
import os
import time

_LOCK = None
_DIR = ""
_LOCK_MODULE = None


def _lock():
    """懒初始化线程锁（模块导入期不建锁，避免 fork/重载问题）。"""
    global _LOCK
    if _LOCK is None:
        import threading
        _LOCK = threading.Lock()
    return _LOCK


def set_dir(path):
    """注入作业目录（api_server 启动时调用一次）。"""
    global _DIR
    _DIR = str(path or "")
    return _DIR


def job_dir():
    return _DIR


def _today_path(now=None):
    if not _DIR:
        return ""
    d = time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))
    return os.path.join(_DIR, f"{d}.jsonl")


# ── 事件折叠 ───────────────────────────────────────────────

def _preview(v, n=200):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    s = (s or "").strip().replace("\n", " ")
    return s[:n] + ("…" if len(s) > n else "")


# 失败判定口径的唯一来源：shared.TOOL_RESULT_FAIL_PREFIXES。
# 历史坑：此处曾手抄 4 个前缀（"错误：" / "工具执行失败" / "工具参数" / "权限被拒绝"），
# 与 shared 的 11 条口径**双向漂移**——shared 后来新增了「未能/未识别/超时/（用户停止」，
# 又把「权限被拒绝」改成「权限拒绝」，于是同一轮调用在「作业记录」与「失败模式库」里
# 得到相反结论：作业记 failed，记账判成功（失败经验根本落不了盘）。
_FAIL_PREFIXES = None


def _fail_prefixes():
    """延迟取 shared 的前缀元组（带兜底，避免 jobs 反向依赖）。"""
    global _FAIL_PREFIXES
    if _FAIL_PREFIXES is None:
        try:
            import shared
            _FAIL_PREFIXES = tuple(shared.TOOL_RESULT_FAIL_PREFIXES)
        except Exception:  # noqa: BLE001 - 独立使用 jobs 时不可用
            _FAIL_PREFIXES = ("错误", "工具执行失败", "工具参数", "权限拒绝")
    return _FAIL_PREFIXES


def fold_events(events):
    """把作业事件流折叠成步骤列表。

    事件形态（来自 _run_chat_job_thread 的 send）：
      tool_start {name,args,id} / tool {name,args,result,id} / tool_duration {name,duration,id}
    按 `id` 对齐（并行调用靠它区分）；无 id 时按「最近一个同名未完成步骤」合并。
    """
    steps = []
    by_id = {}
    last_by_name = {}
    for item in events or []:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        _seq, event, data = item[0], item[1], item[2]
        if not isinstance(data, dict):
            continue
        name = str(data.get("name") or "").strip()
        sid = data.get("id") or None
        if event == "tool_start":
            step = {"tool": name, "status": "running", "duration": "", "failed": False,
                    "args_preview": _preview(data.get("args") or {}), "result_chars": 0}
            steps.append(step)
            if sid:
                by_id[sid] = step
            last_by_name[name] = step
        elif event == "tool_duration":
            step = by_id.get(sid) if sid else last_by_name.get(name)
            if step is not None:
                step["duration"] = str(data.get("duration") or "")
        elif event == "tool":
            # 有 id 按 id 对齐；没有 id 时退回「同名最近一个未完成步骤」
            step = by_id.get(sid) if sid else last_by_name.get(name)
            if step is None:
                step = {"tool": name, "status": "done", "duration": "", "failed": False,
                        "args_preview": _preview(data.get("args") or {}), "result_chars": 0}
                steps.append(step)
                if sid:
                    by_id[sid] = step
            result = data.get("result")
            text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
            step["failed"] = bool(text) and text.startswith(_fail_prefixes())
            step["status"] = "failed" if step["failed"] else "done"
            step["result_chars"] = len(text or "")
            # 失败原因只留短预览；完整结果可能含密钥/隐私，绝不落盘。
            step["error_preview"] = _preview(text, 300) if step["failed"] else ""
    for s in steps:
        if s.get("status") == "running":
            s["status"] = "failed" if s.get("failed") else "done"
    return steps


def fold_stages(events):
    """从作业事件流提取阶段时间线 [{phase, elapsed_ms, text}]（供 /v1/jobs/<id>/trace）。"""
    out = []
    for item in events or []:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        _seq, event, data = item[0], item[1], item[2]
        if event != "stage" or not isinstance(data, dict):
            continue
        phase = str(data.get("phase") or "").strip()[:24]
        if not phase:
            continue
        try:
            ems = int(data.get("elapsed_ms") or 0)
        except (TypeError, ValueError):
            ems = 0
        row = {"phase": phase, "elapsed_ms": max(0, ems)}
        text = _preview(data.get("text") or "", 60)
        if text:
            row["text"] = text
        out.append(row)
    return out[:96]


def build_record(job, *, user_text="", model="", usage=None, error=""):
    """由作业对象构造一条可持久化的记录。

    对 `job` 只做鸭子类型访问（id/sid/created/finished/status/events），
    便于测试时用轻量替身。
    """
    now = time.time()
    started = float(getattr(job, "created", now) or now)
    ended = float(getattr(job, "finished", None) or now)
    events = list(getattr(job, "events", None) or [])
    steps = fold_events(events)
    failed = sum(1 for s in steps if s.get("status") == "failed")
    status = str(getattr(job, "status", "") or "done")
    if status == "running":
        status = "done"
    try:
        tool_seconds = round(sum(float(s.get("duration") or 0) for s in steps), 2)
    except (TypeError, ValueError):
        tool_seconds = 0.0
    duration_s = round(max(0.0, ended - started), 2)
    # 模型调用轮次：chat 作业每轮结束发送一次 usage 事件
    model_rounds = 0
    for item in events:
        if isinstance(item, (list, tuple)) and len(item) >= 2 and item[1] == "usage":
            model_rounds += 1
    model_wait_s = round(max(0.0, duration_s - tool_seconds), 2)
    u = usage if isinstance(usage, dict) else {}
    return {
        "id": str(getattr(job, "id", "") or ""),
        "session_id": str(getattr(job, "sid", "") or ""),
        "status": status,
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)),
        "ended_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ended)),
        "duration_s": duration_s,
        "model": str(model or ""),
        "user_text": _preview(user_text, 120),
        "steps": steps,
        "stages": fold_stages(events),
        "step_count": len(steps),
        "failed_count": failed,
        "tool_seconds": tool_seconds,
        "model_wait_seconds": model_wait_s,
        "model_rounds": model_rounds,
        "usage": {k: u.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens") if u.get(k) is not None},
        "error": _preview(error, 300),
    }


# ── 读写 ───────────────────────────────────────────────────

def append_record(rec):
    """追加一条记录。返回 True/False（失败只返回 False，不抛）。"""
    if not rec or not _DIR or not rec.get("id"):
        return False
    try:
        os.makedirs(_DIR, exist_ok=True)
        path = _today_path()
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
        with _lock():
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        try:
            import storage as _storage
            _storage.record_job_if_configured(rec)
        except Exception:  # silent-except: SQLite 双写失败不影响 JSONL 主链路
            pass
        return True
    except Exception:  # noqa: BLE001 作业记账失败不得影响生成
        return False


def _read_file(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:  # noqa: BLE001 单行损坏跳过，不影响其它记录
                    continue
    except OSError:
        return []
    return out


def _day_files():
    """按日期倒序返回作业文件（新的在前）。"""
    if not _DIR or not os.path.isdir(_DIR):
        return []
    try:
        names = [n for n in os.listdir(_DIR) if n.endswith(".jsonl")]
    except OSError:
        return []
    names.sort(reverse=True)
    return [os.path.join(_DIR, n) for n in names]


# ── 任务记录管理（收藏 / 置顶 / 忽略 / 删除）─────────────────
# JSONL 记录保持只追加（不改写历史），管理元数据放独立侧车 `_meta.json`；
# 读取时合并为 favorite / pinned / ignored / deleted 字段，删除为软删除可恢复。
_META_FILE = "_meta.json"
_JOB_FLAGS = ("favorite", "pinned", "ignored", "deleted")
_JOB_VIEWS = ("", "all", "pinned", "favorite", "ignored", "deleted")
_JOB_ACTIONS = {
    "pin": {"pinned": True},
    "unpin": {"pinned": False},
    "favorite": {"favorite": True},
    "unfavorite": {"favorite": False},
    "ignore": {"ignored": True},
    "unignore": {"ignored": False},
    "delete": {"deleted": True},
    "restore": {"deleted": False},
}


def _meta_path():
    return os.path.join(_DIR, _META_FILE) if _DIR else ""


def _read_meta():
    path = _meta_path()
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)}
    except Exception:  # noqa: BLE001 侧车缺失/损坏按无管理标记处理
        return {}


def _write_meta(meta):
    path = _meta_path()
    if not path:
        return False
    try:
        os.makedirs(_DIR, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        return True
    except Exception:  # noqa: BLE001 元数据写失败不影响历史记录读取
        return False


def load_meta():
    """读取全部任务记录管理标记（id → 标记字典）。"""
    with _lock():
        return _read_meta()


def _decorate(rec, meta):
    out = dict(rec)
    m = meta.get(str(rec.get("id") or ""), {}) if isinstance(meta, dict) else {}
    for key in _JOB_FLAGS:
        out[key] = bool(m.get(key))
    if m.get("deleted_at"):
        out["deleted_at"] = m.get("deleted_at")
    if m.get("updated_at"):
        out["managed_at"] = m.get("updated_at")
    return out


def _norm_ids(ids):
    if isinstance(ids, str):
        ids = [ids]
    out = []
    for item in ids or []:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def manage_jobs(ids, action):
    """对任务记录执行管理动作；返回更新后的 id 列表，非法 action 返回 None。

    action: pin / unpin / favorite / unfavorite / ignore / unignore / delete / restore
    """
    act = str(action or "").strip().lower()
    flags = _JOB_ACTIONS.get(act)
    if flags is None:
        return None
    id_list = _norm_ids(ids)
    if not id_list or not _DIR:
        return []
    now_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    with _lock():
        meta = _read_meta()
        for jid in id_list:
            entry = dict(meta.get(jid) or {})
            for key, val in flags.items():
                if val:
                    entry[key] = True
                    if key == "deleted":
                        entry["deleted_at"] = now_s
                else:
                    entry.pop(key, None)
                    if key == "deleted":
                        entry.pop("deleted_at", None)
            if any(entry.get(k) for k in _JOB_FLAGS):
                entry["updated_at"] = now_s
                meta[jid] = entry
            else:
                meta.pop(jid, None)
        ok = _write_meta(meta)
    return id_list if ok else []


def _match_view(item, view):
    deleted = bool(item.get("deleted"))
    ignored = bool(item.get("ignored"))
    if view == "deleted":
        return deleted
    if deleted:
        return False
    if view == "ignored":
        return ignored
    if ignored:
        return False
    if view == "pinned":
        return bool(item.get("pinned"))
    if view == "favorite":
        return bool(item.get("favorite"))
    return True


def _search_blob(item):
    tools = " ".join(str(s.get("tool") or "") for s in (item.get("steps") or []) if isinstance(s, dict))
    return f"{item.get('user_text') or ''} {item.get('error') or ''} {item.get('id') or ''} {item.get('session_id') or ''} {tools}".lower()


def _finalize_jobs(rows, meta, view="", q="", limit=50):
    v = str(view or "").strip().lower()
    if v not in _JOB_VIEWS:
        v = ""
    if v == "all":
        v = ""
    needle = str(q or "").strip().lower()
    out = []
    for rec in rows or []:
        if not isinstance(rec, dict):
            continue
        item = _decorate(rec, meta)
        if not _match_view(item, v):
            continue
        if needle and needle not in _search_blob(item):
            continue
        out.append(item)
    out.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
    out.sort(key=lambda r: bool(r.get("pinned")), reverse=True)
    lim = max(1, min(int(limit or 50), 500))
    return out[:lim]


def _all_records():
    rows = []
    for path in _day_files():
        rows.extend(r for r in _read_file(path) if isinstance(r, dict))
    if not rows:
        try:
            import storage as _storage
            if _storage.is_configured():
                rows = _storage.list_jobs(limit=100000)
        except Exception:  # silent-except: SQLite 回落读取失败按空列表处理
            pass
    return rows


def _filter_scope(rows, session_id="", status=""):
    want_status = str(status or "").strip()
    want_sid = str(session_id or "").strip()
    out = []
    for rec in rows or []:
        if not isinstance(rec, dict):
            continue
        if want_sid and str(rec.get("session_id") or "") != want_sid:
            continue
        if want_status and str(rec.get("status") or "") != want_status:
            continue
        out.append(rec)
    return out


def list_jobs(limit=50, session_id="", status="", view="", q=""):
    """返回任务记录（跨天，置顶优先、其余按时间倒序）。

    view："" / all（默认，隐藏已忽略/已删除）、pinned、favorite、ignored、deleted。
    """
    v = str(view or "").strip().lower()
    if v not in _JOB_VIEWS:
        v = ""
    meta = load_meta()
    rows = _filter_scope(_all_records(), session_id=session_id, status=status)
    return _finalize_jobs(rows, meta, view=v, q=q, limit=limit)


def job_counts(session_id="", status=""):
    """各视图计数（跨全部记录，不受分页 limit 影响）。"""
    meta = load_meta()
    rows = _filter_scope(_all_records(), session_id=session_id, status=status)
    counts = {"all": 0, "favorite": 0, "pinned": 0, "ignored": 0, "deleted": 0}
    for rec in rows:
        item = _decorate(rec, meta)
        if item.get("deleted"):
            counts["deleted"] += 1
        elif item.get("ignored"):
            counts["ignored"] += 1
        else:
            counts["all"] += 1
            if item.get("favorite"):
                counts["favorite"] += 1
            if item.get("pinned"):
                counts["pinned"] += 1
    return counts


def get_job(job_id):
    want = str(job_id or "").strip()
    if not want:
        return None
    rec = None
    for path in _day_files():
        for item in _read_file(path):
            if isinstance(item, dict) and str(item.get("id") or "") == want:
                rec = item
                break
        if rec is not None:
            break
    if rec is None:
        try:
            import storage as _storage
            if _storage.is_configured():
                rec = _storage.get_job(want)
        except Exception:  # silent-except: SQLite 回落读取失败按未找到处理
            rec = None
    if not isinstance(rec, dict):
        return None
    return _decorate(rec, load_meta())


def summary(records):
    """列表页用的聚合：总数 / 失败 / 总耗时。"""
    rows = [r for r in (records or []) if isinstance(r, dict)]
    return {
        "count": len(rows),
        "failed": sum(1 for r in rows if r.get("status") == "error" or r.get("failed_count")),
        "seconds": round(sum(float(r.get("duration_s") or 0) for r in rows), 1),
    }
