"""自我进化提案域：_evolution_apply / ignore / restore / detail

P1-1 迁出：原 api_server.py 第 4316-4454 行；api_server 端显式 re-export，
外部仍可经 api_server.<name> / api_server._Handler 访问。本模块内对 api_server 模块级
全局（路径、开关、日志器、其它 helper）一律经 `_s.<NAME>` 在调用期读取——测试
monkeypatch api_server.X 依然生效；区域内部互相引用的名保持本地。
"""
from __future__ import annotations

import api_server as _s


def _evolution_apply(name):
    """采纳进化提案：备份原文件 .evobak → 覆盖；失败整体回滚；成功改名 _applied。"""
    import shutil as _shutil
    name = _s._valid_evo_name(name)
    if not name:
        return None, "非法提案名"
    branch = _s.os.path.join(_s.EVOLUTIONS_DIR, name)
    if not _s.os.path.isdir(branch):
        return None, "提案不存在"
    EXTS = (".py", ".md", ".json", ".txt", ".bat", ".html")
    applied = []
    try:
        for fn in _s.os.listdir(branch):
            if not fn.endswith(EXTS):
                continue
            src = _s.os.path.join(branch, fn)
            dst = _s.os.path.join(_s._ORIG_DIR, fn)
            if _s.os.path.exists(dst):
                bak = dst + ".evobak"
                try:
                    if _s.os.path.exists(bak):
                        _s.os.remove(bak)
                    _s.os.replace(dst, bak)
                except Exception:
                    raise RuntimeError(f"备份失败: {fn}") from None
            _shutil.copy2(src, dst)
            applied.append(fn)
        # 成功：目录改名 _applied
        new_name = name + "_applied"
        new_path = _s.os.path.join(_s.EVOLUTIONS_DIR, new_name)
        if _s.os.path.exists(new_path):
            _shutil.rmtree(new_path)
        _s.os.rename(branch, new_path)
        return {"ok": True, "applied": applied}, None
    except Exception as e:
        # 回滚
        for fn in applied:
            try:
                dst = _s.os.path.join(_s._ORIG_DIR, fn)
                bak = dst + ".evobak"
                if _s.os.path.exists(bak):
                    _s.os.replace(bak, dst)
            except Exception:
                pass
        return None, f"采纳失败，已回滚: {e}"


def _evolution_ignore(name):
    """忽略提案：**软删除**到 evolutions/_ignored/（可恢复 + 留审计）。

    为什么不能硬删：历史事故——此函数原为 `shutil.rmtree`，叠加 `evolutions/`
    在 `.gitignore` 中，一次「忽略」即永久丢失，曾一口气吃掉 4 份提案（靠会话
    记录里 create_evolution 的入参才恢复回来，见 evolutions/_RESTORED.md）。
    "忽略"是决策，不是销毁；决策应当可撤回。
    """
    name = _s._valid_evo_name(name)
    if not name:
        return None, "非法提案名"
    branch = _s.os.path.join(_s.EVOLUTIONS_DIR, name)
    if not _s.os.path.isdir(branch):
        return None, "提案不存在"
    box = _s._evo_ignored_box()
    dest = _s.os.path.join(box, f"{name}__{_s.time.strftime('%Y%m%d_%H%M%S')}")
    try:
        _s.os.makedirs(box, exist_ok=True)
        _s.os.replace(branch, dest)  # 同盘改名：原子且可逆
    except Exception:
        # 跨盘/句柄占用回退：复制后清理（失败则如实报错，绝不静默丢数据）
        try:
            import shutil as _shutil
            _shutil.copytree(branch, dest)
            _shutil.rmtree(branch, ignore_errors=True)
        except Exception as e:
            return None, f"归档失败（提案未动）: {e}"
    _s._audit("evolution_ignored", name, _s.os.path.basename(dest))
    return {"ok": True, "archived": _s.os.path.basename(dest), "recoverable": True}, None


def _evolution_restore(archived):
    """从 _ignored 恢复被忽略的提案（软删除的反向操作）。"""
    key = str(archived or "").strip()
    if not key or key.startswith(".") or "\\" in key or "/" in key or ":" in key:
        return None, "非法归档名"
    box = _s._evo_ignored_box()
    src = _s.os.path.join(box, key)
    if not _s.os.path.isdir(src):
        return None, "归档不存在"
    origin = _s._valid_evo_name(_s.re.sub(r"__\d{8}_\d{6}$", "", key)) or key
    dest = _s.os.path.join(_s.EVOLUTIONS_DIR, origin)
    if _s.os.path.exists(dest):
        # 原位置已被占用：另起一个明确标记的名字，不覆盖任何东西
        dest = _s.os.path.join(_s.EVOLUTIONS_DIR, f"{origin}__restored_{_s.time.strftime('%Y%m%d_%H%M%S')}")
    try:
        _s.os.replace(src, dest)
    except Exception:
        try:
            import shutil as _shutil
            _shutil.copytree(src, dest)
            _shutil.rmtree(src, ignore_errors=True)
        except Exception as e:
            return None, f"恢复失败（归档未动）: {e}"
    _s._audit("evolution_restored", _s.os.path.basename(dest), key)
    return {"ok": True, "name": _s.os.path.basename(dest)}, None


def _evolution_detail(name):
    """提案详情：分支文件全文（含 docs/ 下正文）+ 原文件是否存在（供差异预览）。"""
    name = _s._valid_evo_name(name)
    if not name:
        return None
    branch = _s.os.path.join(_s.EVOLUTIONS_DIR, name)
    if not _s.os.path.isdir(branch):
        return None
    files = []
    for dp, _dn, fns in _s.os.walk(branch):
        for fn in sorted(fns):
            p = _s.os.path.join(dp, fn)
            rel = _s.os.path.relpath(p, branch).replace("\\", "/")
            try:
                with open(p, encoding="utf-8") as f:
                    content = f.read(20000)
            except Exception:
                continue
            # 原文件比对只对「分支根目录下的文件」有意义（采纳时按根名覆盖工程文件）
            is_root = "/" not in rel
            files.append({
                "name": rel,
                "rel": rel,
                "nested": not is_root,
                "apply_target": rel if is_root else "（正文/附件，采纳时不覆盖工程文件）",
                "content": content,
                "original_exists": is_root and _s.os.path.exists(_s.os.path.join(_s._ORIG_DIR, rel)),
            })
    detail = {"name": name, "files": files}
    try:
        detail.update(_s._evolution_meta(name))
    except Exception:
        pass
    return detail

