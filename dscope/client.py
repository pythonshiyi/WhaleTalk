"""协议层：DeepSeek / OpenAI 兼容网关客户端。

只做三件事，不掺业务：
- 会话头：自动维护 x-opencode-session（缺失会被网关 400）；
- 重试：仅对网络抖动与 5xx/429 重试，4xx 直接抛（重试无意义）；
- 计量：累计 prompt/completion/reasoning/cached token。

http 客户端可注入（get_client），使鲸语的代理/出口策略能接管真实请求。
"""

from __future__ import annotations

import inspect
import os
import time
import uuid
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("dscope.client")

DEFAULT_BASE_URL = "https://opencode.ai/zen/go/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"


class APIError(RuntimeError):
    """网关返回非 2xx。status_code 保留下来供上层判断是否可重试。"""

    def __init__(self, status_code: int, body: str):
        super().__init__(f"HTTP {status_code}: {body[:500]}")
        self.status_code = status_code
        self.body = body


@dataclass
class Usage:
    """累计用量。reasoning 单独记，因为思考 token 也计费、也吃时间。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    calls: int = 0
    cost: float = 0.0
    elapsed: float = 0.0

    def add(self, usage: dict[str, Any], cost_hint: float = 0.0) -> None:
        self.calls += 1
        self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.completion_tokens += int(usage.get("completion_tokens") or 0)
        self.reasoning_tokens += int(
            (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
        )
        self.cached_tokens += int(
            (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        )
        self.cost += float(cost_hint or 0.0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cached_tokens": self.cached_tokens,
            "cost": round(self.cost, 8),
            "elapsed_sec": round(self.elapsed, 2),
        }


@dataclass
class ChatResult:
    """一次 /chat/completions 的结构化结果。"""

    content: str
    reasoning: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)

    def assistant_message(self) -> dict[str, Any]:
        """还原成可回填进 messages 的 assistant 消息。

        官方思考模式 + 工具调用规则：请求携带 tools 时，历史 assistant 的
        reasoning_content 必须完整回传（缺失会 400）；因此有思考内容时一并回填。
        """
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.reasoning:
            msg["reasoning_content"] = self.reasoning
        if self.tool_calls:
            msg["tool_calls"] = self.tool_calls
        return msg


class DeepSeekClient:
    """会话级客户端：一个实例 = 一个 x-opencode-session。

    get_client: 可选工厂，返回带 .post(url, headers=, json=) 的对象（如 httpx.Client），
    用于把真实请求交给鲸语的代理/出口策略。默认自建 httpx.Client。
    """

    RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504}

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = DEFAULT_MODEL,
        session_id: str | None = None,
        timeout: float = 180.0,
        max_retries: int = 3,
        transport: Any = None,
        get_client: Callable[[], Any] | None = None,
    ):
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        if not self.api_key:
            raise ValueError("缺少 API Key：传 api_key 或设环境变量 DEEPSEEK_API_KEY")
        self.base_url = (base_url or os.environ.get("DEEPSEEK_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.model = model
        self.session_id = session_id or str(uuid.uuid4())
        self.timeout = timeout
        self.max_retries = max_retries
        self.usage = Usage()
        self._get_client = get_client
        self._transport = transport
        self._client = None
        self._owns_client = False

    # ---- 内部 -------------------------------------------------------
    def _client_or_init(self):
        if self._client is None:
            if self._get_client is not None:
                # 注入的客户端（如鲸语的共享 httpx.Client）归调用方所有，
                # close() 绝不能关掉它——否则会连带打断主对话的后续请求。
                self._client = self._get_client()
                self._owns_client = False
            else:
                import httpx
                # transport 用于测试注入（httpx.MockTransport）；缺了它 mock 会被丢弃，
                # 测试将静默打真实网关——曾经就这么踩过一次。
                self._client = httpx.Client(timeout=self.timeout, transport=self._transport)
                self._owns_client = True
        return self._client

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            # 实测必需：缺这个头网关直接 400 MissingSessionID
            "x-opencode-session": self.session_id,
        }

    def _is_retryable_exc(self, exc: Exception) -> bool:
        name = type(exc).__name__
        return name in {"TimeoutException", "TransportError", "ConnectError", "ReadTimeout",
                        "ConnectTimeout", "WriteTimeout", "PoolTimeout", "RemoteProtocolError"}

    @staticmethod
    def _post_accepts_timeout(post):
        """注入客户端是否支持逐请求 timeout（httpx.Client 支持，轻量 mock 可能只有 url/headers/json）。"""
        try:
            params = inspect.signature(post).parameters
        except (TypeError, ValueError):
            return False
        if "timeout" in params:
            return True
        return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                client = self._client_or_init()
                kwargs: dict[str, Any] = {"headers": self._headers(), "json": payload}
                # 注入的共享 httpx.Client 自带的是「联网工具」默认超时（常为 10s）；
                # 不逐请求覆盖的话，构造参数 timeout=180/300 会被静默吞掉，模型调用
                # 十几秒就 ReadTimeout。仅对签名支持 timeout 的客户端传入，保持 mock 兼容。
                if self.timeout and self._post_accepts_timeout(client.post):
                    kwargs["timeout"] = self.timeout
                resp = client.post(url, **kwargs)
            except Exception as exc:  # noqa: BLE001 —— 只对网络类异常重试
                if not self._is_retryable_exc(exc):
                    raise
                last_exc = exc
                wait = min(2 ** attempt, 8)
                log.warning("网络异常(%s)，%.1fs 后重试 %d/%d", type(exc).__name__, wait, attempt + 1, self.max_retries)
                time.sleep(wait)
                continue

            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in self.RETRY_STATUS:
                last_exc = APIError(resp.status_code, resp.text)
                wait = min(2 ** attempt, 8)
                log.warning("HTTP %s，%.1fs 后重试 %d/%d", resp.status_code, wait, attempt + 1, self.max_retries)
                time.sleep(wait)
                continue
            # 4xx（含缺 session 头的 400）重试无意义，直接抛
            raise APIError(resp.status_code, resp.text)

        raise last_exc or RuntimeError("请求失败且无异常信息")

    # ---- 对外 -------------------------------------------------------
    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str = "auto",
        temperature: float = 0.7,
        max_tokens: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> ChatResult:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
        if extra:
            payload.update(extra)

        started = time.time()
        data = self._post(payload)
        used = time.time() - started

        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = data.get("usage") or {}
        cost_hint = ((usage.get("opencode") or {}).get("list_cost")) or 0.0

        self.usage.add(usage, cost_hint)
        self.usage.elapsed += used

        return ChatResult(
            content=message.get("content") or "",
            reasoning=message.get("reasoning_content") or "",
            tool_calls=message.get("tool_calls") or [],
            finish_reason=choice.get("finish_reason") or "stop",
            usage=usage,
            raw=data,
        )

    def close(self) -> None:
        if self._client is not None:
            if self._owns_client:
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001  # silent-except: 关闭连接池失败不影响工具返回
                    pass
            self._client = None
            self._owns_client = False

    def __enter__(self) -> "DeepSeekClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
