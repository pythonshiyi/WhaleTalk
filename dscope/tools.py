"""工具层：注册表 + 并行执行器。

要点：1214 一次可能返回多个 tool_call，执行阶段必须并发跑、
但回填顺序必须与 tool_call 顺序一致——顺序错乱会让模型困惑。
"""

from __future__ import annotations

import json
import time
import inspect
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

log = logging.getLogger("dscope.tools")


@dataclass
class ToolResult:
    call_id: str
    name: str
    ok: bool
    output: str
    error: str = ""
    elapsed: float = 0.0

    def as_message(self) -> dict[str, Any]:
        """OpenAI 兼容的 tool 消息。失败也要回填，让模型自己纠错。"""
        content = self.output if self.ok else f"ERROR: {self.error}"
        return {"role": "tool", "tool_call_id": self.call_id, "content": content}


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., Any]

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any] | None = None,
        func: Callable[..., Any] | None = None,
    ):
        """两种用法：装饰器带参，或直接传 func。"""
        if func is None:
            def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
                self.register(name, description, parameters, fn)
                return fn
            return deco
        self._tools[name] = Tool(
            name=name,
            description=description,
            parameters=parameters or {"type": "object", "properties": {}},
            func=func,
        )
        return func

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self._tools.values()]

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    # ---- 执行 -------------------------------------------------------
    def _run_one(self, call: dict[str, Any]) -> ToolResult:
        call_id = call.get("id") or ""
        fn_info = call.get("function") or {}
        name = fn_info.get("name") or ""
        raw_args = fn_info.get("arguments") or "{}"
        started = time.time()

        tool = self.get(name)
        if tool is None:
            return ToolResult(call_id, name, False, "", f"未知工具 {name}", time.time() - started)

        try:
            if isinstance(raw_args, str):
                args = json.loads(raw_args) if raw_args.strip() else {}
            else:
                args = dict(raw_args)
        except json.JSONDecodeError as exc:
            return ToolResult(call_id, name, False, "", f"参数不是合法 JSON: {exc}", time.time() - started)

        try:
            sig = inspect.signature(tool.func)
            if not any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                args = {k: v for k, v in args.items() if k in sig.parameters}
            out = tool.func(**args)
            text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
            return ToolResult(call_id, name, True, text, "", time.time() - started)
        except Exception as exc:  # 工具内部异常不外抛，交给模型读错误
            log.debug("工具 %s 执行失败", name, exc_info=True)
            return ToolResult(call_id, name, False, "", f"{type(exc).__name__}: {exc}", time.time() - started)

    def execute_parallel(self, calls: list[dict[str, Any]], max_workers: int = 8) -> list[ToolResult]:
        """并发执行，按入参顺序返回结果。"""
        if not calls:
            return []
        if len(calls) == 1:
            return [self._run_one(calls[0])]
        with ThreadPoolExecutor(max_workers=min(max_workers, len(calls))) as pool:
            return list(pool.map(self._run_one, calls))
