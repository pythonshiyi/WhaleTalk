"""冻结（PyInstaller）模式下启动插件入口的薄包装。

PyInstaller 打包后 ``sys.executable`` 是 WhaleTalk.exe，不能再像开发模式那样
``python main.py``。宿主会改调 ``WhaleTalk.exe --plugin-worker <entry>``；
web_app.py 在解析命令行前优先进入本模块，以 ``__main__`` 语义执行插件入口。
"""
from __future__ import annotations

import os
import runpy
import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or not str(argv[0]).strip():
        sys.stderr.write("plugin_worker: 缺少插件入口路径\n")
        return 2
    entry = os.path.abspath(str(argv[0]))
    if not os.path.isfile(entry):
        sys.stderr.write(f"plugin_worker: 入口不存在：{entry}\n")
        return 2
    plugin_dir = os.path.dirname(entry)
    if plugin_dir not in sys.path:
        sys.path.insert(0, plugin_dir)
    try:
        runpy.run_path(entry, run_name="__main__")
        return 0
    except SystemExit as e:
        code = e.code
        return int(code) if isinstance(code, int) else (0 if code is None else 1)
    except Exception as e:  # noqa: BLE001 - 子进程入口，异常写 stderr 供宿主日志收集
        import traceback
        traceback.print_exc()
        sys.stderr.write(f"plugin_worker: 插件入口异常：{type(e).__name__}: {e}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
