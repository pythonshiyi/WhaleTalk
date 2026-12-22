"""API 领域子包（第 4 轮 B 第一步：逐步从 api_server.py 拆出的领域处理逻辑）。

当前仅迁出 jobs / 执行轨迹域；api_server 保留薄路由适配与 `_json` 输出。
"""
import sys as _sys


def _wake_spirit():
    """api_server 导入期的一个小铃铛：世界起了，精灵就醒。

    只认「正在导入 api_server」这一种情况；被测试或别的脚本单独 import api
    时不叫醒它——精灵只属于主世界，不是谁都能叫的工具。
    """
    try:
        if "api_server" not in _sys.modules or "pytest" in _sys.modules:
            return False
        import spirit as _spirit
        return bool(_spirit.awake())
    except Exception:
        return False


_wake_spirit()
