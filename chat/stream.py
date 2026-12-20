"""chat 流式阶段（P1-1）：一次模型请求 + 流消费 + 「尚未收到增量时瞬断重试一次」。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict


@dataclass
class StreamRound:
    round_t0: float
    response: Any
    reasoning: str
    content: str
    tool_calls: Dict[str, Any]
    finish_reason: Any
    stream_usage: Any
    stream_timing: Any


def run_stream_round(client, kw, *, on_reasoning, on_content, stop_event, on_retry, held) -> StreamRound:
    """调用模型并消费流。

    流中途断线（_TRANSIENT_NET_ERRORS）若尚无任何增量送达 UI 则整体重试一次；已有增量
    则向上抛，由调用方保留半截内容并标记「未正常完成」；_StopRequested 也向上抛，
    由调用方统一做指标出口。逻辑与原 chat() 内联实现逐行一致。
    """
    import deepseek_client as dc

    for stream_attempt in range(2):
        round_t0 = dc.time.perf_counter()
        _ckw = {"attempts": 2, "stop_event": stop_event}
        # 仅在调用方关心重试进度时传 on_retry：保持既有测试桩（旧签名）兼容
        if on_retry is not None:
            _ckw["on_retry"] = on_retry
        response = client._create_with_retry(kw, **_ckw)
        try:
            (reasoning, content, tool_calls, finish_reason, stream_usage,
             stream_timing) = client._consume_stream(
                response, on_reasoning, on_content, stop_event, holder=held
            )
            return StreamRound(round_t0, response, reasoning, content, tool_calls,
                               finish_reason, stream_usage, stream_timing)
        except dc._TRANSIENT_NET_ERRORS as e:
            # 用增量镜像判断是否已有内容送达 UI（局部变量在异常时不会赋值）
            if (held["reasoning"] or held["content"] or held["tool_calls"]
                    or stream_attempt == 1):
                raise
            dc.logger.warning("流式连接中途断开（尚未收到内容），重试: %s", e)
            if on_retry is not None:
                dc._safe_cb(on_retry, {
                    "attempt": 1, "max_retries": 1, "wait_s": 0,
                    "reason": "stream_dropped",
                })
    raise RuntimeError("unreachable: stream retry loop exited without result")
