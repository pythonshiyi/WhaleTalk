# 鲸语 WhaleTalk 技术文档（Web 版 · v3.33.0）

本文档面向后续维护/开发的 AI 智能体，描述 Web 架构（v3.0+）下的系统结构、数据流、核心约定与踩坑记录。符号名为准，行号随代码演化漂移，本文档不承诺行号。

## 0. 品牌与版本

### 模型注册表（v3.10.0 / 2026-12 更新）

DeepSeek 当前在售两个模型，本产品默认使用 V4.1 Flash，并可选 V4 Pro：

- **`MODEL_ID = "deepseek-flash"`**（DeepSeek V4.1 Flash）：原生多模态视觉，`DEFAULT_MODEL` / `VISION_MODEL` 均指向它。
- **`deepseek-v4-pro`**（DeepSeek V4 Pro）：纯文本模型，不支持图像理解；带图请求由 `PromptBuilder` 自动切到 `deepseek-flash`。
- **旧名别名归一**：`LEGACY_MODEL_ALIASES` 只把旧 Flash 名（`deepseek-v4-flash` / `deepseek-v4-flash-vision-exp` / `deepseek-v4.1-flash-expires-on-0910`）映射到 `MODEL_ID`；`deepseek-v4-pro` 是当前独立模型，不再迁移。`resolve_model()` **绝不改写自定义网关的模型名**；`is_legacy_model()` 供迁移提示。
- **配置迁移**：`config_utils` 在 `base_url` 为官方端点时把旧名就地归一（自定义端点不动），使历史 config 无感升级。
- **计费**：当前高峰价（缓存命中/未命中/输出，元每百万 tokens）：`deepseek-flash` **0.04 / 2.0 / 8.0**，`deepseek-v4-pro` **0.30 / 9.0 / 27.0**；空闲减半。`stats.price_for(model, day)` 按「用量发生日」选价（分界 `PRICE_ERA_CURRENT = "2026-09-10"`），历史记录不被追溯改价；旧 Flash 名与未收录模型名回落到 `DEFAULT_PRICE`（V4.1 Flash 价）。
- **能力归一**：`is_vision_model()` 先经 `resolve_model` 再看 `MODELS` 元数据——`deepseek-flash` 支持视觉，`deepseek-v4-pro` 不支持；未知/自定义模型沿用名称启发式（含 `vision` 视为支持）。

### 第三方 / OpenCode Go 网关兼容（v3.11.x）

本产品说的是 **OpenAI `/chat/completions`** 协议，可指向任意兼容网关（设置页预设：DeepSeek / **OpenCode Go**（`https://opencode.ai/zen/go/v1`）/ OpenAI / Ollama / Kimi / 智谱 / 通义）。DeepSeek **官方专属能力仅在官方端点下发**，第三方网关自动降级（`deepseek_client.is_official_endpoint()` 判定，`DeepSeekClient.is_official` 记录）：

- `thinking`（`extra_body`）、`reasoning_effort`、续写 `prefix`、strict 工具 schema —— 非官方端点**一律不下发**，改走通用采样参数（temperature/top_p）；`fim_complete`（`/beta`）与 `check_balance`（`/user/balance`）在非官方端点明确报错，不发起必然 404 的请求。
- `api_server._client_from_cfg` 也只在官方端点追加 `/beta`（beta_api / strict_tools），避免第三方网关 404。
- **OpenCode Go/Zen 会话头**：自 2026-09-05 起，缺 `x-opencode-session` 的请求返回 400（MissingSessionID）。`gateway_default_headers()` 对 `opencode.ai` 端点自动注入 `x-opencode-session`（按会话稳定、不透明）+ 自定义 `User-Agent`/`x-opencode-client`；`DeepSeekClient(gateway_session=…)` 由前端每会话 `gw_session` 提供（`webui/src/api.js` → `ChatPage`，与业务 `session_id` 解耦，不参与落盘）。仅对 opencode 端点生效，不污染其它网关。
- 视觉：`deepseek-flash` 名字被识别为支持图像；其它模型名带图时回退 `VISION_MODEL`（同端点 `deepseek-flash`）。
- 计费：`stats.py` 仍按 DeepSeek 官方价目估算，订阅制网关的费用数字仅供参考。
- 回归：`tests/test_gateway_compat.py`。

- 品牌：鲸语 WhaleTalk（独立产品，与 DeepSeek 官方无关联）。对外展示一律使用品牌名，技术描述可写"基于 DeepSeek API"。
- **版本单一源**：`config_defaults.VERSION`（当前 3.33.0）。备份产物 `WhaleTalk_v{version}_*.zip`；打包产物 `WhaleTalk.exe`。README/SECURITY 的版本表述须与该常量一致。
- 入口形态：**纯 Web + 托盘常驻**。浏览器是唯一界面；无 pywebview 原生窗口（desktop.py 已废弃）。

## 1. 项目概览

Windows 本地 AI 桌面智能体，深度适配 DeepSeek V4 API。核心能力：thinking 思考模式、153 项 Agent 工具（smart_tools 按需调取）、多模态视觉、百万 token 长上下文自动压缩、自我进化（提案分支 + git 分支实施）、能力包体系（取代已移除的 .wtplugin v2 插件体系）、公众号自动写作。

- 运行时：Python 3.11+（开发 3.12/3.15）。**硬核心依赖仅 `openai` / `httpx`**（`requirements-core.txt`，顶层 import，缺则无法启动）；其余 32 项能力依赖按能力域分层列在 `requirements.txt`（`deps.AUTO_INSTALL_DEPS`，bootstrap 默认安装；缺失时对应工具显式报错/引导安装）；重型可选见 `deps.HEAVY_DEPS` 与设置页「可选能力」
- API 层：标准库 `http.server.ThreadingHTTPServer`（**无 Flask/无框架**）
- 前端：React 19 + Vite 8（`webui/`），无 UI 框架，纯 CSS 变量主题

## 2. 目录与模块职责

```
WhaleTalk/
├── web_app.py              # 唯一入口：API + 浏览器 + 托盘 + 快捷方式 + 依赖自检
├── api_server.py           # 本地 HTTP API（REST + SSE，114+ /v1 端点）
├── deepseek_client.py      # 能力引擎：DeepSeekClient + 153 工具 + smart_tools（P0-1 巨石拆分收官——共享基建 + 六层注册表 + 薄 facade，工具定义已全部迁出）
├── agent_tools/            # 工具域模块包（P0-1 拆分完成）：tool_basic/data/media/docs/web/code/files/task/msg/system/desktop/rpa/mv/codegen 共 14 模块 161 工具，@tool() 注册 + __all__ re-export；运行时注入配置经 `import deepseek_client as _dc` 动态访问
├── permissions.py          # 权限模型 v2（blacklist 默认放行 / whitelist 回退 / FULL_AUTO）
├── security.py             # SSRF 防护（云元数据永远拦截）
├── crypto.py               # API Key DPAPI 加密（fail-closed）
├── stores.py / stats.py / tokens.py / persistence.py   # 存储/统计/token 估算/原子写
├── shared.py               # cron 引擎、峰谷定价、OCR 脚本
├── config_defaults.py / config_utils.py / profiles.py  # 配置体系
├── roles.py / templates.py / themes.py / deps.py        # 角色/模板/主题/依赖
├── capability.py           # 能力包主干（manifest 校验/装载/热替换/权限/熔断/适配旧 .wtplugin 迁移函数）
├── mcp_client.py           # 外部 MCP server 工具 → 运行时能力包
├── net_utils.py / search_utils.py / db_utils.py / pdf_utils.py / mdparse.py  # 工具底座
├── fetch_blocked.py        # 被墙站点抓取（独立模块，按需启用，可剔除）
├── proc_utils.py / app_utils.py / backup.py            # 进程/应用工具/备份
├── wechat_writer/          # 公众号自动写作（采集→选题→写作→质检→草稿）
├── webui/                  # React 前端（dist/ 由 api_server 同源服务）
├── tools/                  # audit_tools.py（六层一致性审计）+ validate_tools.py（回归门禁）
├── capabilities/           # 内置能力包（*.json + 可带同目录 Python 执行体）
└── WhaleTalk.spec / bootstrap.py / backup.bat
```

完整模块职责见 [MODULES.md](MODULES.md)。

## 3. 启动流程（web_app.py）

1. `_harden_stdio()`：stdout/stderr 非 UTF 编码改 replace（防 GBK 管道 UnicodeEncodeError 崩溃）
2. 参数解析：`--server`（无头 API）/ `--no-browser` / `--no-tray` / `--no-shortcuts` / `--no-webui-build` / `--install-shortcuts` / `--port` / `--no-deps-check`
3. `_ensure_python_deps()`：硬依赖（openai/httpx）缺失 → GUI 弹初始化进度窗同步安装（清华源）；软核心后台静默安装（前端轮询 `/v1/deps` 显示进度）；失败明确报错退出
4. 快捷方式：首次运行自动创建 桌面 + 开始菜单 `.lnk`（PowerShell WScript.Shell；清理旧版 `WhaleTalk.exe.lnk`）
5. `_ensure_webui_build()`：`webui/dist` 缺失或源码更新 → 自动 `npm ci/install && npm run build`（打包 exe 模式跳过）
6. `_serve_forever()`：单实例探测（`_probe_existing` 访问 `/v1/token`，已有实例只开浏览器）→ `api_server.start_server()` → 开浏览器（`silent_start` 时不弹）→ 托盘常驻（pystray）

## 4. API 端点地图（api_server.py）

认证：`Authorization: Bearer <token>`（HMAC 常量时间比较；token 来自 config.json 的 `inbound_token`，缺失则启动自动生成）。CORS 仅回显白名单 Origin（`_CORS_ALLOWED_ORIGINS`：127.0.0.1/localhost 的 8745/5173/5174）。请求体上限 1MB（`/v1/upload` 64MB）。

**GET**：health / v1/token / v1/sessions / v1/models / v1/deps / v1/update/check / v1/backup / v1/workflows / v1/checkpoint / v1/tasklog / v1/knowledge / v1/profiles / v1/audit / v1/approvals / v1/evolve_branches / v1/failures / v1/schedules / v1/services / v1/permissions / v1/prompts(+export) / v1/plugin_skills / v1/dir / v1/roles / v1/tools/<name> / v1/processes / v1/files / v1/tasks / v1/evolutions(+/<name>) / v1/status / v1/situation / v1/mode / v1/abilities / v1/plugins(+/<name>) / v1/context / v1/config(+reset) / v1/tts/audio/<fn> / v1/tts/voices / v1/sessions/<id>/messages

**POST**：v1/chat / v1/chat/stream（SSE）/ v1/brain / v1/deps/install（NDJSON 流式进度）/ v1/tools/<name>/invoke / v1/fim / v1/cleanup / v1/backup / v1/workflows / v1/checkpoint / v1/knowledge/search / v1/roles / v1/schedules / v1/services / v1/evolutions/apply|ignore / v1/evolve_branches/detail|merge|delete / v1/search / v1/plugin_studio/generate|install / v1/plugins / v1/plugin_market/install（P2：市场下载+校验安装）/ v1/profiles / v1/tts/synthesize / v1/mode / v1/respond / v1/config / v1/prompts(save/delete/reorder/import/use/restore_builtin) / v1/sessions(delete_batch/delete/pin/rename/tags) / v1/permissions / v1/dir / v1/files(open/opendir/read/preview) / v1/processes(stop/start) / v1/upload

**GET 补充**：v1/plugin_market（P2：远程市场索引 + 质量分级 tier + 已安装状态）

**兼容**：`/api/v1/...` 与 `/v1/...` 等价（Vite 代理）。

## 5. SSE 事件协议（POST /v1/chat/stream）

chunked 编码，帧格式 `data: {json}\n\n`。事件类型：

| 事件 | 载荷 | 说明 |
|---|---|---|
| `reasoning` | `{text}` | 思考增量 |
| `content` | `{text}` | 正文增量 |
| `tool_start` | `{name, args}` | 工具开始 |
| `tool` | `{name, args, result}` | 工具完成（同时写 tasklog/审计） |
| `tool_duration` | `{name, duration}` | 工具耗时 |
| `usage` | `{prompt, completion, cache_hit, cache_miss}` | 单轮增量用量（同时累计统计落盘） |
| `metrics` | `{rounds, prompt, completion, cache_hit, cache_miss, ttft_ms, gen_ms, total_ms, tps}` | **本轮累计**速率统计（跨工具轮；TTFT/输出速率/输入输出） |
| `compressed` | `{removed_turns, mode, archived_path}` | 上下文已压缩 |
| `session` | `{id, stream_id}` | 后端分配的会话 id（生成开始即下发；新会话据此统一落盘 id，避免重复会话） |
| `error` | `{message}` | 错误 |
| `done` | `{session_id}` | 正常结束（此前自动落盘会话） |

**审批/询问/白名单双向通道**：chat worker 需要用户交互时，通过 `_PENDING`（rid → Event + box）挂起并发送 SSE 事件（`ask`/`approval`/`permission`）；前端 `POST /v1/respond` 回传答案，`box` 填充后 `ev.set()` 唤醒。`_make_approval_cb`/`_make_ask_cb`/`_make_permission_cb` 在 api_server 组装。

### 5.1 后台作业（detached stream）——「切页/关标签/多标签页都不打断」

生成**不再绑定 HTTP 连接**：`_handle_chat_stream` 只负责「创建/订阅作业」，
真正的 `client.chat()` 跑在独立线程 `_run_chat_job_thread` 里，事件写入
`_ChatJob.events` 缓冲（`_CHAT_JOBS`：`stream_id → job`）。

- **请求体新增 `stream_id`**（前端每轮生成一个）：同 id 的重复请求视为**订阅同一作业**
  （重试/多标签页），绝不重复跑一遍生成；缺省回落 `session_id` 或后端生成。
- **订阅者掉线不停止作业**：`_stream_job_to_client` 写失败（BrokenPipe/连接重置）只
  `return` 解除订阅，**不会** `stop_event.set()`；生成继续到跑完。空转时写 SSE 注释帧
  保活（`: ping`，不进缓冲）。晚到的订阅者从缓冲起点回放，看到完整本轮输出。
- **停止只来自显式动作**：`POST /v1/chat/stop` 命中作业的 `stop_event`（按
  `stream_id` / `session_id` / `gw_session`）。
- **会话落盘**：前端在线（有订阅者）时仍由前端 `onFinished` 保存；**无在线订阅者**
  时由作业 `finally` 兜底 `_save_job_turn`——只追加「本轮 user + 新生成消息」，
  不整段覆盖（长会话不丢历史）。为此 `DeepSeekClient.chat` 新增 `new_messages_out`
  出参回传本轮新增消息。
- **作业回收**：完成后保留 `_CHAT_JOB_TTL`（900s）供回放，`_chat_jobs_gc()` 定期清理。
- **前端**：`App.jsx` 把 `ChatPage` **常驻挂载**（切页只 `hidden`，不卸载）——否则
  卸载会 abort 流并让 `finish` 被 `alive=false` 短路 → 输出截断 + 会话保存失败。
  真实卸载（关标签/刷新）时 abort 前端连接亦无碍：生成在服务端作业里继续。

## 6. 对话全链路

```
前端 Composer → POST /v1/chat/stream
  → _valid_messages（角色/长度/条数校验）
  → _sync_request_full_auto（按本次请求 mode 同步权限 FULL_AUTO）
  → _client_from_cfg（Profile/模型/Key 解析）
  → _chat_kwargs（mode=task/dialog 决定 tools/pure_chat；thinking/温度/seed 透传）
  → _inject_system_messages（见 §7）
  → _compress_messages（见 §8）
  → DeepSeekClient.chat()（见 §9）
  → 结束：后端自动落盘会话（前端断连兜底）+ _record_tasklog + _notify_completed
```

> 注：自 v3.14 起，上面「装配 → chat」跑在**后台作业线程**里（见 §5.1），HTTP
> 请求线程只做 SSE 订阅——切页/关标签/多开标签都不会打断生成。`stream_id` 为
> 一次生成的稳定标识；`session` 事件先行下发后端分配的会话 id。

## 7. 系统消息注入（_inject_system_messages）

按序拼装 `parts`，最后 join 为 `memory_text`（作为独立 system 消息追加在末尾，保持前缀稳定命中缓存）：

1. 系统提示词（`system_prompt`，pure_chat 用 `DIALOG_SYSTEM_PROMPT`）
2. 任务质量指南（`TASK_QUALITY_GUIDE`：计划先行/自检闭环/产物核验/态势感知/元认知/进化工具约束）
3. 当前工作目录（active_dir）
4. 失败模式（最近 3 条）+ 成功模式（最近 3 条）
5. 已装能力提示 + 项目任务记录（最近 3 条）

**缓存友好原则**：恒定内容（提示词/指南）在前，易变内容（记忆）在尾——官方硬盘缓存按前缀完整匹配命中。

## 8. 上下文压缩（_compress_messages）

- 触发：token > `max_context_tokens`（默认 40 万）或字符 > `max_context_chars`（默认 50 万）
- 按 user 消息切轮次，保留 `min_kept_turns`（默认 8）轮；被裁内容写 `archives/session_*.md`（隐私模式不写）
- LLM 摘要（thinking=none、max_tokens=1024）→ 摘要作为 system 消息插在最早保留消息之前；摘要失败回退硬裁剪
- **压缩后二次校验**（v3.5 T2）：仍超限 → 丢最老保留消息（保留首个 system）→ 截断超长单条（>6000 字符）→ 终极兜底只留最近 8 轮并截断
- token 估算：tiktoken o200k_base（缺省回退 1.5 字符/token），按消息对象身份 LRU 缓存（2048），压缩后 `clear_cache()` 防大消息滞留内存

## 9. Agent 工具循环（DeepSeekClient.chat）

核心方法：`chat(messages, scenario, thinking, tools_enabled, on_reasoning/on_content/on_tool/..., stop_event, ...)`。

**关键约定**：
- `_sanitize_messages`：过滤空 content assistant、**悬空 tool_calls**、**孤立 tool 消息**（DeepSeek API 以 400 拒绝，最高频踩坑点）；历史保存/压缩/中断都可能产生
- 图片内联：统一模型 V4.1 Flash **原生多模态**，默认即可看图；仅自定义端点且模型名明确不支持图片时，本次请求自动切 `VISION_MODEL` 兜底（`VISION_MODEL` 已与默认模型同为 `deepseek-flash`）；注入「图片须知」避免模型找路径
- thinking 档位：none/low/medium/high/max/auto；`none` 走 temperature/top_p，其余走 `reasoning_effort`；auto 按消息复杂度估算（简单任务自动关思考）
- 思考语言护栏：系统提示词与对话模式提示词明确「用中文思考和回答」；工具循环每轮结束用 `reasoning_language_drift` 检测 reasoning 尾部/整体是否漂移成英文（剔除代码块，双阈值防误报），命中则在下一轮请求末尾临时追加 `[语言]` 提醒（`REASONING_LANGUAGE_NOTICE`，不写入 work 历史，恢复中文后自动消失）；旧版默认系统提示词自动升级到含该约束的新默认（自定义提示词不动）
- 工具轮上限 `MAX_TOOL_ROUNDS`=24（`config.max_tool_rounds` 默认 24；0=不限；剩 2 轮注入收尾提示）；空响应重试 1 次；同参数连续调用 3 次触发循环防护；**ProgressGuard** 连续 5 轮只有读取/试探/运行脚本而无产物落地时在工具结果尾部附效率提醒（不拦截）；计划连续拒绝 3 次终止；工具总超时 300s；停止后 1.5s 宽限期收已提交工具真实结果（防副作用重复执行）
- 工具并行：普通池 4 worker + 长任务池 2 worker（`_LONG_TOOL_NAMES` 36 个长工具走独立池）；交互工具（ask_user/request_permission）串行
- 工具结果 >1.6 万字符自动落盘（`_persist_long_result`），上下文只留路径 + 摘要；工具循环中旧工具结果在总字符超软阈值（默认 12 万）时压成首尾摘要（`compact_tool_history`，保留最近 8 条原文，不改 work 历史）；单任务墙钟软预算 600s 到点提醒收尾
- `strict_tools`：工具 schema 严格模式（`_strictify_tools`）
- 视觉自审：`vision_self_review` 开启时图片产出工具自动调模型审图，意见附回结果（统一模型原生多模态，能力恒可用）
- **速率统计（TTFT / tok/s）**：`_consume_stream` 记录首个与末个增量（reasoning/content）的 `perf_counter`；`chat()` 维护 `agg` 跨工具轮累加，`on_metrics(agg)` 每轮下发（SSE `metrics`，**累计值**）。口径：`ttft_ms`=首轮首字−该轮请求发出；`gen_ms`=各轮「首字→末字」之和（**剔除**工具执行与首字等待）；`tps`=`completion / (gen_ms/1000)`（>50ms 才算）；`total_ms`=整轮墙钟（含工具）。`on_usage` 仍按**单轮增量**下发（用量落盘防重复计数）。

**FIM 补全**：`fim_complete` 走 `/beta` 端点（按 base_url 缓存 client）。

## 10. smart_tools 智能调取（成本核心）

完全智能模式不再全量注入工具 schema（约 15k token），改为：
1. 常驻注入「能力地图」（`build_tool_index`：11 组分类 + 工具名 + 核心动作短语）
2. `activate_tools` 点菜工具（支持**按组激活**，`_TOOL_GROUP_NAME_MAP`）
3. chat 层关键词预激活（`_PREACTIVATE_HINTS` 25 组意图词，扫描最近一条 user 消息）
4. 激活后下一轮注入已激活工具的 schema（`normalize_tools_list`：**无损**规范化——只折叠空白，不删括号、不截断；描述是能力的一部分，详见 `normalize_tool_schema` 的说明）

**六层数据必须一致**（tools/audit_tools.py 审计）：`TOOLS` schema ↔ 函数签名 ↔ `TOOL_CALL_MAP` ↔ `_TOOL_ACTION_PHRASES` ↔ `TOOL_GROUPS` ↔ `_PREACTIVATE_HINTS` + `permissions.ACTION_TOOLS`。演进目标：`@tool()` 装饰器统一声明。

## 11. 权限与安全

**权限模型（默认自由）**（permissions.py）：
- `security_mode = "blacklist"`（默认）：AI 默认拥有全部行动能力；限制只来自用户黑名单（shell 命令 / 文件路径 / 网络主机三域，支持 IP/CIDR/`*.domain`），出厂默认仅预置云元数据地址 `169.254.169.254` 一项
- `blocklist_enabled`（默认 `True`）：黑名单总开关；`False` = 一键全放行（连黑名单也不拦）
- 默认任务模式 `full_auto=True`：零审批（`approval_actions` 默认空）；高危审批清单与旧 `whitelist` 严格模式（默认拒绝 + 白名单放行 dir/command/write）保留为可选加严路径，非默认
- 审计日志只记录不拦截（隐私模式关闭）；路径 `resolve()` 规范化防穿越

**安全纵深**：
- API Key DPAPI 加密（`crypto.py`）：加密失败 fail-closed（磁盘保留原密文，绝不写明文）
- 网络请求（`security._safe_url`）：默认 `blacklist` 模式 = ① 用户 `network.blocklist`；② **SSRF 硬底线 `_hard_floor_reason`（默认开）**——私网段（10/172.16/192.168）、链路本地（169.254.0.0/16）、保留段一律拦截，**域名先做 DNS 解析（默认模式也防重绑定）**；回环默认放行（本机单用户软件 + 本地开发高频），`network.allow_loopback=false` 加严，`network.block_private=false` 或 `blocklist_enabled=false` 关闭。旧 `whitelist` 模式保留更严的 `_is_private_host` 判断（云元数据不可豁免、`SSRF_TRUSTED` 可豁免内网）
  - 理由：模型可自主抓取任意 URL 且抓取内容回灌上下文（prompt injection 面），仅靠用户黑名单盖不住「注入 → 诱导访问内网/云元数据」
- **错误信息脱敏**：API 异常只回泛化/脱敏文案（`_fail`/`_fail_soft` + `_sanitize_error_text`），绝对路径与文件行号仅落服务端日志；前端 `_errMessage` 依次读 `detail`/`error`
- **配置读写的副本语义**：`config_utils.load_config()` 返回进程级共享对象（**只读**），任何「读—改—写」必须用 `mutable_config()` 取深拷贝，否则并发读者会看到半更新配置
- CORS 白名单（含 SSE 响应头）+ Bearer token（`hmac.compare_digest` 常量时间比较）+ 仅 127.0.0.1 监听 + 请求体上限 + 路径片段 `_valid_name` 校验
- `run_python` 等同本机 `python -c` 直通解释器（无 `-I -S` 隔离、无静态 AST 危险检查）——能力与风险均由用户显式授权承担
- 进程：`kill_tree`（taskkill /T）防孙进程残留；服务停止清理全部子进程
- 文件：写操作自动快照可恢复（`snapshot.py`）；删除默认进回收站；各工具带大小/超时上限兜底

## 12. 数据与存储

- 数据目录：`C:\Users\<用户>\Documents\WhaleTalk\`（详见 MODULES.md）
- 原子写：`persistence.atomic_json_write`（mkstemp 唯一临时文件 + os.replace）贯穿全部 JSON 落盘
- 会话索引：`sessions_index.json` 持元数据 + 文件指纹（mtime_ns/size），列表接口毫秒级返回；写入路径钩子 `_index_session_locked` 同步更新
- 会话后端兜底落盘：`_handle_chat_stream` 结束后 `_sanitize_messages` 清洗再保存（防坏状态落盘）
- **会话用量/速率**：assistant 消息可选携带 `usage`（输入/输出/缓存）+ `metrics`（TTFT/gen/total/tps）；`_save_session` 按白名单保留二者，并对全部消息汇总 `usage_total` + `metrics_total`（append 场景整体重算，天然累计）；`_load_session_messages` 原样回传，前端每条回复底部小条 + 「上下文→用量」本会话段展示。旧会话缺字段时自动跳过（向后兼容）

## 14. 能力包体系（whaletalk.tool/1）

> v3.18.0 起旧 `.wtplugin` v2 插件体系（`plugins.py` / `plugin_app.py` / `user_tools.py` / `sample_plugins/` 与插件市场/工坊端点）已物理删除；当前扩展机制是「能力包（对话工具声明）」+「插件系统（独立能力，见 §14.1 与 [docs/插件系统.md](docs/插件系统.md)）」。

- 位置：内置 `capabilities/*.json`（随包分发、不可卸载）+ 用户 `data/capabilities/*.json`（可卸载、可热替换）
- 六种执行体：`builtin_ref`（复用内置工具，最常用）/ `http` / `cli` / `python`（需显式授权，无沙箱）/ `mcp` / `plugin`（转发独立插件动作）
- 与内置工具同表：注册进 `toolkit` 注册表（`source=capability`），享受分组、预激活、钩子（快照/出网账本）、权限强制、超时/熔断/健康度
- 管理：`GET/POST /v1/capabilities`（load/reload/unload/install/reset_health）；AI 自建入口为后端工具 `create_capability`（任务纪律第 8 条 + 紧凑能力地图 + 上下文 Provider 均显式引导）
- 旧 `.wtplugin` 仅保留 `capability.adapt_legacy()` 一次性格式转换函数，不再有安装入口或运行期旁路

## 14.1 独立插件系统（whaletalk.plugin/1）

- 定位：能力包解决「模型调用的工具」；插件解决「独立能力」——自带进程/触发/配置/数据/日志，并可选择贡献对话工具
- 文件：`plugin_system.py`（核心 + CLI）、`whale_plugin.py`（SDK）、`plugin_worker.py`（冻结模式入口）、`docs/插件系统.md`
- 目录：`data/plugins/<id>/`（安装目录）+ `data/plugin_data/<id>/`（私有配置/数据）+ `data/plugins_state.json`
- 触发：命令 / 5 字段 cron 定时（15s 巡检、同分钟去重）/ Webhook（`POST /v1/plugins/webhook/<id>/<trigger>`）/ 手动 API/CLI / `contributes.capabilities` 对话工具
- 运行时：子进程 stdio JSON-RPC；`worker` 常驻 / `oneshot` 每次启动 / `none` 仅声明；动作异常不杀进程，超时杀进程树；隔离保证稳定性而非安全沙箱
- 分享：`.wtp` zip（根目录 plugin.json）；安装校验路径穿越/加密项/文件数与解压体积；同 id `overwrite` 升级失败回滚
- API：`GET /v1/plugins`、`GET /v1/plugins/export`、`POST /v1/plugins/install`、`POST /v1/plugins/action`、`POST /v1/plugins/webhook/<id>/<trigger>`；`GET /plugin-ui/<id>/...`（静态 UI，免 token 仅本机）、`GET /plugin-ui/_whale_bridge.js`（鲸语桥）；WebUI 一级导航「插件中心」+ 工作标签条（会话 + 常驻插件 iframe 标签，切换不卸载，调用鲸语 chat/ai/tools/config 桥）
- 开发：`python plugin_system.py scaffold/validate/pack/install/list/call/reload/export/config/uninstall`

## 15. 公众号写作（wechat_writer/）

主流程 `run_once`：采集（RSS + 搜索 + 论坛多信源，`enabled_groups` 控制）→ 选题（历史去重；用户指定主题跳过查重）→ 写作（大纲→正文→润色三阶段，LLM thinking 显式关闭）→ 质检（字数/事实/查重/标题门禁 + 重试）→ 草稿箱 + 存档 + 记历史。**任何关键步骤失败不写草稿、不记历史**（失败降级原则）。`dry_run` 默认安全。

## 16. 前端约定（webui/）

- 主题：CSS 变量（`data-theme` 属性 + localStorage `whaletalk.theme`）；星空/深海/北极三套
- token 获取链：localStorage → URL `?token=` → `/v1/token` 自取；后端不可用明确报错（**无假数据兜底**）
- 断连感知：`watchBackend` 5s 心跳探测，状态翻转回调；BackendBanner + 手动重连
- 消息链构造 `buildMessageChain`：tools 模式必须完整回传 assistant(reasoning_content + tool_calls) → tool 结果（官方规范）
- **消息更新必须不可变**（`msgUpdates.js`：`makePatchLast`/`findLastToolCard`）：禁止原地改已入 state 的消息对象（`msg.text += …` / `msg.tools.push(…)` / `card.status = …`）——否则加上 `Message` 的 `React.memo` 后流式内容会静默停更，且每帧要重渲染整条列表。落盘用 `currentMsg()` 从实时镜像取终态，不要用闭包里的局部变量
- TTS：`ttsUtil.js`（合成 + 朗读 + barge-in 说话即打断，权限门控默认关闭）
- **应用内对话框**：`dialog.js`（`confirmDialog`/`promptDialog`，Promise 式）+ `components/DialogHost.jsx`（App 内挂载一次，支持 Esc 取消/焦点陷阱）；**禁止组件直接用 `window.confirm/prompt`**（门禁 `tests/noNativeDialogs.test.mjs`）。宿主缺失时优雅回退原生。
- **输入法友好**：所有 Enter 提交点必须带 `isComposing`/`keyCode===229` 守卫（中文拼音选词的回车不能当发送）。主题在 `index.html` 首帧前由内联脚本按 `localStorage` 应用，避免刷新闪烁（FOUC）。

### 16.1 Markdown 渲染管线（v3.8.0 世界级渲染器）

纯数据 AST 三层管线，零依赖、流式安全、所见即所得：

```
text → longTextUtil.unwrapLongText（解除 @long-text 包装）
     → mdParser.parseMarkdown → { blocks }            （块级 AST）
     → Markdown.jsx <Block> 分发                      （嵌套 ul/ol、任务框、引用、details、表格、代码、数学、脚注、分隔线）
     → mdInline.parseInline → tokens → <Tokens>       （行内任意嵌套）
     → mdHighlight.highlight（dangerouslySetInnerHTML，整体转义）
```

关键约定：
- **AST 与渲染分离**：三个解析模块是纯 JS（node 可直跑单测），组件只做消费
- **流式安全**：未闭合代码围栏产出 `{t:'code-open'}`；组件 `deferCode=true` 时跳过，流结束由父组件补渲染；其余未闭合标记原样输出
- **安全**：所有文本先 token 化再渲染；代码高亮输出整体转义；`safeUrl` 白名单拒绝 `javascript:`；`<script>` 注入经 SSR 断言锁定
- **防 OOM 铁律**：`parseInline` 递归每层必须 `new RegExp(TOKEN_RE_SRC, "g")` 独立实例——共享全局正则会被内层 exec 破坏 `lastIndex` 导致死循环（历史 OOM 根因）；递归深度上限 5
- **SSR 测试基建（vite 8 特有）**：vite 8 的 `ssrLoadModule` 会经 module-runner 内联求值 CJS 依赖（react），导致双实例 `Invalid hook call`。正解：`tests/ssrRender.mjs` 用 vite **ssr build**（`build.ssr=true` + `write:false` + `rollupOptions.external` 声明 react/react-dom/server）打包组件为 ESM bundle 落盘项目内（必须位于项目内，否则 node 无法向上解析 react），再原生 `import()`——node 原生 import 与 CJS `require` 共享同一 react 单例（react 是 CJS 包）

## 17. 工程实践

- **CI**（.github/workflows/ci.yml）：`check`（`ruff check .` 全量 + 入口 py_compile + 依赖/发布门禁）· `test-backend`（`pytest tests/` 全量 + `check_docs`，依赖 `requirements-dev.txt` 锁 pytest 版本）· `webui`（npm ci + build + `npm test` 全部 node 套件 + perf 基准）· 门禁 job（`tools/audit_tools.py --strict` / `tools/validate_tools.py` / `tools/island_check.py` / `tools/check_silent_except.py` / `tools/check_tool_budget.py` / `tools/check_deps.py --check`）· `e2e`（启动/交互冒烟）。pytest 的 `addopts=-p no:asyncio` 在 `pyproject.toml` 固化，本地与 CI 行为一致
- **本地门禁**：`tools/audit_tools.py`（六层一致性，error 级 `--strict` 返回非 0；warn 级仅提示）· `tools/validate_tools.py`（smart_tools 全链路：能力地图 / compact **无损**校验（描述不得被删减）/ schema 可序列化 / 描述保真与参数覆盖 / 数组参数带 items）· `tools/island_check.py`（十层孤岛对账）· `tools/check_docs.py`（README/TECH_NOTES/MODULES 数字与源码一致，`--fix` 自动修正）
- **依赖**：`deps.py` 三层（硬核心 2 项 = `requirements-core.txt` 的 `openai`/`httpx`；能力依赖 32 项 = `AUTO_INSTALL_DEPS` 默认安装，缺失降级；重型可选 = `HEAVY_DEPS`）；清华源镜像（`WHALETALK_PIP_MIRROR` 可覆盖）；安装前 `guard_pip_proxy` 代理预检——系统代理不可达则设 `NO_PROXY=*` 自动绕过
- **引导**：`bootstrap.py` 跨平台自举（校验版本 / 建 `.venv` / 逐包安装 / 启动），替代批处理（避免 UTF-8 `chcp 65001` 被 cmd 切行 + 一把梭整批失败）
- **打包**：`python bootstrap.py build` → PyInstaller（WhaleTalk.spec：webui/dist + capabilities 内置；playwright/faster-whisper/PyMuPDF 等大型依赖排除）
- **备份**：`backup.py` 源码快照（compresslevel=1；排除 .venv/dist/backups/.git 等）
- **更新**：GitHub Releases 检测（只做版本比对，不自动下载安装）；配置 `update_public_key` 后对发布清单强制 Ed25519 验签（`update_verify.py`，fail-closed），产物用 SHA-256 校验；源码备份见 `backup.py`
- **Git 推送（给维护 AI 的操作指引 · 2026-09-10 实测更新）**：
  - 远程 `github.com/pythonshiyi/WhaleTalk`，分支 `main`；origin 的 fetch/push **都是 https，不必改 ssh**
  - **首选 https**：`git push origin main` —— 凭据由 `credential.helper=wincred`（Windows 凭据管理器）自动提供，实测一次成功、无需交互
  - 旧记录里「本机代理 `HTTP_PROXY/HTTPS_PROXY` 导致 https 卡死在 SSL 握手」在 2026-09-10 **复现不了**（当时环境无代理变量）。若将来真遇到 `git push` 无输出/握手失败：先 `env | grep -i proxy` 确认代理是否真的存在；确认后停掉卡住的进程再谈改道（ssh URL 为 `git@github.com:pythonshiyi/WhaleTalk.git`，但**本机未必有可用 ssh key，不要盲配**）
  - 核验同步：`git ls-remote origin refs/heads/main` 与 `git rev-parse HEAD` 一致 = 已同步（比 `git log origin/main..HEAD` 可靠）
  - commit 报 SIGTERM 时先 `git log --oneline -1` 确认是否已落（常已成功，仅收尾被打断）
  - 本地不入库产物：`能力差距分析_*.md` / `*能力报告_*.md` / `*阅读报告_*.md` 等分析文档历来不入库（只提交代码/前端/测试/依赖），push 前不必 `git add`
- **行尾（提交前必读）**：`.gitattributes` 声明 `eol=lf`（`.bat`/`.ps1` 为 `crlf`）。**仓库内所有 blob 存的就是 LF**，从未有 CRLF 入库；Windows 上 `core.autocrlf=true` 只让**工作区副本**呈 CRLF（`git ls-files --eol` 显示 `w/crlf`），提交时按 `eol=lf` 自动归一。
  - **正常 `git add` 即可**。实测：给 `api_server.py` 做无实质改动后 `git add`，`git diff --cached --numstat` 为 0 行——不会膨胀。
  - **不要用 `* -text` 覆盖**（`.git/info/attributes`）：它关掉归一化，把工作区 CRLF 原始字节写进存 LF 的仓库，**反而**制造整文件差异（实测 AI 指南：正常 add 25 行 → `-text` 后 705/683 行）。旧的「提交前先抑制归一化」说法已作废。
  - 查实际状态用 `git ls-files --eol <文件>`（`i/` = 仓库存储、`w/` = 工作区）；判断"是否真有改动"用 `git diff --ignore-cr-at-eol`；若暂存内容异常，用 `git diff --cached --numstat` 看行数而非 `git diff --cached HEAD`（后者跟自己的中间提交比，会误报）
  - `tools/check_docs.py --fix` 旧版用 `Path.write_text` 写回，Windows 默认换行转换会把 LF 文件改写成 CRLF（README/TECH_NOTES 真实踩过）→ 已修为 `_write_preserving_eol`（按原文件行尾风格写回）；见到莫名整文件差异时，先查行尾再查逻辑
- **AI 素材空间（asset_library）**：AI 做 PPT/文档时的素材管理范式——**不直接改用户原素材**，而是从本地任意目录（如 `E:/主图`）**复制**进一个固定的素材库，在库内自行按理解命名/分类后调用。blacklist 模式下读原素材+写库内天然允许，无需用户单独授权，且绝不破坏原始文件。默认库目录 `<workspace>/素材库`（可用环境变量 `WHALETALK_ASSET_LIB` 覆盖）。工具：`find_images`(扫原素材找候选) → `asset_import`(复制入库+命名/分类) → `asset_list`(列库) → `asset_organize`(库内重命名/归类)。做 PPT/文档应**优先从素材库取图**，缺素材才 asset_import 导入新素材

## 18. 踩坑记录（Web 版）

1. **DeepSeek API 400 三连**：空 content 的 assistant、悬空 tool_calls、孤立 tool 消息——`_sanitize_messages` 必须在前置清理；流中断/停止后必须补齐 tool 结果或移除半截 tool_calls
2. **array 参数缺 items → 400**：`_patch_array_items` 每次请求前递归兜底（含自定义/插件工具）
3. **JSON 输出非法**：官方有概率返回非 JSON，应用层解析失败自动重试一次（`json_retried`）
4. **流式中途断线**：已有增量送达 UI 时不整体重试（避免重复显示）；无增量时重试一次
5. **缓存命中**：SSE 流式必须显式 `stream_options.include_usage`；prompt 前缀稳定（system 恒前、可变记忆置尾）
6. **线程安全**：`stats.record_usage` 读-改-写全程持锁；`_TOOL_CHAIN_LOCK` 保护跨会话工具链；`ThreadPoolExecutor` 必须 daemon 化（CPython 3.9+ 无法事后设置，`_DaemonThreadPool` 复刻 `_adjust_thread_count`）
7. **CORS 攻击链**：恶意网页若拿到 CORS 头即可读本地 token 调本地 API——白名单必须只回显本机可信 Origin
8. **SSRF**：云元数据（169.254.169.254）永远不可豁免；搜索结果链接来自外部，是注入源（回环不放行）；DNS 重绑定需逐 IP 校验
9. **Windows 路径/编码**：GBK 管道下中文/emoji 日志会 UnicodeEncodeError → `_harden_stdio` replace 兜底；bat 用 `chcp 65001`；.ps1 快捷方式脚本写 `utf-8-sig`
10. **打包路径**：PyInstaller frozen 模式 `__file__` 指向 _MEIPASS 临时目录——配置/数据用 exe 所在目录（`_runtime_dir`），只读资源（webui/dist、capabilities）用原始模块目录（`_ORIG_DIR`）
11. **工具超时**：无内部超时的工具会卡死整轮 → `_TOOL_TOTAL_TIMEOUT` 300s 兜底，超时如实标记不等待
12. **停止语义**：停止后副作用已发生的工具（发信/写文件/启进程）要拿真实结果写回历史，写"已中断"会让模型下轮重试同参数造成重复执行
13. **过期记忆比没有记忆更危险**：失败模式库只追加不消解时，一条历史失败会**永久**注入上下文，而它所描述的条件可能早已不存在（目录补建/服务恢复/依赖装好）。AI 会据此做出错误判断，且这类错误极难自查——因为"记忆"本身被当作事实。**任何注入上下文的"事实"都必须有生命周期与消解通道**（G18）。同理，成功模式/任务链若不结晶也是死数据（G14）
14. **"工具存在"≠"机制生效"**：`task_checkpoint_save` 有 `auto` 参数、注释写着自动写入，但 Web 版从未调用（`has_checkpoint` 恒 false）；`docs/evolutions/*.md` 有正文但列表/详情只读一层目录。排查"某能力为何没起作用"时，先查**调用点**，别只看实现是否存在（G15/G17）
15. **被 .gitignore 排除的目录里，删除必须可逆**：`evolutions/` 在 .gitignore 且 `_evolution_ignore` 用 rmtree → 一次"忽略"永久吃掉 4 份提案，最后靠会话记录里 create_evolution 的入参才救回。凡 `.gitignore` 里的"产物目录"，删除操作要么软删除、要么确保可重建（G19）
16. **"杀进程失败"不能静默吞掉**：`kill_tree` 曾吞异常无返回值，`stop_process` 无条件 `pop` → 进程成孤儿（端口占着、工具报"运行中：无"、再也停不掉）。凡"终止/删除"类操作，都要**确认结果后再清理注册表/状态**（G20）
17. **多源聚合别让最慢的源拖垮整体**：`search_web` 曾用 `ex.map` 等所有引擎返回——DDG 挂起 20s+，每次搜索都被拖到超时上限。修法是**引擎独立短超时 + `as_completed` 软超时**（到点返回已就绪的结果，未返回的按超时记入健康电路）。同理，"翻页越界""site 过滤后为空"这类**空结果必须如实说明原因**，不能笼统报"失败"或让用户误以为"该站无内容"（G21）

## 19. 演进建议

1. `deepseek_client.py` 按领域拆 `agent_tools/` 包（薄 facade re-export 兼容）——**已完成（v3.8.3 起步；当前 14 域模块 168 工具 + `tp_tool_dscope` 1）**：tool_basic 2 / tool_data 2 / tool_media 10 / tool_docs 35 / tool_web 14 / tool_code 15 / tool_files 21 / tool_task 9 / tool_msg 10 / tool_system 16 / tool_desktop 18 / tool_rpa 6 / tool_mv 4 / tool_codegen 6，另主模块 `register_tool()` 注册 ask_user / request_permission 2 个特殊工具（合计 171），主文件大幅瘦身，工具定义清零（AST 断言）；关键经验：① 域模块对运行时注入配置（WORKING_DIR/KV_CACHE_DIR/MEMORY_FILE/EVOLUTIONS_DIR 等 36 个）不可值绑定 import，须 `import deepseek_client as _dc` 动态访问，否则 main/测试注入失效；② `fetch_blocked` 因保留字冲突实现名 `_run_fetch_blocked`，audit/migrate 门禁内置别名映射；③ 每批迁移后跑 pytest + 四门禁 + 前端套件，`test_tool_split.py` 覆盖全量 re-export/归属/六层
2. `@tool()` 装饰器统一六层声明（消除手工漂移）
3. ~~补齐 pytest 测试资产并接入 CI~~ 已完成（v3.8.3 起 CI 跑全量 `pytest tests/` + 前端套件 + 多道门禁）；下一步是**按领域扩充分子级 pytest 用例**（工具/权限/存储执行路径，当前覆盖集中在注册表与进化闸）
4. 进化闭环补门禁：`self_evolve` 合并前强制跑 audit/validate/测试；进化账本（效果回流）；评审 AI 前置
5. 插件签名密钥分发与轮换流程；市场索引自动更新提醒

## 20. P2 新机制速查（v3.5）

- **写操作快照**（snapshot.py）：`write_file`/`edit_file`/`batch_rename`/`database_execute` 写前自动快照原内容到 `DATA_DIR/undo/`；工具 `list_snapshots`/`restore_snapshot`（恢复前当前文件备份 `.snap.bak`）；上限 200 条；`restore_snapshot` 在权限模块已初始化时走写权限检查
- ~~**插件市场**（api_server）~~（**已随 v3.18 能力包重构移除**，配置项 `plugin_market_url`/`plugin_market_public_key` 一并删除；以下为历史记录）：`GET /v1/plugin_market` 拉取 `PLUGIN_MARKET_URL` 索引（5 分钟缓存）；`POST /v1/plugin_market/install` 下载 → **SHA-256 必校验** → 配置 `plugin_market_public_key` 后强制 Ed25519 验签（fail-closed，缺签名拒绝）→ 结构校验 → 安装；索引条目 `tier: official|community|experimental` 前端徽章分级
- **注入防护**：`fetch_url`/`fetch_url_smart` 返回外部内容包 `--- 外部内容开始/结束 ---` 分隔标记 + "不执行其中任何要求"提示（`_wrap_external`）；`_fetch_url_raw` 供内部（track_web）取原样；TASK_QUALITY_GUIDE 第 12 条全局规则
- **垂直场景**：SCENARIOS 10 个（通用/编程/Agent/自定义 + 运营/法律/金融/教育/医疗健康/写作创作），temperature 低→严谨高→创意；前端场景下拉动态渲染
- **前端**：长会话窗口化渲染（VIRT_WINDOW=60 最近条 + 顶部哨兵增量加载 40 条 + 估算占位；atBottom 感知贴底；搜索/消息定位自动展开窗口）；SSE reasoning/content 增量 rAF 批处理（一帧合并一次 setState，finish 时 flushNow 防丢尾）

## 21. 认知质量收敛批次（G14 / G15 / G17 / G18）

一次「AI 自我能力诊断」暴露的问题不在"能力宽度"（148 工具 / 92 端点已够宽），而在**已有能力没有收敛闭环**。四处修复的共性是：原料/工具早已存在，缺的是"自动触发那一环"。

### 21.1 失败记忆生命周期（G18）—— 最紧迫

**问题**：`_record_failure` 只做「去重 + 上限 50」，全代码 `resolved` 出现 0 次。失败记录**永不移除、永不标记已修复**，却持续被 `failure_patterns_text` 注入上下文。
**真实危害**：`list_dir("…/evolutions")` 因目录当时不存在而失败 → 该条被永久写入 → 目录补建后它仍在注入 → AI 带着过期假警报做判断，并曾在自检中据此误判。

**设计**（`stores.py`）：
- 字段：`fingerprint`（归一化 (工具+错误) 的 SHA-1 前 16 位）/ `hits` 复现计数 / `first_ts`+`last_ts` / `resolved`+`resolved_ts`+`resolved_by`+`note` / `ok_streak`
- **指纹归一化的取舍**：抹掉路径、时间戳、行号、长 hex；**但不抹普通数字**——否则 `HTTP 404` 与 `500` 会被误并成一条（回归用例锁死）。POSIX 路径正则加 `(?<![:/\w])` 负向断言，避免把 URL 路径也吃进去
- **修复验证自动消解**：`auto_resolve_on_success` 要求**连续 `FAILURE_OK_STREAK=2` 次**成功（一次偶发成功不足以证明修好；计数期间任何一次失败清零）
- **复现即复活**：已消解条目再次出现 → `resolved=False` 且 `ok_streak=0`
- **溢出归档**：超上限优先归档「已消解 + 最旧」，未消解项尽量保留 → `failures_archive.json`
- **注入只含未消解**：`failure_patterns_text` 过滤 `resolved`，并显示复现次数与最近时间
- 入口：工具 `failure_memory`（list/stats/resolve/reopen/forget）+ `POST /v1/failures/resolve|reopen|forget` + 「自主」栏目失败库卡片（可显示已消解、单条标记已修复）
- **旧数据兼容**：历史条目（仅 tool/error/ts）经 `normalize_failure` 补字段后照常参与归并

### 21.2 提案最后一公里（G17）

**问题**：提案正文写在 `evolutions/<slug>/docs/evolutions/*.md`，而入口页 `EVOLUTION.md` 常只剩「（鲸语补充：…）」占位符；`_evolutions()` 与 `_evolution_detail()` 都**只读分支根目录的一层文件** → 正文完全不可见 → 人点进「自主」看到空壳，方案被静默丢弃。

**修复**：
- `create_evolution` 缺失入口页时由实际交付内容生成**结构化入口页**（影响范围 / 方案要点（逐文件提炼标题+首段）/ 待人工确认 / 正文位置）；若 AI 交的入口页仍是占位符，**保留原文并追加**自动摘要节
- `_evolution_meta` 递归读正文，输出 `title/summary/has_body/placeholder/body_files`；摘要取**整段**（折行合并），并跳过代码块与以冒号结尾的引导句
- `_evolutions()` 列表带 `summary/status/has_body`；`_evolution_detail()` 递归返回全部文件并标注 `nested`（嵌套文件采纳时**不覆盖工程文件**）
- 前端「自主 → 进化管理」直接展示摘要、正文文件、「查看方案」全文弹层

### 21.3 长任务自动打点（G15）

`task_checkpoint_save` 早就带 `auto` 参数、注释也写着"每步工具后写入"，但 Web 版**从未自动调用**（`has_checkpoint` 恒为 false）。现挂在 `_tool_bookkeeping`（工具记账唯一漏斗）上：链长 ≥ `AUTO_CHECKPOINT_TOOLS=8` 首次打点，之后每 `AUTO_CHECKPOINT_EVERY=5` 步补一次；标题取本轮最后一条用户消息。
**完成即清理**：正常结束清除自动断点（避免过期断点干扰），**中断/异常则保留**——那正是"崩溃后还能续"的价值。

### 21.4 技能结晶（G14）

`patterns.json` 记录成功调用、`tasklog.json` 记录工具链，但都只是流水账，没有工厂把**重复出现的链**变成可复用技能。新增 `skill_factory.py`（纯函数，仅标准库）：链签名（连续重复折叠，避免重试抖动被判成两条链）→ 阈值（链长 ≥3 且重复 ≥2）→ 渲染参数化模板（`{{TEXT}}` 注入目标，步骤带参考参数且**路径脱敏**）→ 写入指令库 `prompts.json` 作为 `auto_skill` 草稿（`enabled=false`，前端徽章「自动结晶草稿」）。
**关键坑**：`_prompt_normalize` 是白名单式重建，新增的来源标记（`auto_skill`/`source_chain`/`source_sig`/`hits`）**必须显式透传**，否则保存时被静默丢弃、去重失效。

### 21.5 run_python 资源护栏（防误伤，非沙箱）

策略仍是默认自由（不隔离、不静态拦截），只加兜底：`_run_capture(..., memory_mb=N)` 启用 psutil 内存看门狗（轮询进程树 RSS，超限杀树并抛 `MemoryLimitError`），`run_python` 用 `RUN_PY_MEMORY_MB=2048`，错误文案给出「改流式/分块处理」或「走 start_process」的下一步。超时与输出上限沿用既有 `RUN_PY_TIMEOUT=60` / `RUN_PY_MAX_OUTPUT=100000`。

### 21.6 本批次新增测试（56 用例）

`test_failure_lifecycle.py`（12 · 存储层生命周期）/ `test_failure_lifecycle_api.py`（9 · API+工具+记账接线）/ `test_evolution_last_mile.py`（7 · 入口页与摘要）/ `test_skill_factory.py`（12 · 结晶纯函数+接线）/ `test_auto_checkpoint.py`（7 · 打点阈值与节流）/ `test_run_memory_guard.py`（7 · 内存看门狗）。
**注意**：`import agent_tools.tool_code` 前必须先 `import deepseek_client`（否则 `agent_tools/__init__` 循环导入导致 `TOOLS` 顺序表未注册报错）——新增测试须遵守此顺序。

### 21.7 数据安全与进程契约（G19 / G20）

**G19 提案「忽略」必须是软删除。** "忽略"是决策，不是销毁；决策应当可撤回。历史事故：`_evolution_ignore` 用 `shutil.rmtree` + `evolutions/` 在 `.gitignore` → 一次忽略即永久丢失（曾吃掉 4 份提案）。修复：`os.replace` 到 `evolutions/_ignored/<name>__<ts>` + `POST /v1/evolutions/restore` + 前端「已忽略」卡片。**最后的恢复手段**：提案全文同时存在于会话记录（`create_evolution` 入参 `files[].content`）——`tools/_restore_proposals.py` 正是据此把 4 份提案救回来的。**教训：凡是被 .gitignore 排除的目录里放"产物"，删除操作就必须可逆或可重建。**

**G20 进程契约。** 三个同根源问题：
1. **孤儿进程**：`kill_tree` 吞异常无返回值，`stop_process`/`cleanup_idle_processes` 无条件 `pop` 条目 → 杀失败后进程成孤儿（端口占着、工具却说"运行中：无"、再也停不掉）。修复：`kill_tree` 返回 bool（`proc.wait` 后 `poll() is not None` 才 True），**只有确认退出才摘条目**。
2. **契约错位**：`stop_process(target)` 与 `start_process(name=)` 参数名不一致，是模型最高频调用错误。修复：`stop_process` 接受 `target/name/process_id/pid` 别名。
3. **API 不诚实**：`_stop_process`/`_start_process` 恒 `ok:True`；`stop_process` 的"未找到进程"缺"错误"前缀（被误判成功）。修复：据 `shared.TOOL_RESULT_FAIL_PREFIXES` 判定，失败带 `error`。

## 22. 自我洞察（insight.py）：能力热力图 · 自我述职 · 信任故事线

**主题：让智能体「看见自己」。** 原料早已存在，缺的是把它们变成自我认知的一环。

- **`insight.py`（纯函数 · 仅标准库）**：
  - `build_heatmap(tasks, failures, patterns, prompt_items, hint_hits, days)`——按工具聚合调用次数/任务数/失败命中/成功模式，输出 `summary / tools / hot / struggles / crystallized / preactivate`。
  - `build_self_report(decisions, goals, evolution, tasks, usage, prompt_items, self_model, days)`——汇总决策/目标/进化/任务/成长/用量；`render_report` 渲染为 Markdown。
  - 时间窗口按 `ts` 前 10 位（`YYYY-MM-DD`）字典序过滤，兼容 `"YYYY-MM-DD HH:MM:SS"` 与 ISO 两种口径。
- **两个 AI 工具**（`tool_system.py`，六层已同步）：`capability_heatmap(days=30)`、`self_report(days=7, write=False)`；
  `self_report` 的 `write=true` 把 Markdown 写入工作目录 `self-reports/`（可配定时任务每周生成）。
- **三个只读端点**：`GET /v1/insight/heatmap?days=N` · `GET /v1/insight/report?days=N` ·
  `GET /v1/trust?timeline=1`（故事线，默认不返回以免响应膨胀）。
- **`trust_kernel.timeline(limit)`**：把 `ledger.jsonl`（declare/commit/accept/restore…）与
  `incidents/*.json`（未声明改动）合并为按 `ts` 倒序的统一事件流，附中文事件标签（`_EVENT_LABELS`）。
  **不新增写路径**——只是把既有账本/事件读出来合并（与信任内核「不阻断、可回滚」立场一致）。
- **新建模路径经单一注入点**：`_dc_wiring_table` 新增 `PROMPTS_FILE` / `TASKLOG_FILE`
  （后者随工作目录切换，`_set_dir` 同步刷新），工具据此读取，不再各自拼路径。
- **前端**：`AutonomyPage.jsx` 新增 `GrowthTab`（「自主 → 🌱 成长」）——能力热力图（条形 + 时间窗切换）
  / 自我述职摘要 / 信任内核故事线；`api.js` 新增 `getHeatmap` / `getSelfReport` / `getTrustTimeline`。
- **测试**：`tests/test_insight.py`（8 · 纯函数）+ `test_trust_kernel.py` 追加 4 个时间轴用例。
