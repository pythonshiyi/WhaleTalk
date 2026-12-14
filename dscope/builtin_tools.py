"""内置工具集：安全、无外发、可离线。

刻意不放 shell / 写文件 / 联网写操作——默认最小权限；要加能力请显式 register。
"""

from __future__ import annotations

import ast
import math
import operator
import datetime as _dt
import re
from typing import Any

from .tools import ToolRegistry

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_ALLOWED_FUNCS: dict[str, Any] = {
    "abs": abs, "round": round, "min": min, "max": max, "sum": sum,
    "sqrt": math.sqrt, "log": math.log, "log10": math.log10, "exp": math.exp,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "pi": math.pi, "e": math.e,
}


def safe_eval(expr: str) -> float:
    """AST 白名单求值：不用 eval，只放行四则/幂/常见数学函数。"""
    def _ev(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            return _BIN_OPS[type(node.op)](_ev(node.left), _ev(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = _ev(node.operand)
            return v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.Name) and node.id in _ALLOWED_FUNCS:
            return _ALLOWED_FUNCS[node.id]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _ALLOWED_FUNCS:
            return _ALLOWED_FUNCS[node.func.id](*[_ev(a) for a in node.args])
        raise ValueError(f"不支持的表达式片段: {ast.dump(node)[:60]}")

    tree = ast.parse(expr, mode="eval")
    return _ev(tree.body)


def _word_count(text: str) -> dict[str, Any]:
    total = len(text)
    no_space = len(re.sub(r"\s", "", text))
    han = len(re.findall(r"[\u4e00-\u9fff]", text))
    words = len(re.findall(r"[A-Za-z][A-Za-z'-]*", text))
    lines = text.count("\n") + 1 if text else 0
    return {
        "total_chars": total,
        "non_space_chars": no_space,
        "han_chars": han,
        "english_words": words,
        "lines": lines,
    }


def build_default_registry(now_func=None) -> ToolRegistry:
    reg = ToolRegistry()

    reg.register(
        "calculator",
        "计算数学表达式，支持 + - * / // % ** 与 sqrt/log/sin/cos 等函数。需要精确算术时用它。",
        {
            "type": "object",
            "properties": {"expression": {"type": "string", "description": "如 (3+4)*2 或 sqrt(2)"}},
            "required": ["expression"],
        },
        lambda expression: {"expression": expression, "result": safe_eval(expression)},
    )

    reg.register(
        "now",
        "获取当前本地日期时间与时区。涉及「今天/现在/多久之后」的问题必须先调用。",
        {"type": "object", "properties": {}},
        lambda: (now_func() if now_func
                 else _dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")),
    )

    reg.register(
        "word_count",
        "统计文本字数：总字符、去空白字符、中文汉字数、英文单词数、行数。",
        {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "待统计文本"}},
            "required": ["text"],
        },
        _word_count,
    )

    reg.register(
        "text_stats_upper",
        "把文本转成大写并返回长度（演示并行小任务的占位工具）。",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        lambda text: {"upper": text.upper(), "length": len(text)},
    )

    return reg
