"""智能体循环：并行 tool_calls 闭环 + 轨迹记录。

循环不变量：
- 每轮 assistant 消息（含 tool_calls）必须先进 messages，再进 tool 消息；
- tool 消息条数与顺序必须与 tool_calls 一一对应；
- 达到 max_rounds 仍未收敛 → 强制收尾，不让它无限烧钱。
"""

from __future__ import annotations

import json
import time
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .client import ChatResult, DeepSeekClient
from .tools import ToolRegistry, ToolResult

log = logging.getLogger("dscope.agent")

DEFAULT_SYSTEM = (
    "你是一个严谨的智能体。规则：\n"
    "1. 需要查证事实、做精确计算、取当前时间时，先调用工具，不要凭记忆编造；\n"
    "2. 如果多个信息互相独立，请在同一次响应里并行发起多个工具调用，不要串行一轮一个；\n"
    "3. 工具返回 ERROR 时，读错误原因并调整参数重试或换方式，最多再试一次；\n"
    "4. 最终回答只给结论和关键依据，不复述工具原始输出。"
)


@dataclass
class Step:
    """一轮的可观测记录。"""

    index: int
    reasoning: str = ""
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    elapsed: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "reasoning": self.reasoning,
            "content": self.content,
            "tool_calls": self.tool_calls,
            "tool_results": self.tool_results,
            "elapsed_sec": round(self.elapsed, 2),
        }


@dataclass
class RunResult:
    answer: str
    steps: list[Step]
    usage: dict[str, Any]
    rounds: int
    stopped_reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "rounds": self.rounds,
            "stopped_reason": self.stopped_reason,
            "steps": [s.as_dict() for s in self.steps],
            "usage": self.usage,
        }


class Agent:
    def __init__(
        self,
        client: DeepSeekClient,
        registry: ToolRegistry,
        system_prompt: str = DEFAULT_SYSTEM,
        max_rounds: int = 6,
        max_tokens: int | None = 4096,
        temperature: float = 0.7,
        parallel_workers: int = 8,
        on_step: Callable[[Step], None] | None = None,
    ):
        self.client = client
        self.registry = registry
        self.system_prompt = system_prompt
        self.max_rounds = max_rounds
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.parallel_workers = parallel_workers
        self.on_step = on_step

    def run(self, user_input: str, history: list[dict[str, Any]] | None = None) -> RunResult:
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.system_prompt}]
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": user_input})

        steps: list[Step] = []
        stopped = "max_rounds"

        for i in range(self.max_rounds):
            t0 = time.time()
            result: ChatResult = self.client.chat(
                messages=messages,
                tools=self.registry.schemas(),
                temperature=self.temperature,
                max_tokens=self.max_tokens,
            )
            step = Step(
                index=i,
                reasoning=result.reasoning,
                content=result.content,
                tool_calls=result.tool_calls,
                elapsed=time.time() - t0,
            )

            if not result.wants_tools:
                steps.append(step)
                if self.on_step:
                    self.on_step(step)
                stopped = "finished" if result.finish_reason == "stop" else result.finish_reason
                return RunResult(result.content, steps, self.client.usage.as_dict(), i + 1, stopped)

            # 并行执行（顺序回填）
            t_tool = time.time()
            tool_results: list[ToolResult] = self.registry.execute_parallel(
                result.tool_calls, max_workers=self.parallel_workers
            )
            step.tool_results = [
                {
                    "call_id": r.call_id,
                    "name": r.name,
                    "ok": r.ok,
                    "output": r.output[:2000],
                    "error": r.error,
                    "elapsed_sec": round(r.elapsed, 3),
                }
                for r in tool_results
            ]
            step.elapsed += time.time() - t_tool

            messages.append(result.assistant_message())
            for tr in tool_results:
                messages.append(tr.as_message())

            steps.append(step)
            if self.on_step:
                self.on_step(step)

        # 强制收尾
        messages.append({"role": "user", "content": "达到工具轮次上限，请基于已有信息直接给出最终结论，不要再调用工具。"})
        final = self.client.chat(messages=messages, temperature=self.temperature, max_tokens=self.max_tokens)
        steps.append(Step(index=len(steps), content=final.content))
        return RunResult(final.content, steps, self.client.usage.as_dict(), len(steps), stopped)


def save_trace(result: RunResult, path: str | Path, meta: dict[str, Any] | None = None) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"meta": meta or {}, "result": result.as_dict()}
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
