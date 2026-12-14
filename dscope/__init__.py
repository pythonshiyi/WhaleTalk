"""dscope —— 面向 DeepSeek-V4.1-Flash-1214 的智能体运行时内核。

作为 agent_tools 的子包内置，使 ds_agent 能作为鲸语的**固定工具**加载。

设计约束来自对真实网关的实测（2026-12-14）：
1. 网关要求每个请求带 x-opencode-session 头，缺失即 400 MissingSessionID；
2. 1214 会在单次响应里返回多个 tool_call（并行工具调用）；
3. reasoning_content 与 content 分列，思考 token 计入 completion_tokens。

安全边界：本包**不做任何网络请求**（仅内置工具），不读密钥，
客户端必须由调用方（tp_tool_dscope.py）注入，便于鲸语的权限/代理/审计统一接管。
"""

__version__ = "0.1.0"
DEFAULT_MODEL = "deepseek-v4.1-flash"
