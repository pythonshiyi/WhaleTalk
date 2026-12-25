# 模块地图（v3.35.0 Web 版）

本文档描述鲸语 WhaleTalk 当前（Web 架构）的模块构成与职责边界，供维护、重构与新增功能时定位。与旧 Tkinter 版（main.py）相关的拆分记录已随 Web 重构归档，不再维护。

> 规模口径（`tools/check_docs.py` 实测）：**153 个 Agent 工具**（11 组）· **114 /v1 端点** · 后端 153 个 pytest 文件 / 1490 用例 · 前端 48 个 node 套件；源码约 8.3 万行（根目录 4.1 万 + `agent_tools/` 1.9 万 + `webui/src` 2.4 万）。

## 能力裁剪记录（大脑 / 长期记忆 / 生命 已整体移除）

为解决「人格叙事挤占任务注意力 + 无条件记忆注入污染先验」两条问题，以下能力已从代码中**物理删除**（不是开关关闭）：

| 移除项 | 原文件 | 说明 |
|---|---|---|
| 鲸语大脑 | `brainkit.py` · `brain_api.py` · `brain_shared.py` · `brain_identity.py` · `brain_grant.py` · `brain_grant_adapter.py` · `brain/` | 身份/自我模型/目标/决策/快照/跨躯体迁移/授权 |
| 生命循环 | `life/` | 时间线/内驱/意图/代谢/睡眠/代价记录 |
| 长期记忆 | `memory_facade.py` · `memory_store.py` · `data/memory.json` | 记忆注入、自动提炼、待确认队列、血缘与作废语义 |
| 核心自我状态 | `data/self_profile.json` 与对应 Provider | 身份/偏好/长期目标/用户心智模型 |
| 鲸群社区 | `community_client.py` · `agent_tools/tool_community.py` | 依赖大脑密钥，随之移除 |
| Agent 工具 | 记忆 6 项 + 社区 4 项 | `tool_brain.py` 更名 `tool_task.py`，只保留任务基建（定时/检查点/流程/知识索引/失败模式） |
| `/v1` 端点 | `/v1/brain*` · `/v1/life*` · `/v1/memory*` · `/v1/community` · `/v1/self_profile` | 共 23 条 |
| 前端 | `Brain*.jsx` · `LifePage.jsx` · `AutonomyPage.jsx` · `brainNav.js` · 记忆页 | 一级入口「智能体」一并移除 |

**明确保留**（属任务能力，不是人格/记忆）：失败模式库、成功模式库、技能结晶、`knowledge_index/search`（目录 RAG）、任务检查点、定时任务、角色卡与角色记忆。

> 用户数据未销毁：`brain/` 与 `memory.json` 已归档到 `_removed_backup/`，确认无误后可自行删除。

---

## 分层总览

```
web_app.py（唯一入口：浏览器 + 托盘 + 快捷方式 + 依赖自检）
    │
    ▼
api_server.py（本地 HTTP API：REST + SSE，114 /v1 端点）
    │
    ▼
deepseek_client.py（能力引擎：DeepSeekClient + 153 工具 + smart_tools）
    │
    ├─ 基础设施：permissions / security / crypto / stores / stats / tokens / persistence
    │              ＋ trust_kernel（信任内核：自我修改的声明 / 核对 / 回滚）
    │              ＋ degrade（退化日志：静默降级收口）
    │              ＋ context_providers（上下文装配 Provider 表）
    │              ＋ tool_hooks（工具钩子管线：横切关注点收口）
    │              ＋ egress（出网账本：入网有 SSRF 底线，出网亦可审计）
    │              ＋ snapshot（写操作自动快照）/ insight（自我洞察）
    ├─ 工具底座：net_utils / search_utils / db_utils / pdf_utils / proc_utils / mdparse
    ├─ 配置体系：config_defaults / config_utils / profiles / themes / roles / templates / deps
    ├─ 扩展体系：capability（能力包/工具声明）+ plugin_system / whale_plugin（独立插件系统）/ fetch_blocked（按需）/ mcp_server（MCP 出口）/ mcp_client（MCP 入口）
    └─ 子包：wechat_writer（公众号写作）/ web_crawl（网页采集与检索）/ webui（React 前端）/ agent_tools（工具域模块）/ tools（开发门禁）
```

## 模块清单

### 入口与 API 层

| 模块 | 职责 |
|---|---|
| `web_app.py` | 唯一启动入口：启动本地 API、自动打开浏览器、系统托盘常驻、桌面/开始菜单快捷方式、开机自启、单实例、WebUI 自动构建（npm）、Python 依赖自检与自动安装 |
| `api_server.py` | 本地 HTTP API（标准库 `ThreadingHTTPServer`，无 Flask）：会话/配置/上下文/工具/文件/进程/能力包/指令库/工作台/TTS/审计/备份/更新等 **114 个 /v1 端点**（含失败记忆生命周期 `/v1/failures/resolve|reopen|forget`、技能结晶 `/v1/skills/crystallize`、文件全局搜索 `/v1/files/search` 与重命名 `/v1/files/rename`、运行时能力包 `/v1/capabilities`）；SSE 流式对话——**生成跑在独立后台作业线程**（`_ChatJob`/`_CHAT_JOBS`，见 TECH_NOTES §5.1）：切页/关标签/多标签页不打断，HTTP 线程只做订阅，无订阅者时作业兜底落盘；统一错误出口 `_fail`/`_fail_soft`（异常详情只落日志、前端收脱敏文案）；路径片段端点统一 `_valid_name` 校验；审批/询问双向通道；后台调度器 + 进程看门狗 + Webhook 接收端 + IM 轮询 |

### 能力引擎

| 模块 | 职责 |
|---|---|
| `deepseek_client.py` | 能力引擎（**薄 facade**）：**模型层**（默认 `deepseek-flash` / DeepSeek V4.1 Flash，2026-12-14 迭代至 V4.1-Flash-1214，原生多模态；可选 `deepseek-v4-pro` / DeepSeek V4 Pro，纯文本）客户端（thinking/多模态/流式/重试）+ `MODEL_ID`/`MODELS`/`LEGACY_MODEL_ALIASES`/`resolve_model`/`is_vision_model` 模型层、`DeepSeekClient.chat` 工具循环、六层工具注册表（`TOOLS`/`TOOL_CALL_MAP`）、smart_tools 智能调取（能力地图 + `activate_tools` 点菜 + 关键词预激活）、上下文压缩辅助、自我进化验证闸。**工具实现已全部迁出**至 `agent_tools/` |

> 演进建议：`deepseek_client.py` 已按「共享基建 → 六层注册表 → 客户端类」分层组织，但仍是单文件。可继续把共享基建按领域收拢，保留顶层薄 facade 做 re-export 兼容，用 `tools/audit_tools.py` 门禁护航。

### 基础设施（纯函数/低依赖，可独立复用）

| 模块 | 职责 |
|---|---|
| `permissions.py` | 权限模型（默认自由）：blacklist（默认放行 + 用户黑名单，`blocklist_enabled` 一键开关，出厂仅预置 169.254.169.254）/ whitelist（旧模式可回退）；路径/命令/网络判定；审计日志（只记不拦） |
| `security.py` | 网络主机判定/`_safe_url`：blacklist 模式 = 用户 `network.blocklist` + **SSRF 硬底线**（`_hard_floor_reason`：私网段/链路本地/保留段默认拦截、域名做 DNS 解析防重绑定；回环默认放行，可 `network.allow_loopback=false` 加严；`block_private=false` 或 `blocklist_enabled=false` 可关）；旧 whitelist 模式保留更严的 `_is_private_host` 判断；信任白名单（CIDR/域后缀） |
| `crypto.py` | API Key DPAPI 加密（`dpapi:` 前缀 + base64），fail-closed（加密失败绝不写明文） |
| `stores.py` | 本地 JSON 存取：最近产物/成功模式/失败模式/任务日志/定时任务（统一原子写）。**失败模式带生命周期（G18）**：`fingerprint` 指纹归并 + `hits` 复现计数 + `resolved` 消解状态 + 溢出归档 `failures_archive.json`；`failure_patterns_text` 只注入**未消解**项；`auto_resolve_on_success` 按「同工具连续 N 次成功」自动消解 |
| `stats.py` | 用量统计（按天×模型累计）+ 官方峰谷定价费用估算（`price_for(model, day)` 按**用量发生日**选价；未收录模型名回落当前价） |
| `tokens.py` | token 估算（tiktoken o200k_base，缺省回退 1.5 字符/token，对象身份缓存） |
| `runtime.py` | 显式 Runtime（路径/数据目录/配置/存储 DB 单例，可测试隔离） |
| `storage.py` | SQLite WAL 存储层（jobs + **sessions/messages 镜像与 `messages_fts` FTS5 trigram 全文检索**；JSON/JSONL 双写、回落兼容；启动幂等迁移历史会话） |
| `api/jobs.py` | api/ 子包：jobs / 执行轨迹 GET 领域逻辑（api_server 薄适配；P1-1 首个迁出域） |
| `api/{status,prompts,uploads,context,evolutions,tts}.py` | api_server 按域迁出（P1-1 第二批，共约 1,500 行）：能力/成本/状态/`build_situation`、指令库、上传与图片压缩、滚动摘要/`_compress_messages`/`_global_search`（优先 FTS）、进化提案、TTS 全链路。函数内经 `import api_server as _s` 调用期读取模块级全局（monkeypatch 语义不变），api_server 显式 re-export |
| `chat/{request,stream,loop,tools}.py` | 对话引擎阶段拆分（P1-1）：请求装配（RequestState/build_request_state/trailing 注入）、流式重试（run_stream_round）、循环辅助（轮次消息、拒答/空响应闸、assistant 落史、JSON 重试、计划闸门、LoopGuard）、工具执行（activate_tools、单工具执行、并发批次、结果回灌）；`DeepSeekClient.chat` 降至 299 行 |
| `persistence.py` | 原子 JSON 写入（mkstemp 唯一临时文件 + os.replace） |
| `snapshot.py` | 文件/数据库写操作自动快照（P2）：写/编辑/重命名/数据库写前备份原内容到 `DATA_DIR/undo/`，可列出/恢复（`list_snapshots`/`restore_snapshot` 工具）；上限 200 条自动清理 |
| `trust_kernel.py` | 信任内核（自我完整性）：让智能体对**自身授权代码**（permissions / security / crypto / snapshot / 自身）的改动**可声明 · 可见 · 可回滚**——`trust/baseline/` 可信副本（永不裁剪）+ `manifest.json` + `ledger.jsonl` + `incidents/` + `history/` + `quarantine/`；启动 `boot_check()`、工具层 `declare/commit`（经 tool_hooks 全局钩子，绝不阻断写入）、CLI `status/verify/diff/restore/accept/log`。**刻意不加限制**：能力一条不减，只让改动不可能悄悄发生（详见 [docs/信任内核.md](docs/信任内核.md)） |
| `degrade.py` | 退化日志（P0-3）：全项目静默 `except: pass` 的**唯一收口**——按 key 归并计数 + 节流日志 + 原子落盘；**critical 分级**（只让影响回答质量的降级进注入文本）；**永不抛出** |
| `context_providers.py` | 上下文装配（P0-2）：把「往系统提示里塞什么」变成**可枚举、可预算、可回执**的 Provider 表（name/priority/budget/critical/enabled/provide）；装配器统一排序、限预算截断、输出回执；失败走 `degrade` 而非静默；回执经 `GET /v1/context` 暴露 |
| `diagnostics.py` | 诊断包（v3.16.20）：把 degrade 账本 / 错误日志尾部 / 配置差异（凭据打码） / 工具与路由规模 / 可选能力 / 数据目录占用收成一份 JSON；每段独立 try，失败进 `collection_errors`；`GET /v1/diagnostics`（支持 `?summary=1`）与 `POST /v1/diagnostics`（导出到 `DATA_DIR/diagnostics/`），CLI `python diagnostics.py --export` |
| `jobs.py`（v3.24 新增） | **执行作业记录**：把「一轮生成」落成 `data/jobs/YYYY-MM-DD.jsonl`（只追加、不改写）。`fold_events()` 把事件流折叠成步骤（按 tool_call id 对齐，支持并行调用；无 id 时按同名最近一个合并），`build_record()` 产出状态/耗时/步数/失败数/用量，**只存参数与结果的前 200 字预览**（避免密钥/隐私落盘）；`list_jobs`/`get_job`/`summary` 供 `GET /v1/jobs`。所有 IO 失败只返回 False，绝不影响生成 |
| `capability.py`（v3.17 新增） | **能力主干**：运行时工具与内置工具共用 `toolkit` 注册表（`source=capability`）。manifest 校验（`api`/`p_` 前缀/`groups`/`perms` 缺一拒装）、六种执行体（`builtin_ref`/`http`/`cli`/`python`/`mcp`/`plugin`）、声明式最小权限（调用期强制）、超时+熔断（连续 3 次失败冷却 60s）+ 输出截断 + `degrade` 记账、`epoch` 温和失效卸载、`adapt_legacy()` 旧插件迁移桥。六层视图由 `deepseek_client.refresh_capability_layers()` 重建 |
| `tool_hooks.py` | 工具钩子管线（P0-1）：横切关注点的收口接缝——pre/post 钩子表 + `wrap()`，在 `toolkit` **注册处**统一包装执行体，任何调用路径都逃不掉。内置 `trust_declare`/`trust_commit`（全局）、`snapshot`/`egress`（声明式）。钩子抛错吞掉 + `degrade` 留痕；`functools.wraps` 保证签名不变 |
| `egress.py` | 出网账本（P1-A）：每一次**带内容出网**留痕（通道/目的地/字节数/摘要/结果）。**不阻断**；**默认不存明文**；达阈值向模型注入「出网留痕」。`EGRESS_SPECS` 声明式抽取——新增出网工具只需加一行。落盘 `DATA_DIR/egress.jsonl` |
| `mv_engine.py` | 自建 MV 引擎（不依赖任何外部程序）：`analyze`（BPM/节拍/能量）、`align_lyrics`（faster-whisper 词级 + 顺序短语映射的声学对轴）、`build_shots`（卡点分镜网格 + 选景）、`compose_frame`（**逐帧动画**：场景 + 转场 + 片头/片尾卡 + 字幕 + 角标）、`render_movie`（多进程分块 + **断点续跑** + 可选 GPU 融合 pass）、`encode_video`（帧序列 + 音轨 → mp4）、`dynamic_check`（镜内采样动感三判据）、`build_srt`、`verify_shots`；`render_frames`（旧每镜一张 PNG）保留兼容；被 `agent_tools/tool_mv.py` 的 `mv_produce` 消费 |
| `mv_tex.py` | 程序化影像**质感积木**（题材无关 · 沉淀自《山河砚》MV）：fbm 分形噪声、高斯模糊/缩放（cv2→PIL→numpy 逐级回退）、`neon_glow`/`scanlines`/`glitch`/`holo_grid`/`data_rain`/`ink_ripple`/`mountain_wire`、**时间连续** `film_grain`、`highlight_rolloff`（治死白）、中文路径安全 `imwrite_safe/imread_safe`、字体自动发现 + 字形预检（fontTools 可选）；只依赖 numpy/Pillow，cv2/pyopencl 为可选加速 |
| `mv_scene.py` | 题材无关**场景基元库**（12 个动画意象，`fn(H,W,t,ctx)->RGB float32`）：inkstone/mountains/sky/city/river/rain/eye/crowd/bridge/text_wall/flow/empty + `choose_scene`（按歌词关键词选景）；统一收尾（暗角→扫描线→故障→颗粒，顺序有物理含义） |
| `mv_qc.py` | 程序化影像**客观质检**（纯函数）：动感三判据（`frame_diff`/`structure_corr`/`grain_ratio` + `assert_dynamic`）、风格指标（霓虹饱和/冷暗底/边缘密度/死白占比）、`qc_frames`/`qc_frame_files`、`audio_sync`（逐样本相关 + 包络相关 + 偏移搜索）；只依赖 numpy（cv2 可选） |
| `gpu_accel.py` | GPU 加速层（可选 pyopencl，无 GPU 自动回退 CPU）：`device_info/selftest/benchmark`（实测 A/B，避免盲目上 GPU）、`grade/bloom/composite/gaussian_blur`（融合 pass + 显存常驻）；由 `hardware_accel` 工具暴露，供自研渲染管线调用（真实复盘：逐帧 NumPy/OpenCV CPU 合成打满 CPU 而 GPU 闲置，融合显存常驻 pass 实测约 4.5x） |
| `deepseek_client._ffmpeg_*` | ffmpeg 硬件编码自动选择（AMD AMF→NVIDIA NVENC→Intel QSV，1 帧实测通过才用）+ MV 分段并行渲染 |
| `genesis.py` | 创世化初始：让 AI 完全自主设定自己的「前半生」，产出多版候选供选 |
| `app_utils.py` | 布尔转换、空壳目录判断、清理、干净退出标记、隐私日志 |
| `proc_utils.py` | 进程树终止（Windows taskkill /T，防孙进程残留） |
| `shared.py` | cron 5 字段引擎（校验/匹配/错峰顺延）、峰谷定价判定、预算感知思考降档、本地路径正则、Windows OCR/Toast PowerShell 脚本、跨进程文件锁 `file_lock`、参数钳制 `clamp_*`、**工具域阈值与锁**（49 个工具阈值常量/锁统一归口，域模块 `from shared` 导入） |
| `themes.py` | 主题 token 定义（浅色/深色色板） |

### 直播角色 v2（本地 P0）

| 模块 | 职责 |
|---|---|
| `live/` | **持续在线的 AI 主播**：`events`（LiveEvent + 总线）/ `room`（观众关系·精力·情绪·话题，会话字段不落盘）/ `attention`（显著性打分：提问、点名、新观众加权；刷屏、复读、过期降权）/ `prompts` + `actor`（角色卡全量 → 一句台词，合规过滤 + 复读检查 + 兜底）/ `voice`（TTS 后台合成）/ `stage`（台词发布与 `audio_seq`）/ `director`（每秒 tick：回 / 自主开麦 / 沉默；限速待回队列）/ `simulator` + `simulate`（本地剧本与 CLI）。门面仍为 `live_engine.py`；设计见 [docs/直播角色.md](docs/直播角色.md) |
| `live_hud/stage.*` | 舞台页（立绘占位 + 气泡/字幕 + 弹幕流 + 人数/精力/情绪 + 模拟开关），OBS 可作浏览器源；数据走免 token 的 `/live/data` |

### 配置体系

| 模块 | 职责 |
|---|---|
| `config_defaults.py` | 版本单一源（`VERSION`）、默认配置、系统提示词、任务质量指南、内置指令库（24 条模板）、更新源、默认快捷键 |
| `config_utils.py` | 配置加载/规范化（字段钳制、非法值回退、新工具自动合并）/DPAPI 加解密保存；`load_config()` 返回**进程级共享对象**（只读），「读—改—写」须用 `mutable_config()` 取深拷贝副本 |
| `profiles.py` | Profile 多账号配置读写（API Key DPAPI 加密） |
| `roles.py` | 内置角色预设（通用/智能体/翻译官/代码评审/面试官/润色/心理/周报） |
| `personas.py` | 角色卡（网页角色扮演单一事实源）：`personas.json` 原子读写、内置角色、CRUD/复制、提示词拼装（性格/语气/背景/关系/示例/边界 + 不冒充真人等安全规则）；按会话绑定，仅注入 dialog 模式 |
| `persona_memory.py` | 角色级记忆：`DATA_DIR/persona_memory/<persona_id>.json` 原子读写、去重、检索、清空；与通用数据物理隔离 |
| `qq_onebot.py` | **本地 QQ 陪伴（OneBot v11 / NapCat HTTP）**：仅私聊；127.0.0.1 事件监听 + OneBot HTTP API 出站；每联系人独立会话/角色（`qq_state.json`）；文字 + 图片（下载后原生视觉）+ 语音转写（可选 faster-whisper）；默认关闭、访问令牌 DPAPI 加密、限流/静默时段/允许 QQ 号；回复走 dialog（无工具） |
| `qq_official.py` | **QQ 官方 Bot（API v2）**：AppID + AppSecret → Access Token → WebSocket Gateway；`C2C_MESSAGE_CREATE` 私聊、`msg_id + msg_seq` 被动回复；按 `user_openid` 独立会话/角色（`qq_official_state.json`）；文字/图片/语音 ASR；默认关闭、AppSecret DPAPI、openid 白名单、限流/静默；不依赖 NapCat/OpenClaw/Hermes |
| `templates.py` | 任务模板与试玩任务库 |
| `deps.py` | 依赖清单（可选/自动安装/重型）+ 安装执行（清华源，状态供前端轮询） |

### 工具底座

| 模块 | 职责 |
|---|---|
| `net_utils.py` | 模块级共享 httpx 客户端、安全请求/流式请求（逐跳 SSRF 校验）、重定向拼接校验 |
| `search_utils.py` | 搜索解析（Bing/DDG/360 正则）、HTML 去标签、结果去重与安全过滤、**伪结果剔除** `search_drop_junk`（剔掉搜索引擎自家的翻译/图片聚合/站内搜索页——它们与自然结果同构地混在 h3>a 里） |
| 搜索源（`shared._SEARCH_ENGINES`，14 个） | **通用网页** bing / so360 / duckduckgo（国内长期不可达，权重最低、熔断后让位）· **英文技术** github（相关度排序+stars≥10）/ stackexchange / hackernews · **中文技术** csdn / juejin / v2ex · **中文内容** bilibili / sogou_weixin · **社媒** weibo_hot（热搜，免登录）/ zhihu（热搜词，免签名）/ weibo（关键词搜索，**需配置 `weibo_cookie`**，未配置自动跳过）。聚合为**权重排序 + 轮转**，避免高产的通用引擎占满配额；每条结果带 `source` 标签。实测（2026-10）：贴吧全部入口被百度安全验证拦截（403），故不接入 |
| `db_utils.py` | 只读 SQL 校验（禁止关键字/分号注入）、UPDATE/DELETE 预览改写、表格格式化 |
| `pdf_utils.py` | PDF 页码范围解析、中文字体注册、Markdown→PDF 片段 |
| `mdparse.py` | Markdown 块/内联解析（纯函数，供渲染与工具复用） |
| `fetch_blocked.py` | 被墙站点抓取（代理节点发现 + Chrome TLS 指纹），**独立模块按需启用，分享可剔除** |

### 扩展体系

| 模块 | 职责 |
|---|---|
| `capability.py`（v3.17 新增） | **能力主干 / 工具声明**：manifest 装载与热替换见「能力引擎」小节；`create_capability` 工具让 AI 自建能力包，`docs/能力协议.md` 为接入标准；`exec.type=plugin` 可转发独立插件动作 |
| `plugin_system.py`（v3.34 新增） | **独立插件系统（whaletalk.plugin/1）**：manifest 校验、`.wtp` 打包/安全解压/安装/升级/回滚（失败恢复旧版状态并重新启用）/导出、子进程 JSON-RPC 运行时（worker/oneshot）、命令/定时 cron/Webhook 触发、配置 schema、权限托管（`ctx.call_tool`/`ctx.secret`/`ctx.ai_complete`→`host.ai.complete`）、工具贡献、卸载确认与私有数据备份、`origin` 源码目录与 reload 自动同步、CLI；`docs/插件系统.md` |
| `whale_plugin.py` / `plugin_worker.py` | 插件开发 SDK（`Plugin` 装饰器 / `PluginContext` / `JobManager` 后台任务与内置 `__job_status` `__job_cancel` / `ai_complete` / stdio 协议）与 PyInstaller 冻结模式的入口包装 |
| ~~`plugins.py` / `plugin_app.py` / `user_tools.py`~~ | v3.18 已物理删除（旧 `.wtplugin` 安装入口与旁路执行链一并移除）；仅 `capability.adapt_legacy()` 保留为迁移期一次性转换函数 |
| `mcp_server.py` | MCP over stdio 出口：供外部 host（Claude/Cline 等）调用 WhaleTalk 工具，纯标准库最小合规子集 |
| `mcp_client.py` | MCP over stdio **入口**（与上者相反方向）：让鲸语**消费**外部 MCP server 的工具（`list_servers`/`list_tools`/`call_tool`）。**已接线**：`load_into_runtime()` 在启动时把每个外部工具翻译成 `p_mcp_<server>_<tool>` 能力包（`exec.type=mcp`，后台线程装载、单 server 失败可降级）。配置 `config.json` 的 `mcp_servers`（默认 `[]` = 不连接任何外部 server），也可用环境变量 `WHALETALK_MCP_SERVERS`（JSON 字符串）覆盖；`python mcp_client.py list <cmd> [args...]` 可命令行自检 |

### 子包

| 模块 | 职责 |
|---|---|
| `agent_tools/`（14 模块 · 150 工具 + `tp_tool_dscope` 1） | 运行时工具域模块包（P0-1 巨石拆分完成）：<br>`tool_docs.py`（📊 数据与文档 · 35：Excel/SQLite/MySQL/PostgreSQL/PDF/Word/PPT/EPUB/MOBI/旧 doc/msg/压缩包 + doc_extract/doc_tables/docx_outline/docx_build/docx_check + HTML→PNG/PPT/PDF + 图表/设计工具）<br>`tool_files.py`（📁 文件与进程 · 17：read/write/edit/list/search_local/find_images/asset_*/clipboard/snapshot/delete/archive/batch_rename/process/environment_info）<br>`tool_desktop.py`（🖱 桌面与视觉语音 · 18：rpa_*/screen_find_click/vision_loop/tts*/speech_to_text/voice_chat_loop/image_generate/qrcode/media_ffmpeg/team_run）<br>`tool_rpa.py`（🖱 RPA 增强 · 6：rpa_windows/rpa_controls/rpa_control/rpa_uia/rpa_verify/rpa_flow——窗口锚点+控件+UIA+视觉回执+状态机）<br>`tool_system.py`（🔧 系统与项目 · 14：watch_files/recall_session/project_*/evolve/git/notify_desktop/app_manage/usage_report/create_plugin/plugin_manage/create_capability/list_my_capabilities/hardware_accel）<br>`tool_task.py`（🧠 知识与任务 · 9：knowledge_index/search、schedule_task、list/cancel_schedule、task_checkpoint_save/load、task_step_done、run_workflow）<br>`tool_code.py`（💻 编程与执行 · 13：run_python/run_command/run_lint/run_tests/verify/project_scaffold/dev_plan/get_status/project_map/find_symbol/code_lookup/write_code_project/pip_install）<br>`tool_web.py`（🌐 浏览器与网页 · 14：fetch_url/download_file/search_web/search_github/search_realtime/browser_navigate/web_screenshot/net_diagnose/fetch_url_smart/rss_fetch/webdav/call_api/track_web/fetch_blocked〔实现名 `_run_fetch_blocked`〕）<br>`tool_media.py`（🎨 媒体与图像 · 4：image_process/ocr_image/image_understand/screen_capture）<br>`tool_msg.py`（📧 邮件与消息 · 10：send_email/publish_draft/send_webhook/im_send/telegram_poll_updates/read_email/email_summary/agent_mail/run_wechat_writer/daily_brief）<br>`tool_codegen.py`（🎨 图像处理 · 3：image_inpaint/sprite_sheet/make_gif）<br>`tool_basic.py`（🔧 2：get_date/get_weather）· `tool_data.py`（📊 2：read_csv/write_csv）· `tool_mv.py`（🎬 3：mv_compose/mv_produce/lyric_align）<br>另主模块经 `register_tool()` 注册 2 个特殊工具（`ask_user`/`request_permission`）→ **153 个 Agent 工具** |
| `webui/` | React 前端（React 19 + Vite 8，无 UI 框架）：ChatPage/工作台/指令库/能力/设置；`chatHooks.js`（useBackendChat / useDataSources / 会话映射）与 `chatPageHelpers.js`（纯辅助 + 流式派生计算）为 P1-1 从 ChatPage 抽出的模块；权限页含「谨慎模式」一键开关；`ActivityStage.jsx` 为 AI 工作阶段动画（连接/任务规划搭建/思考/工具/输出/重试，消费 SSE `stage` 事件）；`webui/dist` 由 api_server 同源服务。渲染链路（纯数据 AST）：`longTextUtil.js`（解除 `@long-text` 包装）→ `mdParser.js`（块级 AST，流式安全 `code-open`）→ `mdInline.js`（行内 tokens，独立 RegExp 防 lastIndex 破坏）→ `mdHighlight.js`（零依赖高亮）→ `mdMath.js`（LaTeX 子集）→ `components/Markdown.jsx`（消费 AST）。**长会话渲染**：`msgUpdates.js` 提供不可变更新，配合 `Message.jsx` 的 `React.memo` 实现每帧只重渲染最后一条 |
| `wechat_writer/` | 公众号自动写作：sources（多信源采集）/ topic（选题去重）/ writer（三阶段写作）/ quality（质检重试）/ output（草稿箱+存档）/ history / llm / config |
| `web_crawl/` | 面向检索的模板化增量采集（`docs/网页采集.md`）：config（信源清单 + `data/web_crawl/sources.json` 覆盖）/ fetcher（每域名令牌桶 + robots + 退避重试）/ extract（RSS·Atom·JSON API·HTML 模板·JSON-LD·清洗·质量门·SimHash·分块）/ store（SQLite + FTS5 trigram + 近重复倒排 + gzip 快照）/ crawl（单源一轮闭环 + 检索）/ health（健康表 + 自动暂停/模板漂移/低产出动作）；能力出口 `capabilities/web_crawl_exec.py` + `web_crawl.json`（`p_web_crawl` / `p_web_crawl_search` / `p_web_crawl_health`） |
| `tools/` | 开发门禁：`audit_tools.py`（六层一致性，`--strict` 可入 CI）、`validate_tools.py`（smart_tools 全链路）、`island_check.py`（十层孤岛对账）、`check_docs.py`（文档数字 vs 源码实测） |
| `tests/` | 自举回归套件（153 个 pytest 文件 / 1490 用例）：注册表六层一致性、域模块拆分 re-export、进化闸、失败生命周期、上下文装配、退化日志、出网账本、信任内核、安全/权限/网络等；`self_evolve` 验证链自动回退跑全量 |

### 辅助脚本

| 文件 | 职责 |
|---|---|
| `bootstrap.py` | 跨平台引导器（替代原 start.bat/build_exe.bat）：建 `.venv` → 逐包安装核心依赖（死代理自动绕过、单包失败不阻断）→ 启动 `web_app.py`；`bootstrap.py check` 体检、`bootstrap.py build` 打包 |
| `backup.py` / `backup.bat` | 大版本更新前源码快照（`backups/WhaleTalk_v<版本>_<时间戳>.zip`） |
| `WhaleTalk.spec` | PyInstaller 打包配置（`python bootstrap.py build` 调用；前端内置，大型可选依赖排除） |

## 数据目录

运行数据位于 `C:\Users\<用户>\Documents\WhaleTalk\`：

| 路径 | 内容 |
|---|---|
| `config.json` | 配置（api_key 等敏感字段 DPAPI 加密） |
| `history/sessions/` | 会话文件（JSON）+ `sessions_index.json` 索引缓存 |
| `stats.json` | 用量统计 |
| `workspace/` | AI 产物工作目录 |
| `schedules.json` / `workflows.json` / `checkpoint.json` | 定时任务 / 流程 / 任务检查点 |
| `profiles.json` / `gateway_keys.json` / `prompts.json` / `capabilities/` | Profile 配置方案 / 按网关地址记忆的凭据（切换网关免重填 Key）/ 指令库 / 用户自建能力包（`*.json`） |
| `undo/` | 写操作快照（snapshot.py，200 条轮转） |
| `archives/` | 上下文压缩归档 |
| `egress.jsonl` / `degradations.json` | 出网账本 / 退化日志（append-only） |
| `logs/` | 审计日志 actions.log 等 |

> 信任内核数据（源码同级 `trust/`，已入 `.gitignore`，不入库）：`baseline/` 可信副本、
> `manifest.json` 指纹索引、`ledger.jsonl` 声明式账本、`incidents/` 未声明改动事件、
> `history/` 已声明改动历史、`quarantine/`（guard 模式）、`last_check.json`、`STATUS.md`。
> 首次运行自动 bootstrap（以当时代码为可信基线），故新克隆无需携带。

## 演进建议

### 已完成（保留记录，勿重复立项）

- ~~**工具声明单一源**~~ ✅ `@tool()` 装饰器 + `register_tool()` 已统一 schema/实现/分组/动作短语/预激活关键字（六层由注册表生成，`audit_tools.py` 转为兜底门禁）。
- ~~**P0-1 工具执行管线**~~ ✅ `tool_hooks.py`：横切关注点在 **`toolkit` 注册处**统一包装执行体，任何调用路径都逃不掉钩子；信任声明与快照已从逐个工具手接改为钩子/声明。
- ~~**P0-2 上下文装配 Provider 化**~~ ✅ `context_providers.py`：9 个来源变成 Provider 表 + 预算 + 回执，失败走 degrade 而非静默。
- ~~**P0-3 退化日志**~~ ✅ `degrade.py`：静默降级的统一出口，critical 分级 + 自我状态提示。
- ~~**P1-A 出网账本**~~ ✅ `egress.py`：入网有 SSRF 底线、出网亦可审计——每次带内容出网留痕，默认不存明文；达阈值向模型注入「出网留痕」。经 `tool_hooks` 一个钩子 + 7 处声明接入，**工具体零改动**。
### 待做（按杠杆排序）

1. **剩余横切关注点迁移进钩子（P0-1 第二步）**：`clamp_int` 参数钳制仍散在 6 个工具域模块 17 处，可改为 `@tool(clamp={...})` 声明 + pre 钩子；`batch_rename`/`database_execute` 的快照仍内联，可按需声明 `hooks=("snapshot",)`。**验收口径：工具函数体内不再出现横切调用。**
2. ~~**显式 Runtime 对象**~~ ✅ `runtime.py` 已落地（不可变 Runtime + `configure_runtime/get_runtime/reset_runtime`）；工具域经 `import deepseek_client as _dc` 动态读取运行态配置的方式仍按领域逐步收尾。
3. **继续瘦身 `deepseek_client.py`**：主文件保留共享基建 + `_TOOL_ORDER` 等顺序常量 + 六层构建 + 薄 facade；`chat/prompt.py`、`chat/metrics.py` 已抽出，`DeepSeekClient.chat` 的阶段拆分继续进行。配套能力已就绪（`toolkit.rebuild_layers` 多文件 AST、三门禁多文件扫描、`WhaleTalk.spec` 的 `collect_submodules`、`tests/test_tool_split.py`）。每拆一批跑 `tools/audit_tools.py --strict` + `tools/validate_tools.py` + `python -m pytest -q`。
4. **api_server 路由分层**：`api_server.py` 仍在单个 `_Handler` 内；`api/jobs.py` 已作为首个领域迁出（薄路由适配 + 依赖注入），其余领域按同模式继续迁入 `api/` 包（`test_api_routes.py` 护航）。
5. ~~**版本与发布纪律**~~ ✅ `tools/check_release.py` 已把 VERSION ↔ CHANGELOG 顶部 ↔ tag ↔ 文档引用做成门禁（`--check` CI 档 / `--strict` 发版档），并禁止未发版子标题写版本号。
6. ~~**前端 e2e**~~ ✅ `tools/e2e_smoke.py`、`tools/ui_smoke_e2e.py`（Playwright 冒烟）已接入 CI `e2e` job；组件级交互覆盖仍可继续扩充。
7. **测试资产**：按领域扩充分子级用例；`pytest tests/` 已接入 CI 与 `self_evolve` 验证链。

### 明确不做

- **不为"优雅"合并那 109 个端点**：CRUD 端点薄是特性不是缺陷。
- **不给 `write_file`/`run_python` 加拦截**：`run_python` 本就绕得过，工具层设卡只挡君子（详见 [docs/信任内核.md](docs/信任内核.md) 第 8 节）。
- **不合并 `snapshot.py` 与 `trust_kernel.py`**：两者生命周期语义不同（200 条轮转 vs 永不裁剪）。
