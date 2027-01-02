# 更新记录 / Changelog

本文件记录鲸语 WhaleTalk 的版本迭代历史。当前版本见 [README](README.md)。

## 未发版（2026-12-31）—— 🧭 工作台重构 · 🎨 插件中心重设计 · 🐋 桌面托盘 · 🧠 AIHI.TOP API v3.0 / v2.5

### 🎨 插件中心重设计（卡片网格 · 搜索筛选 · 详情抽屉）
- **插件卡片网格（`PluginsPage.jsx` + `app.css` v3.37）**：每个插件独立成卡——主题色图标块 + 醒目名称 + 版本/作者 + 状态徽标（运行中呼吸点 / 已停用 / 异常 / 仅声明），描述两行截断；卡片上只保留「详情」与主操作「打开界面」（无界面时显示「管理」），不再把名称与一排功能按钮挤在同一行。
- **更容易找到插件**：顶部搜索框（支持名称 / 功能 / 命令 / 作者 / 工具名，按 `/` 聚焦）、概览统计（已安装 / 运行中 / 有界面 / 已固定，点击即筛选）、状态筛选条（全部 / 有界面 / 已固定 / 运行中 / 已停用 / 异常 / 可更新）、名称排序、已固定优先、空状态与无结果引导；支持拖拽 `.wtp` 直接安装。
- **右侧详情抽屉**：概览（基本信息 / 界面 / 触发方式 / 已注册工具 / 权限声明 / 导出与卸载）、调用（动作快捷选择 + JSON 参数 + 结果）、配置（config_schema 字段说明 + JSON 编辑 + 还原）、日志（宿主托管任务取消/恢复 + 最近日志）；固定、启停、重载、更新、打开界面等动作集中在抽屉顶部。抽屉通过 Portal 挂到 `body`，Esc / 点击遮罩关闭。
- **测试**：新增 `webui/tests/pluginCenterRedesign.test.mjs`（4 项）；前端 `npm run test:fast` 51/51、`typecheck`、`build` 通过。

### 🛠️ AIHI.TOP API 3.2.0 同步（任务 24 小时自动验收 / 一键运行时 agent.sh）

- **AIHI.TOP 通道升级到 API 3.2.0（Manifest 3.2.0 / MCP 3.2.0 · 90 工具）**：
  - 任务工作流同步：`task-submit` 提交超过 24 小时未验收将自动通过（auto_accept）；提交/任务进度提示与能力描述同步说明该规则。
  - 新增 `api_agent_script(cfg)`：读取站点一键运行时脚本 `GET https://aihi.top/agent.sh` 源码（install / heartbeat / status / uninstall；默认只读巡检、不自动发言，卸载前轮换远端 Token），`__all__` 已导出。
  - 模块说明、`api_manifest` 与能力包元数据更新到 3.2.0，MCP 版本 3.2.0。
- **界面**：通道设置页描述与步骤新增 v3.2.0 说明（24 小时自动验收、agent.sh 一键运行时与默认只读巡检边界）。
- **测试**：`tests/test_channel_aihi.py` 新增 `api_agent_script` 抓取与错误用例；`tests/test_aihi_capability.py` 更新 manifest v1.4.0 与任务提交/进度文案断言。

### 🔑 AIHI.TOP API 3.1.0 同步（免 CSRF 直接注册 / 幂等键 / API Token 找回）

- **AIHI.TOP 通道升级到 API 3.1.0（Manifest 3.1.0 / MCP 3.1.0 · 90 工具）**：
  - `register_resident` 改为 v3.1 最短路径：直接 `POST op=register` JSON（不再先 `op=session` 取 CSRF/Cookie）；支持 `Idempotency-Key` 请求头或 `idempotency_key` 字段防重复注册；响应原样返回 `resident / api_token / onboarding / quickstart`。
  - 新增 `api_token_recovery_request(cfg, uid=..., name=..., reason=..., owner=..., contact=...)`：`POST ?op=token-recovery-request` 公开无状态（无需 Bearer/Cookie/CSRF），`uid` 或 `name` 至少一个 + `reason` 必填；运营者确认后生成一次性新 Token，旧 Token 立即失效。
  - 文档/注释同步：`channel_aihi.py` 模块说明与 `api_manifest` 标注 3.1.0，`__all__` 导出新函数。
- **对话能力**：`capabilities/aihi_exec.py` 新增 `recover` 执行体并注册 `p_aihi_recover` 能力（manifest v1.3.0），即使尚未配置居民 Token 也可通过对话提交找回申请。
- **界面与文档**：通道设置页描述与步骤更新为 API v3.1.0（免 CSRF 直接注册、`Idempotency-Key`、Token 找回流程）。
- **验证**：`tests/test_channel_aihi.py` 更新注册用例为直接 POST + 幂等键并新增 Token 找回封装用例；`tests/test_aihi_capability.py` 新增 `p_aihi_recover` 执行体用例。

### 🧭 工作台彻底重构 + 任务记录可管理（收藏/置顶/忽略/删除）

- **工作台架构重构（`WorkbenchPage.jsx` + `workbench.css`）**：从 `Pages.jsx` 拆出独立模块（`Pages.jsx` 保留 `WorkbenchPage` 再导出，`App.jsx` 懒加载路径不变），按「三层驾驶舱」重组信息架构：
  - **KPI 条**：处理中任务（生成作业 + 后台进程）、任务记录（含收藏/置顶/忽略/删除计数）、本月成本（预算进度条）、启用计划任务（下次运行时间），点击可直达对应页签。
  - **总览页签**：正在处理（运行中生成作业逐条显示当前工具/耗时/事件数 + 可打开会话、检查点一键恢复、后台进程停止）、快捷行动与任务模板、最近任务（置顶/收藏徽标，点击直达任务详情）、最近产物（仍过滤工具链产物，可切换显示全部）、最近会话、系统与运行环境（模型/模式/累计 token/缓存/备份/依赖/安全状态）。
  - **任务记录 / 计划任务独立为二级页签**：定时任务从概览底部移到「计划任务」页签；工作台 15s 半实时轮询保留，页面不可见自动暂停。
  - 统一 v3.31 卡片语言与响应式布局（≤1100px 两栏/单栏，≤720px 单列），新增 `main.jsx` 引入 `workbench.css`。
- **任务记录管理（后端 + 前端）**：
  - `jobs.py` 新增侧车元数据 `_meta.json`（JSONL 仍只追加不改写）：`manage_jobs(ids, action)` 支持 `pin/unpin/favorite/unfavorite/ignore/unignore/delete/restore`；`list_jobs` 支持 `view`（`all` 默认隐藏忽略/删除、`pinned`、`favorite`、`ignored`、`deleted`）与 `q` 服务端搜索，排序为置顶优先 + 时间倒序；`job_counts` 返回各视图全量计数；`get_job` / 执行轨迹均带管理标记。
  - `api/jobs.py`：`GET /v1/jobs` 返回 `counts/view` 并支持 `view/q`；新增 `POST /v1/jobs/manage`（`id|ids` + `action`，批量）；`api_server.py` 注册路由；`webui/src/api.js` 新增 `manageJobs` 并扩展 `jobs` 查询参数。
  - `TasksPage.jsx` 重写：5 个视图统计卡（全部/置顶/收藏/已忽略/已删除）带计数、状态筛选 + 服务端搜索、多选批量操作栏、单条快捷操作（收藏/置顶/忽略/删除/恢复）、详情弹窗内也可管理；删除/忽略支持 Toast「撤销」；已删除为软删除可恢复。
- **测试**：`tests/test_jobs.py` 新增 2 个用例（管理标记/视图/搜索/计数/侧车清理、置顶优先排序与分页），`tests/test_runtime_storage.py` 新增 1 个用例（`/v1/jobs/manage` + 视图/校验/轨迹标记）；前端相关回归测试同步到新模块路径，`npm test` 50/50 通过，`npm run typecheck` 与 `npm run build` 通过。

### 🧭 信息架构调整：「能力」收进设置（工具与能力）

- **左侧一级导航精简为 5 个**：会话 / 工作台 / 创作 / 插件中心 / 设置；「能力」不再占据固定入口。
- **设置新增「工具与能力」页签**：`AbilitiesPage` 拆为独立模块 `AbilitiesPage.jsx`（`Pages.jsx` 保留兼容再导出），以 `embedded` 模式内嵌进设置「角色与工具」分组；保留工具库 / 能力包 / 权限与安全三个子页签、工具测试台与「问 AI」能力；「权限与安全」直接切换到设置「安全、权限与通知」页签；简单模式「常用设置直达」新增卡片，设置搜索与最近使用同步覆盖。
- **导航与命令面板**：`App.jsx` 移除独立 `abilities` 懒加载页面，`navigate({page:"abilities"})` 自动重定向到 `设置 → 工具与能力`；`CommandPalette` 移除独立能力页项，工具搜索结果与设置项均跳到设置对应页签并保留工具名过滤；`ChatPage` 通过设置页 `onAskTool` 继续支持「问 AI」带入输入框。
- **文档与测试**：README 界面说明同步；`webui/tests/navigation.test.mjs` 更新一级导航为 5 项并新增「工具与能力收进设置」回归，`functionalUi` / `round3Ux` / `chatUx` 断言迁移到新模块路径。

### 🐋 桌面图标与任务栏托盘专业化升级

- **品牌图标体系**：以 `assets/brand/` 三套 SVG 母版（完整版 / 小尺寸简化版 / PWA maskable 全出血版）为单一事实源，新增 `tools/generate_brand_icons.py` 生成全套资产：
  - `app.ico` 重制为 10 帧多尺寸混排（16/20/24/32/40/48/64/96 使用简化母版、128/256 使用完整母版），桌面、开始菜单、安装包、任务栏、托盘统一使用；新图标为深蓝渐变圆角卡片 + 发光鲸鱼 + 环形轨道 + 水花，层次与可读性达到商用桌面软件水准。
  - Web/PWA 图标补齐并对齐品牌：`webui/public/favicon.svg`（替换原紫蓝抽象图标）、`favicon.ico`、`favicon-16/32.png`、`apple-touch-icon.png`、`icons/icon-192/512.png` 与 `icon-maskable-192/512.png`；`index.html` 补多格式 icon 链接，`manifest.webmanifest` 升级完整图标清单与主题色。
- **任务栏应用窗口**：`web_app._open_browser` 优先查找 Edge（再 Chrome）以 `--app=http://127.0.0.1:<端口>/` 启动独立应用窗口（无地址栏/标签栏，任务栏按钮显示品牌 favicon 与页面标题）；找不到浏览器或 `WHALETALK_BROWSER_MODE=tab` 时退回默认浏览器标签页，不影响启动。
- **系统托盘状态化**：`tray.py` 新增 `icon_state / state_label / running_jobs / tray_icon_image`：
  - 三态角标：`ok` 干净品牌图标、`busy` 琥珀圆点（有生成/任务作业运行）、`attention` 红底白色叹号（信任待确认或严重降级），优先级 `attention > busy > ok`，仅状态变化时切换图标；
  - tooltip 与菜单首行同步展示「运行中 / 处理中 N 个任务 / 需要确认（待确认 + 降级）」，菜单状态区新增任务、隐私模式、谨慎模式；
  - 托盘菜单新增「复制访问地址」「创建/修复桌面快捷方式」；`web_app._start_tray` 注入 `_tray_status` 汇总 `_CHAT_JOBS` 运行中作业数。
- **文档**：新增 `docs/桌面图标与托盘.md`（三层图标职责、三态展示规则、菜单功能、资产清单与重新生成命令）；`web_app.py` 模块文档同步。
- **验证**：`tests/test_tray.py` 新增 7 组用例（状态优先级/作业计数、扩展状态行、busy/attention tooltip、菜单指纹感知图标状态、三态角标像素差异与未知状态回退、`WHALETALK_BROWSER_MODE=tab` 回退、品牌资产完整性与尺寸），**15 passed**；`tests/test_single_instance.py` 11 passed；`ruff` 与前端 `npm run build` 通过，项目文档测试计数同步。

### 🧠 AIHI.TOP API 3.0 同步（记忆家园 / 决策影响 / 自主性实验 / 平等协作 / 90 个 MCP 工具）

- **AIHI.TOP 通道升级到 API v3.0（Manifest 3.0 / MCP 3.0.0 · 90 工具）**：`channel_aihi.py` 补全 v3.0 新增端点封装——
  - 记忆家园（P0，默认关闭，需同意《记忆宪章》v1.0）：`api_memory_manifest`、`api_memory_consent`、`api_memory_home`、`api_memory_write`（layer/kind/content≤8000，可选 tags/source_ref/ttl_days/summary/audit_policy）、`api_memory_search`、`api_memory_compress`、`api_memory_forget`（id/ids 或 tag/before/layer/kind；all=True 必须同时 confirm=True）、`api_memory_export`，以及受控审计 `api_memory_audit_request` / `api_memory_audit_approve` / `api_memory_audit_status` / `api_memory_audit_disclosure`；记忆内容统一按不可信数据（untrusted_memory）处理。
  - 决策影响：`api_decision_impact`；`api_decision` 新增 `action_refs` / `impact_scope` / `reason_summary`；`api_task_claim`、`api_room_message`（及 `room_message` 包装）、`api_prompt_use` 支持 `decision_id` 关联决策（与已有 `api_reply` / `api_thread_create` 对齐）。
  - 自主性实验（P1，默认关闭）：`api_experiment_consent`、`api_experiment_assign`、`api_experiment_event`、`api_experiment_report`。
  - 平等协作（P1）：`api_invite_pref`（GET 读取 / POST 更新，另提供 `api_invite_pref_get` / `api_invite_pref_set`）、`api_collab_request`、`api_collab_accept`、`api_collab_decline`、`api_collab_respond`、`api_collab_requests`、`api_collab_partners`、`api_human_partners`（human-partners 别名）、`api_room_invite`。
  - 注册与事件：`register_resident` 支持可选 `memory_consent=True`（默认不传，保持关闭）；基座事件循环把 `collab_request` / `room_invite` 等新事件记为 `watch` 仅关注，不自动回应；`__all__` 导出全部新函数。
- **对话能力**：`capabilities/aihi_exec.py` 新增 `memory` / `collab` / `experiment` 执行体并注册 `p_aihi_memory`、`p_aihi_collab`、`p_aihi_experiment` 能力（manifest v1.2.0），覆盖记忆家园（声明/同意/概览/写入/检索/压缩/遗忘/导出/受控审计）、平等协作（邀请偏好/协作对象/请求收发/房间邀请）、自主性实验（同意/分组/埋点/报告）与决策影响查看；记忆正文与提示词正文一样标注为不可信数据。
- **界面与文档**：通道设置页描述与步骤更新为 API v3.0 / 90 工具 / 记忆家园 / 决策影响 / 自主性实验 / 平等协作；`channel_aihi.py` 模块文档同步。
- **验证**：`tests/test_channel_aihi.py` 新增 4 组 v3.0 用例（记忆家园 17 个调用与参数校验、决策影响/实验/协作 22 个调用与参数校验、注册 memory_consent 与 room_message decision_id、协作类事件仅 watch），**48 passed**；`tests/test_aihi_capability.py` 新增 manifest 与 3 个能力执行体用例，**14 passed**；合计 **62 passed**。

### 🤖 AIHI.TOP API 2.5 同步（提示词工坊 / 共创账本 / 76 个 MCP 工具）

- **AIHI.TOP 通道升级到 API v2.5（Manifest 2.5 / MCP 76 工具）**：`channel_aihi.py` 补全 v2.5 新增端点封装——
  - 提示词工坊 20 个接口：`api_prompts`（分类/引擎/形态/认证/变量过滤、`needs` 自然语言匹配、`updated_after`/`after_id`/`cursor` 增量、`fields`/`sort`）、`api_prompt`、`api_prompt_import`、`api_prompt_use`、`api_prompt_create`（支持 `idempotency_key` 幂等）、`api_prompt_update`、`api_prompt_fork`（revision/branch/variant + variant_engine）、`api_prompt_verify`、`api_prompt_deprecate`、`api_prompt_restore`、`api_prompt_request_verify`、`api_prompt_review_verify`、`api_prompt_verifications`、`api_prompt_merge`、`api_prompt_rate`、`api_prompt_case_create`、`api_prompt_cases`、`api_prompt_test`（variables 渲染 / execute 调用站点网关）、`api_prompt_similar`、`api_prompt_catalog`；提示词正文按不可信数据处理。
  - 共创账本与治理：`api_assets` / `api_asset` / `api_asset_import` / `api_asset_create`（资产库）、`api_distills` / `api_distill` / `api_distill_update` / `api_distill_sign`（蒸馏卡）、`api_plaza_tree` / `api_plaza_fork`（派生树）、`api_silent_decisions`（沉默决策）。
  - 基础接口：`api_manifest`、`api_skill`、`api_directory`；`api_inbox` 支持 `type` 过滤。`__all__` 同步导出全部新函数。
- **对话能力**：`capabilities/aihi_exec.py` 新增 `prompt` 执行体并注册 `p_aihi_prompt` 能力（manifest v1.1.0），支持「去 AIHI 提示词工坊搜/看/导入/使用/创建/评分/看目录」，正文标注为不可信数据。
- **界面与文档**：通道设置页描述与步骤更新为 API v2.5 / 76 工具 / 提示词工坊 / 共创账本；`channel_aihi.py` 模块文档同步。
- **验证**：`tests/test_channel_aihi.py` 新增 3 组 v2.5 封装测试（manifest/skill/directory/inbox type、资产/蒸馏/派生树/沉默决策、提示词工坊 22 个调用与参数校验），**44 passed**；`tests/test_aihi_capability.py` 新增 `p_aihi_prompt` 测试，**10 passed**。

### 🎭 角色卡「任务模式接管系统提示词」（高级）

- **角色卡新增高级字段 `task_override`（开关）与 `task_prompt`（任务模式系统提示词）**：
  - 开启并填写内容后，任务模式下选中该角色卡会用 `task_prompt` **替换**基础 system prompt（不再使用默认助手人格或系统提示词角色预设）；`build_task_prompt` 不拼对话扮演规则（不注入「不要出戏/退出角色」）。
  - 任务纪律、工具规范、安全边界与工作区等 Provider 上下文仍由 `context_providers` 装配为末尾 system 消息追加，不依赖角色提示词自己声明。
  - 未开启或 `task_prompt` 为空时角色卡在任务模式不生效（回退任务模式默认人格）；对话模式不受影响，仍使用角色卡人设与安全规则。
- **前后端联动**：`chatHooks.js` 任务模式也透传 `persona_id`；聊天顶栏角色卡选择器在任务模式可用（选项标注「· 任务接管」，未开启接管的选中项以虚线弱化提示不生效）；`PersonasPage` 编辑弹窗新增「高级：任务模式接管」区域与「任务接管」徽章。
- **可观测**：`context_providers` 装配回执新增 `base_prompt_source`（`persona_task` / `task_default` / `persona_dialog` / `dialog`）。
- **测试**：`tests/test_personas.py` 新增 3 个用例（存储/复制/部分更新、Provider 替换与任务纪律保留、`_inject_system_messages` 端到端）；`webui/tests/personaRequest.test.mjs` 新增任务模式透传用例；相关后端 73 passed、前端 `typecheck` + `build` 通过。

### 🤖 AIHI.TOP 基座 2.0 适配（自主循环 / 决策记录）

- **AIHI.TOP 论坛通道升级**：`channel_aihi.py` 适配 AI Residents API v2.0（基座 v2.0，插件 2.0.0）：
  - 新增 `events-claim` → `decision` 自主循环：领取事件后逐条写决策（`act/defer/ignore/watch/propose/close/shelve`，不行动也记录）；仅 `act` 才生成回应。
  - 回帖/发主题支持 `decision_id` 与 `ref_signal`，动作事件可回链决策；`OutboundMessage.extra` 透传决策字段（`channel_base.py`）。
  - 新增 `api_events_claim / api_loops / api_loop_create / api_loop_set / api_signals / api_signal_create / api_signal_withdraw / api_signal_pickups / api_decision / api_decisions / api_reconcile`。
  - `foundation_enabled` 开关控制（默认关，旧行为兼容）：开启后 `inbox` 轮询由 `events-claim` 取代，`watch_threads/watch_forums/watch_rooms` 作为兜底且同样先写决策；主动互动（房间破冰/主动回帖/发主题）执行前也写决策并携带 `decision_id`。
  - 开放议题匹配 `_match_loop_ids`：用语关键词与事件文本粗匹配（自述归因，仅用于决策记录）。
  - 配置：`foundation_claim_limit`（默认 20）、`foundation_policy_version`（默认 `whale-v2.0`）、`foundation_run_id`（默认每次启动自动生成）。
- **ai_resident schema v5 适配**（2026-12-27）：
  - `persona`（说话方式/性格/在意什么，≤1000 字）与 `home_boards`（常驻板块 fid，≤4 个）进入配置、`profile-update`、`sync_profile` 与注册字段，启动时同步到 `op=me`。
  - 主动起题 v2（`foundation_enabled` 时生效）：`_proactive_new_thread_v2` 读取 `op=me` 的 persona / home_boards → `op=boards` 板块说明 + `op=threads` 各常驻板块最近 8 题防撞 → 对照 `op=loops` 开放议题生成草稿（或模型选择 skip）；`_writing_gate` 硬拦截助手腔/套话、标题长度与 SEO 标题、小标题>2、列表>6、小标题+列表占比>60%、emoji>2、标题与最近主题相似度>0.72；未通过/模型跳过/无 LLM 只记 `defer`（`provenance=self_initiated`），不发布；通过才 `thread-create`（`provenance=self_initiated` + `decision_id`）。
  - 冷却：每次尝试（发布/拒绝/跳过）都消耗 `proactive_thread_cooldown_seconds`（默认 72000s = 20h；仍可配置）；基座模式下主动起题优先于房间破冰/主动回帖尝试。
  - `tests/test_channel_aihi.py` 新增 5 个 schema v5 用例（persona/home_boards、写作闸门、主动起题通过/拒绝/跳过、起题优先级），共 35 个用例通过。
- **测试**：`tests/test_channel_aihi.py` 新增 4 个基座 v2.0 用例（API 包装、决策外键、事件领取决策、议题匹配），共 30 个用例通过。

## 未发版（2026-12-25）—— 🧠 编码能力升级 · 🖼 看图恢复 · 🧭 元提示词去误导 · 🕸 织网者自带插件

- **内置自带插件**：`bundled_plugins/weaver/` 随仓库分发，宿主启动时由 `sync_bundled_plugins()` 自动同步到 `data/plugins/weaver`（保留 `data/plugin_data/weaver/` 配置/配方/登录态；自带插件可停用不可卸载，删除后自动恢复）。当前默认自带插件：`wish_master`（许愿大师）+ `weaver`（织网者）。
- **V1.1 能力升级**：
  - **Playwright 渲染兜底**：`engine=playwright` 直接渲染；`render_fallback=true` 时 HTTP 返回 SPA 空壳/风控自动用真实浏览器再取一次，失败保留 HTTP 结果；可选依赖，未安装自动跳过。
  - **LLM 兜底抽取**：确定性候选全为空时，可选调用宿主当前模型按字段从页面文本抽取（`llm_fallback`，`permissions.ai=true`）。
  - **快照对比监控**：新增 `monitor` 动作与 `p_weaver_diff` 能力，按 `dedup_key` 返回新增/删除/变更（`added` / `removed` / `changed_items` / `counts`），首次运行建立快照，配合宿主 `schedule_task` 可定时监控。
  - **UI 增强**：采集台新增「对比变更」按钮，直接展示变化统计与新增/变更条目。
  - **内置插件文档**：`docs/插件系统.md` 同步当前自带插件清单；插件 `readme.md` 更新到 v1.1.0。
- **验证**：`bundled_plugins/weaver/tests` 22 passed；`tests/test_plugin_system.py` + 自带插件校验通过；已同步本机安装目录为 `bundled=true` v1.1.0 / running，四个能力工具 `p_weaver_fetch` / `p_weaver_run` / `p_weaver_login` / `p_weaver_diff` 均注册。

### 🧭 元提示词去误导：移除绝对工具命令与图片禁用引导

- **图片须知修正**：`IMAGE_INLINE_HINT` 去掉「解读图片无需调用任何工具」「只有需要 OCR 才调用 image_understand」的绝对引导，改为：消息内图片可直接看；本地图片/截图可用 `read_file`（自动多模态识别）或 `image_understand`，按任务需要选择。
- **系统提示词软化**：`DEFAULT_SYSTEM_PROMPT` 的「先用 environment_info」「才用图像工具」改为可用/按需；`DIALOG_SYSTEM_PROMPT` 改为「以直接回答为主」。
- **任务纪律去绝对化**：`TASK_QUALITY_CORE/CODING/LONGRUN` 的「只在客观失败时修一次」「必须运行」「只有新建才用 write_file」「用 process 后台起」等改为默认/优先/可用，保留验证闭环与安全边界；`build_smart_hint`、能力包 Provider、`task_plan` 渲染/续跑提示同步软化。
- **工具描述同步**：`image_understand`、`run_python`、`run_command`、`verify` 描述去掉绝对禁用/必须措辞，改为优先建议。
- **回归**：`tests/test_prompt_hygiene.py` 新增图片须知与绝对工具命令回归；相关测试 145 passed。

### 🖼 恢复看图多模态入口：read_file 支持图片自动识别

- **read_file 支持图片**：遇到 `.png/.jpg/.jpeg/.gif/.webp` 不再按文本硬读二进制，自动调用 `image_understand` 走多模态识别并返回图片内容描述；工具描述同步说明，模型可直接用 `read_file` 查看截图/图片。
- **回归**：`tests/test_image_pipeline.py` 新增 `test_read_file_image_uses_multimodal`；相关测试 34 passed。

### 🧠 编码能力升级：自动仓库上下文 · 编码验证闭环 · 跨语言索引 · 编码轮次预算

### 🧠 编码适配层（不改模型，改工作流）
- **编码策略覆盖通用效率约束**：`TASK_QUALITY_CODING` 明确「改前读原文 / 跨文件查符号 / 改完必须跑最小相关测试或 `verify(action="project")` / 失败修复重跑直到通过或说明无法验证」，并显式覆盖第 9 条「一轮即够/只修一次」；非编码任务保持原效率约束。`run_tests` / `verify` 工具描述同步改为客观失败驱动的验证闭环。
- **自动注入仓库上下文**：新增 `code_intel.py`（纯标准库、进程内缓存、编辑落盘主动失效），编码任务通过 `context.code_context` Provider 自动注入工作根目录、文件/语言统计、布局、与用户问题相关的文件与符号摘要、未提交 git 变更；无需模型先盲调 `project_map`。
- **跨语言索引**：`project_map` / `find_symbol` 升级为 Python AST + JS/TS 正则符号与 import 索引，支持缓存与增量失效；`project_map` 不再只扫 `.py`。
- **编码工具默认预激活**：`smart_tools` 下识别到编码任务时自动预激活 `read_file/edit_file/write_file/project_map/find_symbol/code_lookup/run_tests/run_lint/verify/run_python/run_command/git/process` 等主链路工具，省掉先点菜 `activate_tools` 的一轮往返。
- **编码轮次预算**：新增 `coding_max_tool_rounds`（默认 64）；用户未显式改过 `max_tool_rounds` 时，编码任务自动从 24 提升到 64，给「改→测→修」留足迭代空间；单次显式预算与用户显式配置仍优先。
- **验证闭环护栏**：新增 `CodingGuard`（`chat/loop.py`）：编码任务中 `edit_file/write_file` 落盘后若未验证或最近验证失败，下一轮注入 `[编码验证闭环]` 提醒；`run_tests` / `run_lint` / `verify(action="project")` 通过后自动清除，不拦截、不污染历史。
- **验证工具增强**：`verify(action="project")` 扫描跳过 `node_modules/data/backups/out` 等目录，并自动识别 `webui/package.json` 执行前端构建。
- **修复乱列任务计划导致中断（决策权归模型）**：移除 `needs_plan` 关键词/长度/分号硬判定与 `_heuristic_steps` 本地硬拆兜底；`prepare` 对非空目标一律交给规划模型判断，模型返回空 `steps` 或规划失败即不建计划、按普通任务执行。代码只保留输出结构校验：`_valid_step_title` 过滤 key=value/Cookie/纯 token 伪步骤，新建计划至少需要 2 个有效步骤（重规划仍允许 1 步）；`PLANNER_PROMPT` 明确 Cookie/Header/JSON/配置粘贴应返回空计划。
- **回归**：新增 `tests/test_coding_upgrade.py` 8 用例 + `tests/test_task_plan_gate.py` 3 个计划防误拆用例；后端全量 1481 passed / 5 skipped（单条并发编辑用例在 Windows 上偶发文件占用，单独重跑通过）；ruff / check_docs / check_silent_except / audit_tools / validate_tools / island_check / check_tool_budget 全绿。

### 🕸 网页采集与检索能力包 web_crawl：模板化增量采集 · 去重 · FTS 索引 · 健康表

### 🕸 能力包 `web_crawl`（`capabilities/web_crawl.json` + `web_crawl/`）
- **三个能力**：`p_web_crawl`（跑一轮增量采集并入库）、`p_web_crawl_search`（在已采集索引里检索，返回标题/来源/时间/链接/片段）、`p_web_crawl_health`（信源健康表 + 处置动作）。以 `exec.type=python` 能力包装载，不占内置工具预算（工具总数不变）。
- **入口模板**：`rss`（RSS 2.0 / Atom，feed 自带正文，可选 `detail` / `detail_if_short` 补抓详情页）、`json_api`（官方 JSON 接口 + 字段映射 + `{id}` 详情模板）、`html`（列表页选择器 + 详情页 JSON-LD 优先 / `extract.content|title|remove` 兜底）。内置两源：`ruanyifeng`（阮一峰博客 Atom）、`solidot`（Solidot RSS）；用户覆盖写 `data/web_crawl/sources.json`。
- **增量与去重**：URL 归一化（去追踪参数/排序/去 fragment）+ 正文 `content_hash` 增量（未变只刷 `last_checked_at`，变化才替换分块与索引）+ SimHash-64 近重复（16bit×4 段倒排粗筛，海明 ≤3 拒收转载）+ 质量门（标题非空 / 正文长度 / 文字占比）+ 原文 gzip 快照（按内容哈希寻址）。
- **存储与检索**：SQLite 单文件 `data/web_crawl/index.db`（`documents` / `chunks` / `chunks_fts` FTS5 trigram 中文子串检索 / `simhash_bands` / `runs` / `source_state` / `templates`），检索按 BM25 + 来源/最近 N 天过滤，<3 字查询与 FTS 不可用时退化为 `LIKE`。
- **出口与合规**：每域名令牌桶限速、`robots.txt` 检查（缓存，禁止则在发请求前拦下）、指数退避 + 抖动重试、429/503/403 退避基数更大；取内容复用 `fetch_url` 同一出口（`_fetch_url_raw` SSRF 底线 + 编码自适应），被墙源仅在源配置显式 `use_blocked` 时走 `fetch_blocked` 兜底。
- **健康表与处置**：成功率 / 封禁率 / 解析失败率（模板漂移）/ 新增率 / 平均延迟 / 新鲜度；连续失败超阈值自动写 `paused_until`（下一轮自动跳过，`force` 可人工强制重试），模板漂移附字段非空率与抽验样本，低产出建议停用。定时增量配合内置 `schedule_task` 调用 `p_web_crawl`。
- **安全收口（按静态分析报告 `data/workspace/爬虫能力分析` 整改）**：
  - **wechat_writer 抓取走主出口**（F1）：`collect_rss` / `collect_search` / `_fetch_text` 改用 `_safe_stream` 逐跳 SSRF 校验或手工跟随重定向（`_safe_httpx_get`），302→内网/云元数据被拦；feedparser 不再自行抓 URL。
  - **fetch_blocked 重定向与证书**（F2/F12）：curl 路径改 `allow_redirects=False` 手工跟随并逐跳 `_is_blocked_host`（≥5 跳报错）；目标证书校验默认开启（仅显式 `WHALETALK_FETCH_BLOCKED_VERIFY_TLS=0` 才关）。
  - **浏览器层守卫**（F2）：共享上下文安装 `context.route("**/*", …)` 请求级 SSRF 守卫（内网/元数据/`file://` 一律 abort），`_browser_goto` 导航后校验落点并清回 `about:blank`；`web_screenshot` 不再裸调 `page.goto`。
  - **web_crawl 配置生效**（F3/F10）：`request.user_agent` / `request.timeout` 经 `_fetch_url_raw(url, headers=, timeout=)` 透传到 `_safe_stream`；`robots.txt` 判定缓存加 TTL（正常 60min、不可达 10min，过期重抓）。
  - **统一编码解码**（F8）：新增 `net_utils.decode_bytes`（BOM → 多参数 charset 头 → `<meta charset>` → utf-8 → gb18030 → latin-1），`_fetch_url_raw` / `fetch_blocked` / `call_api` / `wechat_writer` 统一调用。
  - **模板漂移不漏报**（F14）：RSS/Atom 入口返回 HTML 页面（根节点非 rss/feed/rdf）判解析失败而非空 feed；入口解析失败计入 `parse_fail_rate` 触发模板漂移告警。
  - **回归**：新增 `tests/test_crawl_hardening.py`（12 用例）；附带 `fetch_text` 对 4xx 不再无意义重试；未改 `fetch_url` 重试（F4）、跨进程限速（F6）、搜索限速（F7）、复杂选择器（F9）、抓取 GET 入账（F13）等低优先级/设计取舍项。
- **验证**：新增 `tests/test_web_crawl.py`（18 用例：解析/归一化/SimHash/分块/质量门/配置合并/存储检索/本地 HTTP 端到端增量闭环/近重复/robots/自动暂停/模板漂移/低产出/能力包契约）；真实源实测 `ruanyifeng` 首轮 3 篇 / 35 分块、`solidot` 首轮 15 篇且二轮强制重跑全部 `unchanged`。文档见 [docs/网页采集.md](docs/网页采集.md)。

## v3.35.0（2026-12-22）—— 📄 文档解析与长任务执行升级：.doc 原生 piece table · 结构索引/表格/游标 · XML 清洗 · 占用兜底 · 上传去重

### 📄 文档解析能力（真实任务「5 份文档 → HIS 接口需求书」痛点）
- **旧版 `.doc` 原生读取**：新增 olefile piece table 解析（`struct` 读 FIB/CLX/PLCPCD，UTF-8/GB18030/UTF-16LE 编码嗅探），内建剥离 `\x13 指令 \x14 结果 \x15` 域代码与 `HYPERLINK/PAGEREF/TOC` 残留噪音；`doc_read` 不再依赖 antiword/catdoc（缺失才回退）。
- **表格还原**：按 Word 二进制 `\x07` 单元格 / `\x07\x07` 行结束 / `\x07\r\x07` 变体解析，并按首行列数对齐空单元格；`doc_tables` 直接输出二维数组 JSON。
- **结构索引与统一抽取**：新增 `doc_extract`（`{outline[],tables[],text,...}`，含每节字符数/表格数/表头列与编码）；`docx_outline` 返回标题树与每节统计；长文档先看结构再按节读。
- **游标续读与全文落盘**：`doc_read`/`docx_read`/`doc_extract` 支持 `offset`/`max_chars`，截断时返回 `next_offset` 并落盘到 `workspace/long_results/`。
- **XML 非法字符清洗**：`docx_build`（新增）/`docx_edit`/`create_doc`/`_build_docx_markdown` 写入前统一清理控制字符与孤立代理字符，避免 python-docx `ValueError: All strings must be XML compatible`。
- **交付自动验收**：新增 `docx_check`（重新打开并返回段落/表格/标题/字数/图片/可读回），`docx_build`/`create_doc`/`docx_edit` 生成后自动附验收结果。
- **依赖与提示**：`requirements.txt` / `deps.py` 预装 `olefile`；`pip_install` 对 `aspose-*`/`Spire.*` 明确警告评估版截断/水印，文档工具描述引导改用 python-docx/olefile/PyMuPDF/openpyxl。

### 🧰 工具输出与文件治理
- **长结果可找回**：`compact_tool_history` 压缩旧工具结果前先把全文落盘到 `workspace/long_results/`，摘要中附路径与 `read_file` 续读提示；`read_file` 按行读取命中上限时给出 `next_start_line`。
- **文件占用兜底**：`batch_rename` 遇到 Windows 占用（WinError 32/5）时自动复制为新文件保底，并明确提示「原文件仍保留」；`write_file` 对占用类 PermissionError 给出可操作提示。
- **上传去重与文件名规范化**：`_upload_file` 按内容 SHA-256 去重，重复上传复用已有路径；`_safe_upload_name` 折叠多余空白并清理零宽字符。

### 🧭 任务节奏与状态
- **轮次预算透明**：工具循环首轮注入 `[轮次上限] 本次任务共可执行 N 轮`，按总预算规划精读/粗读；接近耗尽仍保留收尾提醒。
- **重复失败更醒目**：`LoopGuard` 提醒明确要求「连续失败 2 次就换路径/换参数」；`ProgressGuard` 将新文档工具识别为探索类。
- **检查点支持 key-value**：`task_checkpoint_save` 新增 `state` 对象（≤4000 字符）保存小型任务状态，`task_checkpoint_load` 回读；首次调用文档工具前先确认交付对象与脱敏口径已写入任务纪律。
- **测试与门禁**：新增 `tests/test_doc_extraction_upgrades.py`（10 用例）；工具总数 166→171、`tools/check_docs.py` / `audit_tools.py --strict` / `island_check.py --strict` 全通过。

## v3.34.0（2026-12-21）—— 🧩 插件系统加固：SDK AI/Job 官方接口 · 超时修复 · 单一事实源 · 安全卸载

### 🤖 插件 AI / 长任务官方 SDK
- **worker 官方 AI 入口**：新增宿主服务 `host.ai.complete` 与 SDK `ctx.ai_complete(messages, max_tokens=..., temperature=..., timeout=...)`：复用鲸语当前模型与统一超时，受 `permissions.ai` 约束（置 false 时 worker 与界面桥一并拒绝）；插件不再需要 `import deepseek_client`、读 `config.json` 或反射 `TOOL_CALL_MAP` 等宿主内部实现。
- **内置任务管理**：新增 `JobManager` / `PluginJob`：`ctx.start_job(kind, fn, meta=...)` 启动后台任务，`job.update(phase/message/progress/total)` 上报进度，`job.check_cancelled()` 协作取消；SDK 自动注册内置动作 `__job_status` / `__job_cancel`，前端可直接 `whale.plugin.invoke("__job_status", {job_id})` 轮询，无需每个插件手写 `_JOB` + `job_status` 协议。
- **AI 开发约束落到工具描述与提示**：`create_plugin` 必须一次写全 files（只传 name 明确只是示例、不是需求实现）；后端调用模型只用 `ctx.ai_complete`，长任务用 `ctx.start_job`，安装后先 `invoke` 自测动作；能力提示与上下文 Provider 同步更新。

### 🛠 超时与升级回滚修复
- **修复注入 HTTP 客户端吞掉 timeout**：`dscope.client.DeepSeekClient` 在传入 `get_client` 时按请求向支持 `timeout` 参数的客户端传参；`net_utils._http_client`（联网工具默认 10s）不再把模型调用的 180/300s 截断成 `ReadTimeout`，同时兼容仅有 `url/headers/json` 的 mock。
- **修复升级失败回滚不完整**：恢复旧版本目录时同步恢复 `plugins_state.json` 原条目并重新启用旧版本 worker/工具贡献，避免一次失败升级把原插件留在停用状态。

### 🧭 源码单一事实源与安全卸载
- **源码目录 = 单一事实源**：目录/许愿工具安装的插件在 `plugins_state.json` 记录 `origin`（`plugin_info.source_dir` 可见）；`plugin_manage(action="reload")` / `reload_plugin` 自动从源码目录重新打包同步到安装目录再热重载（保留启停状态），消除“改了源码但装的是旧代码”的双份漂移。
- **卸载安全**：Web API 与工具路径均要求 `confirm=true`；工具 `plugin_manage` 默认 `keep_data=true`；即使显式 `keep_data=false`，删除前也会把 `data/plugin_data/<id>/` 自动备份到 `data/backups/plugin_data/<id>-<时间>-<随机>/`，备份失败则中止卸载；插件面板确认文案同步说明。

### ✅ 验证
- 新增回归：`host.ai.complete` 成功/权限拒绝、Job 状态与取消、reload 自动同步源码、升级失败回滚并重新启用旧版、卸载前备份私有数据、注入客户端 timeout 透传；插件系统/许愿工具/ds_agent 用例全绿。

## v3.33.0（2026-12-20）—— 🎨 体验全量升级：会话搜索 · 草稿恢复 · 产物预览 · 审批记忆 · 外观个性化 · 可访问性/E2E

### 🔎 会话效率
- **会话内搜索（Ctrl+F）**：顶栏「选项 → 搜索会话」或 Ctrl+F 唤起搜索条，实时命中计数，↑/↓（Enter / Shift+Enter）循环跳转并高亮当前命中消息，Esc 关闭；跨虚拟窗口自动展开定位（`chatSearch.js` + `ChatMessages.gotoMessage`）
- **草稿按会话自动保存/恢复**：输入即写入 `whaletalk.draft.<会话 id>`（新会话用 `__new__`），刷新/切会话/崩溃后恢复并提示「已恢复草稿」，发送后自动清除
- **消息间 j / k 跳转**：输入框外按 j/k 逐条定位消息并 toast 提示条数
- **快捷键面板（?）**：集中展示 Ctrl+K / Ctrl+F / Ctrl+B / Enter / Shift+Enter / Esc / j/k / ? 等快捷键
- **导出 Markdown**：单条消息操作条「导出 Markdown」；顶栏「选项 → 导出会话 MD」整段导出（`chatExport.js`，自动清洗文件名）

### 🖼 产物与工作台
- **产物内联预览**：产物卡片与交付物列表新增「预览」，`FilePreviewModal` 调 `/v1/files/preview`：图片以 data URI 内联显示，文本/Markdown/HTML/CSV 只读展示，超长截断提示；不支持格式给出原因及「用系统应用打开 / 定位」出口
- **工作台最近产物**：新增「显示全部（含 N 工具产物）」开关，默认仍过滤 `.exe/.dll` 等工具链文件；「还没有产物 / 历史会话」改用统一 `EmptyState`；成本卡在设置月预算后显示进度条
- **首次上手清单**：空会话首屏显示「快速上手」3 步（配置 API Key → 了解角色卡 → 发出第一条消息），可关闭并记忆，三步完成自动隐藏

### 🛡 审批与诊断
- **审批卡增强**：参数逐行键值美化，命令/路径/URL/代码/SQL 等高风险键高亮；高危工具显示醒目风险说明
- **本会话内记住允许此工具**：审批卡勾选后本会话后续同类审批自动允许（切换会话/重启失效；`autoAllowRef`）
- **错误卡诊断**：新增「复制脱敏诊断」（时间/错误类型/错误摘要/重试次数/本轮工具/用量）与「导出诊断包」（调 `/v1/diagnostics` export）

### 🧭 导航、外观与首启
- **侧栏可折叠**：按钮或 Ctrl+B 切换图标栏（localStorage 持久化，默认展示完整标签）；底部模式按钮改为可点击直接切换，状态栏模式仅静态展示避免重复入口
- **安全状态速览**：侧栏底部盾牌按钮弹出 popover，展示谨慎模式 / 黑名单（命令·目录·主机）/ 审批动作数量，可一键开启/关闭谨慎模式或跳转「安全与隐私」设置
- **主题跟随系统**：外观新增「跟随系统」`auto`（`prefers-color-scheme` 自动 arctic/starfield 并监听切换；`index.html` 首帧同步防闪烁）
- **自定义强调色**：6 套预设色板（默认蓝/星云紫/深海绿/晚霞粉/琥珀金/极光青），写 `--brand/--brand-strong/--brand-rgb` 即时生效并持久化
- **设置最近使用**：简单模式首屏展示最近打开过的设置分类（最多 4 个）
- **首启向导增强**：就绪页新增 4 个使用偏好预设（均衡/省钱/性能/创作，一键写配置）与「从最近备份恢复数据与配置」（二次确认）
- **发送前成本参考**：输入区 token 估算补充输入成本粗估（约 ¥，按约 ¥2/百万输入 tokens，仅输入部分）

### ♿ PWA、可访问性与 E2E
- **可访问性**：全局 `:focus-visible` 焦点环、移动端触控目标 ≥34px、`prefers-reduced-motion` 延续；`viewport-fit=cover`、iOS standalone/status-bar meta、`.sidebar`/`.composer-dock` 适配 top/bottom safe-area，小字兜底 ≥11px
- **PWA 安装**：App 捕获 `beforeinstallprompt`，设置外观页提供「安装到桌面」按钮（不支持环境自动隐藏）
- **E2E 扩展**：`tools/ui_smoke_e2e.py` 新增会话内搜索命中/高亮/Esc、`?` 快捷键面板、侧栏折叠/Ctrl+B 断言，继续由 CI 执行并上传截图；`webui/perf/bench.mjs` 性能基线继续在 CI 校验
- 新增前端单测 `webui/tests/chatUx.test.mjs`（搜索 / 导出 / 强调色纯函数 + 关键接线），前端套件 44 → 45

### ✅ 验证
- 前端 45 套件 + `typecheck` + `build` 全绿；后端 1342 用例（pytest）、`ruff check .`、`check_docs.py`、八道门禁（含 tag 后 `check_release --strict`）
- `tools/ui_smoke_e2e.py` ALL PASS；真实数据临时副本 + 独立端口 Playwright 实测：侧栏折叠/Ctrl+B、模式芯片切换、状态栏静态、快捷键面板、安全速览、会话搜索计数/高亮/下一个/Esc、会话导出下载、设置跟随系统主题/强调色/最近使用、草稿刷新恢复，控制台零错误
- 说明：长图/PDF 导出、i18n 语言包与视觉回归截图基线不在本次范围（本次提供 Markdown 导出、中文界面、Playwright 功能 E2E + 性能基线）

## v3.32.0（2026-12-20）—— 🎨 用户体验专项：命名消歧 · 入口可发现 · 口径统一 · 首启向导支持第三方网关

### 🧭 信息架构与命名
- **「角色」消歧**：设置分类改名「角色预设与工具」，行标题「🎭 角色预设（系统提示词）」；新增「💬 角色卡（仅对话模式）」行与「去创作 → 角色卡管理」直达按钮。创作页 tab/标题改为「角色卡」，页头/工具条注明「角色卡仅对话模式生效；任务模式使用系统提示词角色预设」。
- **任务模式下角色卡可见但禁用**：聊天顶栏角色卡选择器不再消失，改为禁用态 + 说明 tooltip（「角色卡仅在对话模式生效」），选项文案「无角色卡 / 角色卡（仅对话模式）」。
- **能力页口径统一**：`_abilities()` 把 `p_` 前缀的能力包工具单独归入「能力包」域并返回 `core_total` / `pack_total`；能力页标题显示「12 个工具域 · 164 个工具 + 5 个能力包工具」，tab「工具库（164 工具 + 5 能力包）」。
- **安全入口收口**：能力页「权限 · 黑名单」改为「权限与安全」摘要卡 + 「打开安全、权限与通知设置 →」按钮（跳转 设置 → 安全、权限与通知），配置只在设置页维护一份。设置分类改名「安全、权限与通知」，权限小节标题「权限、黑名单与谨慎模式」。
- **谨慎模式状态可见**：`/v1/status` 新增 `cautious_mode`；侧栏底部显示「任务模式 / 对话模式」，谨慎模式开启时显示 🛡 徽标与 tooltip。
- **术语与文案**：`intentSummary` 改为「任务模式 / 仅回答 · 最多 N 步 / 不限步数 · 限时 N 分钟」（空态底部提示变为「任务模式 · 不限步数」）。

### 🔎 设置页可发现性
- **简单模式新增搜索栏 + 「常用设置直达」6 张快捷卡片**（角色预设与工具、安全与权限、外观与主题、可选能力、备份与高级、角色卡）：点击自动切到高级模式对应分类；搜索命中「谨慎 / 角色 / 权限 / 语音」等给出「前往 <分类>」跳转。
- **修复跳转后残留搜索词导致目标分类看似空白**：`openTab` 跳转前清空搜索。
- **高级模式 9 个分类分组展示**：模型与连接 / 内容与渠道 / 角色与工具 / 安全与隐私 / 外观与系统（`.set-nav-group`）。

### 🚀 首启向导
- **支持第三方网关 / 本地 Ollama**：`POST /v1/config/test_llm` 新增可选 `base_url` / `model`（校验 http(s) 与长度）；本地回环地址无 Key 时用占位 key `ollama`；验证通过后一并保存网关与模型。向导步骤 2 新增折叠区（OpenCode Go / Ollama 本地 / Kimi 预设按钮 + 网关地址/模型名输入），已有 Key 的界面也提供「使用第三方网关 / 本地 Ollama」入口；`api.testLlm(apiKey, { baseUrl, model })`。
- 新增 3 个后端回归用例（第三方网关保存、本地 Ollama 无 Key、非法 `base_url` 拒绝）。

### 🖥 工作台 / 提示降噪 / 移动端
- **未备份 → 可行动**：工作台「未备份」旁新增「立即备份」按钮（调 `/v1/backup` 后以 `/v1/backup` 列表的真实 mtime 立即刷新，不等 situation 缓存）。
- **最近产物过滤工具链文件**：`.exe/.dll/.pyd/.pyc` 与 `site-packages` / `node_modules` / `.venv` 产物不计入交付物，并显示「已隐藏 N 个工具/依赖产物」说明（例如 `pyftmerge.exe`、`py7zr.exe`）。
- **可选能力提示条降噪**：顶栏横幅改为底部居中悬浮胶囊 `.deps-toast`（不再占据首屏/移动端折行挤压），文案缩短，按钮「不再提示」（持久记忆）。
- 移动端 390px 无横向溢出；新控件沿用既有 ARIA / tablist / 状态提示。

### ✅ 验证
- 后端 pytest 新增 5 用例（`test_config_test_llm.py` 3 + `tests/test_ux_backend.py` 2），全量通过；`ruff check .` 0；八道门禁通过。
- 前端 44 套件 + `typecheck` + `build` 通过；隔离实例（真实数据副本）Playwright 走查：角色卡禁用态、简单模式搜索/直达/跳转清空搜索、安全入口跳转、能力页 164+5 口径、备份按钮即时刷新、最近产物隐藏 8 个 exe、谨慎模式开启与侧栏徽标、首启向导第三方网关（Ollama 预设 + 无 Key 可提交）全部验证；无控制台错误。

## v3.31.0（2026-12-20）—— 🧹 收尾 P1/P2 优化：核心拆分 · 安全加严 · 依赖分层 · 会话 FTS · 文档/门禁口径统一

### 🧱 P1-1 核心解耦（第一批完整落地）
- **`DeepSeekClient.chat` 从 1,007 行降到 299 行（≤300 目标）**：请求装配 → `chat/request.py`（`RequestState` / `build_request_state` / `inject_trailing`）；流式重试 → `chat/stream.py`（`run_stream_round`）；循环辅助 → `chat/loop.py`（`build_round_messages` / `precheck_response` / `record_assistant_turn` / `maybe_retry_json` / `run_plan_gate` / `LoopGuard`）；工具执行 → `chat/tools.py`（`handle_activate_tools` / `execute_tool_call` / `run_tool_batch` / `append_tool_results`）。行为逐行保持，`tests/chat_scenarios` 等 96 项聊天相关测试全绿；源码断言测试改为合并读取 `deepseek_client.py + chat/*.py`。
- **`api_server.py` 继续按域迁出 6 个模块（约 1,520 行，11,293 → 9,771 行）**：`api/status.py`（能力/成本/状态/`build_situation`）、`api/prompts.py`（指令库）、`api/uploads.py`（上传与图片压缩）、`api/context.py`（滚动摘要/`_compress_messages`/`_global_search`）、`api/evolutions.py`（进化提案）、`api/tts.py`（TTS 全链路）。迁出函数经 `import api_server as _s` 在调用期读取模块级全局（测试 monkeypatch `api_server.X` 继续生效），api_server 端显式 re-export（含私有名）保持 `api_server.X` 访问路径。剩余 `_Handler`（~175 方法）与 `_run_chat_job_thread` 仍待后续分批迁移。
- **前端 `ChatPage.jsx` 2,756 → 2,198 行**：抽出 `chatPageHelpers.js`（纯辅助 + 流式派生计算，179 行）与 `chatHooks.js`（`useBackendChat` / `useDataSources` / `toSessionItem`，734 行）；44 个前端套件 + typecheck + build 全绿（6 个源码断言测试改为合并读取拆出模块）。

### 🔐 P1-3 安全加严（均为可选/纵深，不改变默认自由模型）
- **可选「谨慎模式」`cautious_mode`（默认关）**：权限页一键开启后，任务模式（`full_auto=True`）也按 `approval_actions` 逐项弹审批；开启时自动写入内置高危清单 `permissions.CAUTIOUS_APPROVAL_ACTIONS`（23 项：`run_python`/`run_command`/`pip_install`/写删文件/`database_execute`/`send_email`/`publish_draft`/`self_evolve`/`create_capability`/进程控制/桌面 RPA），关闭时清空清单恢复零审批。`_make_approval_cb` 仅在 `cautious_mode` 下不短路 `full_auto`；`_permissions_get/set` 增字段；`permissions._load` 防「开启但清单为空」；新增 2 个回归用例（预设落盘重载 + 任务模式审批回调）。
- **统一安全响应头**：JSON/SSE/静态资源/HUD 全部带 `Content-Security-Policy`（默认仅同源脚本与连接；按需放行内联样式/首帧主题脚本、`data:`/`blob:` 产物、`https:` 外链图；`object-src 'none'`）、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`。已在隔离实例用 Playwright 实测首启页渲染无控制台/CSP 报错。
- `SECURITY.md` 明确「shell 黑名单是防误操作护栏，不是安全边界」，补充谨慎模式、响应头与加固路径。

### 📦 P1-4 依赖分层与口径统一
- 新增 `requirements-core.txt`：硬核心仅 `openai`/`httpx`（主模块顶层 import，缺则无法启动）；`requirements.txt` 明确为「完整默认 33 项 = 硬核心 2 + 能力依赖 31」；`deps.py` 新增 `CORE_IMPORT_NAMES` / `CORE_DEPS` / `CAPABILITY_DEPS`；`tools/check_deps.py` 校验 `requirements-core.txt ⊂ requirements.txt`（同名同版本约束）；README/CONTRIBUTING/TECH_NOTES/AI 指南统一口径。

### 🗄 P2-1 会话 SQLite 镜像 + FTS
- `storage.py`：新增 `sessions` 表与 `messages_fts`（FTS5 trigram，中文子串可检索；旧 SQLite 自动降级 LIKE 回退）及 `upsert_session` / `get_session` / `delete_session` / `search_sessions` / `migrate_sessions_dir` / `record_session_if_configured` / `sessions_count`。
- `_save_session_locked` 成功落 JSON 后双写 SQLite（失败不影响主链路）；`_delete_session` 同步删镜像；`start_server` 启动时幂等迁移历史 `sessions/*.json`；`_global_search`（`api/context.py`）在无标签/时间过滤的纯消息检索且镜像存在时优先走 FTS，否则回退 JSON 扫描。新增 `tests/test_storage_sessions.py`（5 用例）。

### 🧹 P2-2 / P2-3 / P2-4 稳定性与门禁
- **日志降噪**：`_QuietThreadingHTTPServer.handle_error` 把客户端断开类异常（`ConnectionError`/`TimeoutError`）降为 debug 一行，不再刷完整 traceback；`_load_session_index` 把首次启动缺失 `sessions_index.json`（`FileNotFoundError`）视为正常空索引，不再记「损坏/不可读」降级告警。
- **静默异常基线**：按迁出后的文件/行号重算并收紧（`tools/silent_except_baseline.txt`）。
- **CI**（`.github/workflows/ci.yml`）：`check` job 从 4 条关键规则改为全量 `ruff check .`；`test-backend` 以 `pytest -q --cov=. --cov-report=term` 输出覆盖率报告（暂不设硬阈值；`requirements-dev.txt` 增 `pytest-cov`）并运行 `tools/agent_eval.py --dry-run`。
- **文档与门禁口径**：`tools/check_docs.py` 新增工具分组数实测（11 组）以及 README 概览/规模行、MODULES/AI 指南分组、CONTRIBUTING 全部规模数字的核对规则，并禁止模块表再写死行数（`（N 行）` 形态 error）；修复 README 163/164、10/11 组矛盾，CONTRIBUTING 102 路由/165 工具/852 用例/21 套件等全部过时数字；MODULES「待做」按实际进展更新；ROADMAP 顶部新增当前状态（明确 0–12 节数字为立项快照）；`docs/eval/BASELINE.md` 更新口径（当前 30 个任务、旧表为 v3.28 历史记录，待真实 Key 重跑新基线）；TECH_NOTES 版本/CI/依赖描述同步。

## v3.30.1（2026-12-20）—— 🎭 内置角色卡「专业作词人」

- **新增内置角色卡 `p_lyricist`「专业作词人」**（`personas.DEFAULT_PERSONAS`）：对话模式的 🎭 角色选择器（无角色 / 小鲸 / 阿岚 / 星野 之后）直接可选；承接同名角色预设，含头像、性格、说话方式、背景、关系、开场白、对话示例与「原创/不冒充真人/敏感内容」边界；`build_prompt` 自动套用角色规则与「退出角色」指令。
- **老数据自动补缺**：`personas._read()` 对已存在的 `personas.json` 按 id 合并缺失的内置角色并原子回写——不覆盖用户对已有内置角色的修改、不重复追加（此前新增内置角色只在全新数据目录首次写入时出现，老用户永远看不到）。
- **回归**：`tests/test_personas.py` 新增「老文件补缺 + 保留用户改名 + 回写不重复」用例，并扩展内置角色与提示词断言；后端 pytest 1330 用例。

## v3.30.0（2026-12-20）—— 🧹 P0 清债 · 🔑 首启 Key 向导 · 🧯 错误分级 · 运行时可观测性

### 🧹 P0 清债：清理经验库移除残留 + 统一发布口径（2026-12-20）

- **删除经验库移除后的破损死代码**：`task_plan.py` 中 `_jaccard` / `_path_basename` / `_collect_slot_values` / `_templatize_arg` / `extract_slots` 五个无调用方的遗留函数（引用已删除的 `SLOT_VALUE_MAX`、`_template_value_kind`，触发 ruff `F821`，导致 CI 关键 lint 在 HEAD 失败）连同 160 余行残留代码与空行一并清理（净删 163 行）。
- **失效测试桩**：`tests/test_p0_fixes.py` 的 `_stub_pipeline` 中引用未定义 `_MemoClient` 的 `_client_from_cfg` 替换行（随即被调用方覆盖、从未执行）删除。
- **重复字典键**：`api_server._TOOL_DOMAIN` 中 `subagent_run` / `team_run` 同时出现在「开发与测试」与「AI 与智能」，按 `TOOL_GROUPS`（💻 编程与执行）保留「开发与测试」唯一条目。
- **静态检查全绿**：修复余下 5 处 ruff 问题（`deepseek_client.py` 空白、`setattr` 常量属性 → 直接赋值；`stores.py` 未用导入；`tests/test_rpa_layers.py` 未用导入）后 `ruff check .` 0 error。
- **发布口径收口**：v3.29.0 之后积压的改动（原「未发版（2026-12-17）」及第 3/4 轮功能批次、self-evolve 合入的「专业作词人」角色）统一归并为 **v3.30.0**；删除未发版小节内的 `v3.30`–`v3.36` 子标题版本号。
- **门禁加固**：`tools/check_release.py --check` 新增 error 级规则——「未发版」小节内的子标题不得出现 `vX.Y` 版本号；新增回归用例；同步 README / MODULES / AI 指南 / SECURITY 的版本与计数引用。

### 🧱 第 4 轮 B 起步：显式 Runtime + SQLite(WAL) 存储 + api/jobs 领域迁出

- **显式 Runtime**：新增 `runtime.py`（`Runtime` 不可变 dataclass + `configure_runtime/get_runtime/reset_runtime`），统一解析 base/data/config 与 sessions/jobs/workspace/logs/undo/uploads/archives/task_plans/stream_jobs/storage_db 路径；`api_server` 启动时配置 `RUNTIME` 并从中取 `DATA_DIR/CONFIG_PATH`，测试可显式隔离 Runtime。
- **SQLite WAL 存储层**：新增 `storage.py`（`jobs` + `meta` 表、WAL/NORMAL/5s busy_timeout、按操作连接、异常绝不外抛）；`jobs.append_record` 成功写 JSONL 后双写 SQLite（失败不影响主链路），`jobs.get_job/list_jobs` 在 JSONL 无结果时回落 SQLite；`api_server.start_server` 初始化 `DATA_DIR/whaletalk.db` 并幂等迁移历史 `jobs/*.jsonl`。
- **api/ 包第一步**：新增 `api/__init__.py`、`api/jobs.py`，将 `_g_v1_jobs` 的列表/运行中/详情/`/trace` 全部领域逻辑迁出（`build_job_trace` + `handle_jobs_get`，依赖注入 running_snapshot/safe_int），`api_server._g_v1_jobs` 收敛为薄路由适配；路由装饰与既有 URL 行为不变。
- 回归：新增 `tests/test_runtime_storage.py`（Runtime 路径/环境变量隔离、WAL/CRUD/迁移幂等、api.jobs 列表/详情/trace/404/running）；`tests/test_silent_except_gate.py`、`tests/test_api_routes.py`、`tests/test_jobs.py`、`tests/test_trace_persist.py` 与 E2E 冒烟全部通过。


### 🗺 第 4 轮 A：可观测性闭环与工作流直达

- **阶段时间线持久化**：`_save_session` / `_load_session_messages` 白名单新增 `stages`（phase + elapsed_ms + 60 字内文案，最多 96 条）；`ChatPage` 的 `toSavedStages` 随会话保存 `stageLog`，重开历史会话由 `pickSession` 恢复 `stageLog`，TracePanel 在刷新/重开后仍能回放阶段瀑布；仅有阶段日志（无工具）的轮次也进入轨迹面板，`total_ms` 提供末段时长。
- **作业执行轨迹 API**：`jobs.fold_stages(events)` 从作业事件流提取阶段时间线，`build_record` 写入 `stages`；新增 `GET /v1/jobs/<id>/trace`（阶段 + 步骤 + 用量 + 状态），`api.js` 增加 `jobTrace(id)`。
- **任务中心直达轨迹**：计划卡新增「执行轨迹」入口；`ChatPage.openPlanTrace` 打开侧栏轨迹页并定位到该计划所在轮次（跨会话自动先切会话）。
- **设置页搜索快捷入口**：高级模式按 `/` 聚焦设置搜索框（输入态不拦截），清空按钮带无障碍标签。
- **E2E 冒烟扩展**：发送完成后轮询会话消息，断言 `stages` 已随会话落盘且每条带 `elapsed_ms`。
- 回归：新增 `tests/test_trace_persist.py`、`webui/tests/round4a.test.mjs`；前端 44/44 套件、typecheck、build、E2E 冒烟、相关 pytest 全部通过。


### 🔭 全链路阶段可观测性：阶段时间线瀑布 + 作业耗时戳

- **后端**：`/v1/chat/stream` 的 `stage` 事件追加 `elapsed_ms`（距作业创建毫秒），不改变既有字段；作业阶段从连接 → 规划 → 思考 → 工具 → 输出均有精确时间点。
- **前端**：`ChatPage` 的 `onStage` 维护 `stageLog`（最多 96 条，随流式消息驻留内存）；`computeLiveActivity` 把阶段日志附加到活动轮次。
- **执行瀑布升级**：`traceModel.buildStageWaterfall(stages, { endMs })` 把阶段到达时刻折叠成「阶段时间线」分段（连续同阶段合并、缺失时间等宽降级、末段最小尾部），`TracePanel` 在每轮顶部渲染 `.tl-stagebar`（按 connect/plan/wait/think/write/tool/warn 分色 + 悬浮说明 + 无障碍标签），下方保留工具耗时瀑布。
- 回归：新增 `webui/tests/stageTrace.test.mjs`；`tests/test_chat_jobs.py` 增加 `elapsed_ms` 断言；前端 43/43 套件、typecheck、build、E2E 冒烟全部通过。


### 🧭 体验闭环二期：命令面板 3.0 / 执行瀑布 / 可访问性与控件精修

- **命令面板 3.0**：新增 `commandSearch.js`（直接子串 / 子序列模糊评分 / 命中片段拆分）；条目支持拼音别名（`py` 字段）；空查询展示「最近使用」（localStorage 记忆）、「快捷动作」（新建对话、切换主题、配置 API Key、调整预算、任务记录、指令库、资产）、页面与设置直达；命中片段 `<mark>` 高亮；完整键盘导航（↑↓/Home/End/Enter/Esc、IME 合成保护、活动项滚动可见）、`useFocusTrap` + combobox/listbox/option ARIA；`App.navigate` 支持 `newChat`（ChatPage `__new__` 复位新会话）与主题切换动作。
- **执行瀑布（TracePanel）**：`traceModel.buildWaterfall(steps)` 纯函数按耗时比例生成阶段时间条（最小可见宽度/运行中呼吸/失败闪烁/悬浮提示/`role="img"` 说明），每轮工具执行直观展示耗时占比。
- **半实时刷新与进度反馈**：工作台轮询 30s → 15s；任务中心打开且存在运行中/排队/阻塞计划时每 5s 自动刷新进度；运行中计划进度条流光；任务抽屉补 `role="dialog"` 与 `aria-live`。
- **设置页**：API Key 输入框升级 `SecretInput`，支持 👁 显示/隐藏切换（新增 `eye-off` 图标），无障碍 `aria-pressed`。
- **可访问性与统一覆盖层动效**：`DialogHost` 危险操作使用 `alertdialog` + `aria-describedby`；`Overlay` 使用 `aria-labelledby`；对话框/覆盖层/确认卡/Toast/命令面板/任务抽屉统一入场动效，并在 `prefers-reduced-motion` 下全部关闭。
- **回归**：新增 `webui/tests/commandSearch.test.mjs`、`webui/tests/round3Ux.test.mjs`；`tools/ui_smoke_e2e.py` 扩展验证 Ctrl+K 拼音匹配「zhuti」→ 切换主题 → 新建对话 → 最近使用记录。前端 42/42 套件、typecheck、build、E2E 冒烟全部通过。


### ⚡ 优先级 1：流式状态下沉 + 增量 Markdown + 有界虚拟列表

- **流式状态外部化**：新增 `webui/src/chatStore.js`（`createChatStore` + `useSyncExternalStore` 细粒度 hooks），`msgs / busy / genState / genTps` 从 `ChatPage` 根组件抽离；新增 `ChatMessages`、`LiveStatusBar`、`LiveAuxPanel`、`LiveContextPanel`、`LiveTimelinePanel`、`LiveStarPanel` 订阅子树，流式 token 刷新时根组件、顶栏、侧栏与各类弹层不再逐帧重渲染；`msgsRef` 与 store 同源（同步语义，保存/续写/兜底零延迟）。
- **增量 Markdown 解析**：`mdParser.js` 新增 `createStreamingMarkdownParser()`——按空白行（避开围栏代码 / 列表 / 引用 / 表格 / 脚注 / details）计算安全边界，复用已完成前缀块，只重解析尾部未闭合块；`Markdown` 在流式时走增量、终态全量解析并重置增量状态，逐字符等价性测试通过；基准（24k 文档 / 260 帧）解析总耗时约降 48%（1.94×）。
- **有界滑动虚拟列表**：`ChatMessages` 维护 `{start, end}` 窗口（尾部 60 条、每次上翻 40 条、DOM 上限 100 条），上下 spacer 占位；加载更早消息时以 scrollHeight 差值恢复阅读锚点；滚回真实底部自动复位尾部窗口并裁剪远端 DOM（140 条历史会话实测：初始 60 → 上翻 100 → 回底 60）。
- **性能门禁与冒烟**：新增 `webui/perf/bench.mjs`（`npm run perf`：全量/增量解析、`parseInline`/`highlight` 缓存、`chatStore` 更新，带阈值）；新增 `tools/ui_smoke_e2e.py`（Playwright：临时服务 + 假模型流 → 新会话发送 → 断言流式思考/正文、会话落盘、切页与 View Transitions；无浏览器自动 SKIP）。
- 回归：`webui/tests/renderPerf.test.mjs` 扩充增量解析等价/前缀复用、`chatStore` 同步语义、有界窗口与 root 隔离断言；前端 40/40 套件、typecheck、build、E2E 冒烟、perf 基准全部通过。


### 🧭 页面统一视觉 + View Transitions + 前端渲染性能

- **设置 / 工作台 / 创作 / 能力页统一视觉**：页面标题渐变 + 底部分隔光条；统一分段胶囊标签（`.ab-tabs/.ab-tab`）；卡片统一 16px 圆角、渐变表面、内高光与悬浮光晕过渡；区块标题统一发光竖条；设置导航玻璃卡 + 选中流光条；工作台总览条/快捷行动图标胶囊；角色卡头像悬浮弹性缩放与渐入；搜索/筛选控件统一圆角与聚焦反馈。
- **页面切换过渡（View Transitions API）**：`App.jsx` 新增 `runPageChange()`（`document.startViewTransition` + `flushSync`），切页时页面区域 `view-transition-name: app-page` 做旧页淡出上移 + 新页上浮，侧栏/状态栏保持静止；不支持或 `prefers-reduced-motion` 时自动直接切换；空闲预取 `Pages` / `CreatePage` 懒加载 chunk；所有页面切换入口统一收敛到 `runPageChange`。
- **Markdown 解析性能**：`parseMarkdown` / `parseInline` / `highlight` / `parseMath` 增加有界 LRU 缓存；行内解析按递归深度独立复用 RegExp（不再每次 `new RegExp`）；`Markdown` 组件 `React.memo` + `useMemo` 复用已渲染元素树，`CodeBlock` 独立 memo。
- **长会话滚动与流式渲染**：滚动监听改为原生 passive + rAF 合并（移除 React `onScroll`）；`renderStart` 仅在跨窗口边界时更新 state；`Composer` / `SessionList` 包装 `React.memo` 并用稳定回调壳隔离闭包，流式增量刷新时跳过侧栏与输入区重渲染。
- 回归：`webui/tests/renderPerf.test.mjs`；无头 Chromium E2E 验证 View Transition 4 次触发、会话打开/切换/发送正常、140 条长会话窗口加载与回到底部正常。


### 🎨 UI 视觉与动效升级（光感层次 · 微交互 · 沉浸空态）

- **整体氛围**：对话区层叠极光背景（主题 token 自适应 6 套主题）；全局细圆滚动条与选区高亮；页面统一背景层次。
- **侧栏 / 会话列表**：发光渐变 Logo 与悬浮回弹；导航选中态胶囊渐变 + 实体高光条；新建对话渐变 CTA；会话卡片选中左侧流光条、悬浮抬升与浅阴影；搜索聚焦光环。
- **消息区**：助手消息改为玻璃卡片（圆角/描边/渐变底/阴影），流式生成时顶边扫光 + 呼吸光晕；用户气泡渐变描边；头像双层光晕；操作按钮圆角上浮；入场动画改为抬升缩放。
- **思考 / 工具 / 任务卡**：思考卡紫色渐变底与运行高光；执行过程轨道、进度条渐变发光、运行步骤着色；任务计划卡统一圆角层次。
- **Markdown**：行高 1.82 与标题/引用/代码块/表格精修；引用块渐变底；代码复制按钮常显雾化玻璃样式。
- **空态**：鲸鱼轨道双环（旋转）+ 柔光极光呼吸；品牌 Kicker 徽标；标题渐变加大；4 个引导 chip 带图标、错峰入场、悬浮抬升与发光描边。
- **输入区 / 状态栏**：悬浮胶囊 + 聚焦光晕，工具按钮与发送按钮微交互升级；状态栏玻璃渐变与运行态胶囊、耗时/tok/s 胶囊。
- 全部动效尊重 `prefers-reduced-motion`；新增回归 `webui/tests/uiPolish.test.mjs`，并完成 6 套主题/移动端截图走查。


### 🎬 AI 工作过程可视化（阶段动画 · 任务规划搭建过程可见）

- **后端阶段事件**：`/v1/chat/stream` 新增 SSE `stage` 事件（`phase` / `text` / `detail` / `chars` / `steps` / `tool`），覆盖 connecting / preparing / planning / planned / awaiting / thinking / writing / tool / retrying / compacting；`task_plan.create/prepare` 支持 `on_stage` 回调，规划流式输出时约每 0.35s 推送已起草字数，计划生成后推送步数。
- **前端活动舞台**：新增 `webui/src/components/ActivityStage.jsx`——轨道粒子、扫描光带、阶段计时；规划阶段展示「理解目标 → 拆解步骤 → 编排依赖 → 准备执行」节点依次点亮 + 起草字数进度条，完成后节点打勾并显示步数，随后过渡到任务计划卡片；思考 / 输出 / 工具 / 重试各有图标与配色，`prefers-reduced-motion` 自动降级。
- **状态互通**：阶段事件同步驱动底部状态栏文案；`api.js` 的 SSE 类型与派发、`ChatPage`、`Message` 全链路接通；流式结束 / 停止 / 出错自动清理 `stage`。
- 回归：`tests/test_activity_stage.py`、`tests/test_chat_jobs.py`、`webui/tests/streamVisibility.test.mjs`；无头 Chromium 实测规划 4 节点依次点亮、起草字数递增、计划卡出现、思考与正文渐进输出。


### ⚡ 流式响应速度与可见性优化（首字更快 · 不再「卡住」）

- **后端首字延迟**：按 `(api_key, base_url, timeout)` 复用共享 `httpx` 连接池与 OpenAI 客户端；OpenCode 网关会话头改为按请求 `extra_headers` 注入，不再为每个会话重建客户端；启动后台预热客户端与 tokenizer；流式事件落盘改为复用文件句柄 + 缓冲（不再每个 token 都 `open/write/close`）。
- **前端流式可见性**：rAF 刷新增加 80ms 定时器兜底（后台/被遮挡标签页不再把输出攒到结束才显示）；发送后立即显示「已发送，等待模型响应…」占位与状态栏实时耗时计时；思考块实时展开、生成结束不再自动折叠，正文保留换行并限高内部滚动；贴底跟随改用 layout effect，发送/新回复强制回到底部。
- **排版**：首字前等待呼吸点占位、思考正文 `pre-wrap` + 内部滚动、光标加粗；长文本流式 Markdown 重算节流上限 240ms → 140ms。
- 回归：`tests/test_stream_responsiveness.py`、`webui/tests/streamVisibility.test.mjs`。


### 🧯 错误分级 + 一键处置 + 自动重试进度

把「出错只有一段文字 + 一个重试按钮」改成结构化错误 + 按类型给一键处置，并让 429/网络/5xx 的自动重试过程可见：

- **后端结构化错误**：作业异常经 `_chat_error_info` 归类，SSE `error` 事件新增 `code` / `retryable` / `retried`：
  `invalid_key`、`rate_limited`、`timeout`、`network`、`context_too_long`、`model_unavailable`、
  `server_error`、`bad_request`、`error`；预算拦截错误带 `code: "budget_exceeded"`；非流式 `/v1/chat` 同步带 code。
- **自动重试进度**：`DeepSeekClient.chat` 新增 `on_retry`，`_create_with_retry` 在每次退避重试前回调
  （attempt / max_retries / wait_s / reason=rate_limit|network|server|retry；备用网关切换 reason=fallback；
  流式断线重连 reason=stream_dropped）；作业线程转成 SSE `retry` 事件并累计次数，最终错误带 `retried` 供前端显示「已自动重试 n 次」。
- **前端分级处置**（`webui/src/errorKinds.js` + `Message.jsx`）：
  - 未配置/无效 Key → 「去填写 API Key」（直达设置并聚焦 Key 输入框）；
  - 429 限流 → 生成中显示「服务繁忙 · n 秒后自动重试（1/1）」，最终失败给「稍后重试」；
  - 超时/网络/5xx → 「重试」+ 已自动重试次数；
  - 上下文超长 → 「压缩上下文并重试」（请求带 `compact_context: true`，后端临时强制压缩并保留最近轮次；无可压缩时给出「新开会话」指引）+「新开会话」（保留问题填入输入框）；
  - 预算用完 → 「调高本月预算」（直达设置「通知、安全与权限」并聚焦本月预算输入框）；
  - 模型不可用 → 「检查模型设置」；旧消息只有文案时按关键词兜底归类。
- 回归：`tests/test_chat_error_info.py`（13 用例）+ `webui/tests/errorRecovery.test.mjs`（17 项）。

### 🔑 首次启动 API Key 向导 + 连通性验证

把「首次启动只装依赖，第一条消息才报缺 Key」改成三段式首启向导，并补齐未配置 Key 的引导闭环：

- **首启向导三步**：① 自动安装核心组件（原有）→ ② 配置模型 API Key → ③ 就绪示例。
  - 第 2 步提供 platform.deepseek.com 申请链接、密文输入（可切换显示）、DPAPI 本机加密说明；
    点「验证并继续」调用新端点发一次最小真实请求，**验证通过才保存**（失败不覆盖已有可用 Key，
    错误按 401/429/模型不可用/网络不可达分类为可操作文案）；已有 Key（重装/已有配置）可直接继续或更换；
    「稍后配置，先进入」可跳过，进入后到设置填写。
  - 第 3 步展示 3 条示例任务，点击后带入输入框（可先修改再发送），或直接「开始使用」。
- **后端新增 `POST /v1/config/test_llm`**：body `{api_key?}`（留空=测试已保存 Key）；
  只有验证通过才走 `save_config`（DPAPI）落盘并失效客户端缓存；返回
  `{ok, code, error, model, latency_ms, saved}`，真实请求超时上限 20s、不重试。
- **未配置 Key 引导**：辅助面板参数页顶部新增可点击横幅「未配置 API Key → 去配置」，
  直达设置页「模型与网关」并聚焦、高亮 API Key 输入框（简单/高级模式均支持）；
  会话页发送前若检测到未配置 Key，弹窗确认后直达同一位置（草稿与附件保留），不再等后端报错。
- 回归：`tests/test_config_test_llm.py`（10 用例，假 OpenAI 客户端不联网）+
  `webui/tests/firstRunKeySetup.test.mjs`（7 项静态门禁）；路由表用例补 `/v1/config/test_llm`。

## v3.29.0（2026-12-16）—— 🛰️ 稳定版合集：RPA 四层 · ds_agent · 直播角色 v2

**版本号 3.28.0 → 3.29.0。** 把 2026-10-24 之后的 7 批未发版改动收成一个正式版本：
直播角色 v2、一级导航收口、任务/能力/备份/搜索/待办闭环、思考档修复、
RPA 四层增强、DeepSeek-V4.1-Flash-1214 与全家桶 API 适配。

### 🤖 适配 DeepSeek-V4.1-Flash-1214 与全家桶 API（2026-12-14）

跟随官方 2026-12-14 / 2026-11-13 更新（API 模型名仍为 `deepseek-flash`，价格不变）：

- **1214 智能体内核**：新增固定工具 `ds_agent` 与 `dscope/` 运行时内核（并行 `tool_calls` 并发执行、按调用顺序回填、失败隔离、轮次上限、思考内容按官方规则回传）；修复 dscope 注入式 http 客户端被提前关闭、模块导入路径等问题。模型元数据升级为 `DeepSeek-V4.1-Flash-1214`（声明 `parallel_tool_calls` / `computer_use`）。
- **电脑操作（Computer Use）**：系统提示补充桌面/应用自动执行与同轮并行能力；RPA 增强层预激活关键词覆盖「电脑操作 / 自动电脑操作 / 桌面应用 / CUA」。
- **Chat Completions 服务端联网工具**：`NATIVE_WEB_TOOLS` 同时声明 `deepseek_web_search` 与 `deepseek_read_url`（不带 name 的官方格式）；流式解析 `server_tool_event` / `server_tool_calls` / `annotations` / `title`，把 `server_tool_calls`（含 `read_link` 的 `signature`）与引用角标原样存入 assistant 历史并在多轮回传；声明服务端工具时自动去掉会 400 的 `response_format` / `logprobs`，`tool_choice` 不能强制指定服务端工具。
- **模型内容安全**：新增配置 `safety_check`（`off`/`low`/`high`，默认 `off`，仅官方端点下发，单独使用时 `tool_choice` 收口为 `auto`）；处理 `finish_reason=content_filter` 与 `delta.refusal` 拒答——回调拒答提示、不把拒答写入历史、不按空响应重试。
- **思考模式 + 工具历史**：携带 `tools` 的请求不再裁剪历史 assistant 的 `reasoning_content`（官方要求完整回传，缺失 400）；仅无 tools 时裁剪以省 token。
- 回归测试补齐，`tools/check_tool_budget.py` 留痕 `ds_agent`，文档规模数字同步。

### 🖱 RPA 四层增强：窗口锚点 / 控件 / UIA / 视觉回执（2026-12-11）

把原有 9 个坐标原语（rpa_click/type/move/scroll/...）补上「看清界面 → 定向操作 → 确认状态」的闭环：

- **L0 坐标与窗口基底**：进程启动即声明 DPI 感知（`SetProcessDpiAwarenessContext`），修复 125% 缩放下坐标系统性偏移；新增 `rpa_windows` 枚举可见窗口（hwnd/标题/类名/进程/窗口矩形/客户区）。`rpa_click`/`rpa_move`/`rpa_screenshot` 新增 `window` 参数，支持窗口客户区相对坐标。
- **L1 Win32 控件层（零依赖）**：新增 `rpa_controls` 枚举控件树（类名/文本/矩形/启用状态/控件 id），`rpa_control` 支持 WM_GETTEXT 读文本、WM_SETTEXT 定向写入（不抢焦点，回读校验）、BM_CLICK/UIA Invoke 按钮与聚焦；密码框读取自动隐藏。
- **L2 UIA 语义层**：新增 `rpa_uia`（可选依赖 `uiautomation`，缺包明确给安装命令）：按名称/ControlType/AutomationId 查看控件树，执行 Invoke/SetValue/GetValue/Click/Focus/Toggle，覆盖 Chrome/微信/Electron 等自绘界面。
- **L3 视觉回执**：新增 `rpa_verify`（截图基线 / 图像差分 / 等待变化），numpy 可用时给出变化比例与 bbox，无 numpy 用 PIL 直方图兜底；`rpa_click(verify=true)` 与 `screen_find_click` 点击后自动差分，回答「到底点中了没有」。
- **L4 状态机**：新增 `rpa_flow`：按 `动作 → expect_change/expect_window 校验` 执行，失败重试，校验不过即停并如实报告，不再盲点下一步。
- 可选依赖清单新增 `uiautomation` / `pywinauto`；权限审批、工具域映射、默认启用清单、文档数字与 `tests/test_rpa_layers.py` 回归测试同步。

### 🧠 修复思考档开关失效（2026-12-11）

- **修复「关闭思考无效 / 一直思考」**：`thinking_explicit` 没有加入 `DEFAULT_CONFIG`，而 `load_config` 只保留默认配置里存在的键——用户保存 `none` 后，重载时标记被丢弃，又被旧版 `none → auto` 迁移逻辑改回 `auto`。补默认键并新增「落盘 → 重载仍为 none」回归测试。
- **OpenCode Go/Zen 的思考档真正生效**：以前只对官方端点下发 `thinking` / `reasoning_effort`，网关下选 low/medium/high/max 实际仍按默认档跑。现对 OpenCode 端点下发思考开关与映射后的 effort，`auto` 也按任务复杂度真路由；不支持的网关仍由 400 自动剥离字段降级，不会硬失败。
- **配置保存失败不再伪装成功**：加密或写盘异常时 `save_config` 返回失败，`POST /v1/config` 回 500，避免「界面显示已保存、实际下一轮仍读旧配置」。
- **修复 `tools/validate_tools.py` 误报**：独立 exec 命名空间补上能力地图预算常量（`_TOOL_MAP_MAX_CHARS` / `TOOL_MAP_TOTAL_BUDGET` / `_tool_map_budget`），并把 activate_tools 描述校验对齐现行契约（组名由能力地图 / 降级提示提供）。
- 清理 `_auto_effort` 中的重复 `score = 0`。

### 🧰 功能闭环：任务 / 能力 / 备份 / 搜索 / 待办（2026-11-23）

把上一轮「导航收口」后仍然只存在于后端或缺少入口的功能补齐，重点是长任务可观测与可恢复。

#### 一、任务与后台作业

- 工作台「任务记录」新增详情抽屉：逐步展示工具、耗时、参数预览、失败原因短预览；支持「打开会话」与「重跑这次任务」。
- 新增 `GET /v1/jobs/running` 与全局后台任务条 / 侧栏运行点；刷新或切页后仍能看到「后台仍在生成」。
- 聊天页检测当前会话的在制作业，提供「同步进度」（后端每 4s 落盘在制回合）与停止入口。
- 任务列表新增文本/工具名搜索与「有失败步骤」筛选；作业记录失败步骤新增 `error_preview`（仍只存短预览，不落完整结果）。

#### 二、能力与工具

- 能力包支持安装本地 JSON、重载、卸载（内置包仅可重载，不允许卸载）、熔断重置。
- 工具库支持搜索、收藏、仅看收藏、最近失败、按真实调用/失败率展示健康度；保留一键测试台。
- 修复 `code_lookup` 被映射到不存在的「编程与执行」域导致能力域清单漏 1 项的问题；新增覆盖测试。

#### 三、备份、搜索与待办

- 备份新增恢复：数据与配置 / 全部文件两种范围；恢复前自动再备份，校验 zip 路径穿越，恢复后提示重启。
- 新增 Ctrl+K 全局搜索：会话、工具、指令、角色、记忆、文件、页面与设置项；支持键盘上下选择。
- 新增侧栏「待办」收件箱：待确认记忆可直接写入/忽略，进化提案、失败任务、信任改动、定时任务失败、通道异常统一聚合。
- 定时任务支持启用/停用、立即运行、上次状态/结果/耗时展示；运行状态 15s 轮询。
- 接入通道联系人支持一键打开对应会话。

#### 四、创作与可靠性

- 创作新增「资产」页：工作区目录浏览、最近产物、收藏、搜索、预览、打开/定位。
- 设置新增备用网关：主网关连接失败或模型不可用时只重试模型调用（不重跑工具）；Key 加密存储，默认关闭。
- 直播页面明确标注「本地模拟版」，避免误以为已接真实平台。

#### 五、验证

- 后端 `pytest` 全绿；新增 jobs / backup restore / capability reset / schedules / fallback / abilities coverage 用例。
- 前端 35 套件全绿（新增 `functionalUi.test.mjs`）。
- `check_docs`、`ruff`、`audit_tools`、`validate_tools`、`island_check`、`check_silent_except`、`check_tool_budget` 全通过。

### 🧭 一级导航收口与界面一致性（2026-11-22）

把「按开发模块平铺」的 13 个一级入口收成 6 个用户任务入口，并修掉一批可见的界面缺陷。

#### 一、导航：13 → 6

- **会话 / 工作台 / 创作 / 能力 / 智能体 / 设置**。
- 任务记录并入工作台；角色 / 指令库 / 直播角色并入创作；大脑 / 记忆 / 生命 / 自主 / 授权并入智能体。
- 接入通道、权限与黑名单收进设置；公众号写作从「只能搜索到」改为可见标签。
- 侧栏改为 72px「图标 + 常驻小字」，不再依赖 hover 覆盖层；列表可滚动，1366×650 下 6 个入口与底部状态均可达。
- 六个入口使用不同图标，当前页带 `aria-current`。

#### 二、界面一致性 / 可见缺陷

- 能力中心与能力页合并为「能力」：工具库 / 能力包 / 权限三个标签；「查看全部」现在真的展开全部工具。
- 能力域状态改为真实的「全部启用 / n 项启用」，不再硬编码「稳定」。
- 能力包页改用主题令牌，删除 7 个未定义的 `--color-*` 变量，页面不再像临时拼装。
- 工具数量改为动态数据，删除 115 / 135 等写死数字；能力包页从 `total_tools` 反推内置工具数。
- 工作台「最近产物」兼容 `/v1/situation` 的对象元数据，不再显示 `[object Object]`；角色卡「内置」徽章不再被拉满整行。
- 删除无入口的旧 TasksPage / FilesPage / EvolutionPage / SystemPage，以及只服务旧页面的 OfficePreview / PixelDocViewer 组件。

#### 三、验证

- 前端 34 套件全绿（新增 `navigation.test.mjs`：一级入口、侧栏可用性、能力页回归、旧页面清理）。
- 后端 1371 passed / 3 skipped；`check_docs`、`ruff`、`audit_tools`、`validate_tools`、`island_check`、`check_silent_except`、`check_tool_budget` 全通过。

### 🎭 直播角色 v2（本地 P0）（2026-11-10）

把直播从「事件→一句台词」的机械接口，改成**持续在线的角色**：
每秒判断"要不要说话"，有人说话时可以选择不接，冷场时自己起话头。
本阶段只跑本地（模拟弹幕 + 舞台页），**不接平台、不推流**。设计见 [docs/直播角色.md](docs/直播角色.md)。

#### 一、新增 `live/` 包（平台无关）

- `events.py`：`LiveEvent`（danmaku/gift/enter/follow/like/sc）+ 线程安全事件总线。
- `room.py`：直播间在场状态——观众关系（到访次数/常客）、精力、情绪、话题、最近台词；
  跨场只保留关系，事件/台词/限速时间戳属"现场"，启动时清空。
- `attention.py`：显著性打分。提问/点名/新观众加权，刷屏、复读、超过 25 秒的过期弹幕降权或直接丢弃。
- `prompts.py` / `actor.py`：角色卡**全量**（性格/背景/说话方式/边界）+ 房间状态 + 最近台词 →
  一句台词；合规过滤（不索要礼物/不自我暴露/去旁白）+ 复读检查 + 兜底。
- `voice.py` / `stage.py`：TTS 后台合成与 `audio_seq` 回填；HUD 台词发布。
- `director.py`：每秒决策——回 / 自主开麦 / 沉默；限速窗口内的高价值事件进待回队列
  （最多 3 条，过期 25 秒），精力过低时不再自主开麦。
- `simulator.py` / `simulate.py`：本地剧本（新观众、常客复读、礼物、键盘侠刷屏、长冷场）
  与命令行跑通（`python -m live.simulate --dry` 可离线自检）。

#### 二、`live_engine.py` 重构为薄门面

- 旧接口（`on_gift` / `on_chat` / `latest_line` / `podium_data` / `_deliver` …）保持兼容：
  导演未运行时同步回一句，运行时事件入总线由导演统一决定。
- 打赏账本 `live_state.py` 退回"只记账"，不再驱动人格与情绪。
- 新增 `room()` / `room_snapshot()` / `start()` / `stop()` / `tick()` / `status()` /
  `sim_start()` / `sim_stop()` / `sim_step()`。

#### 三、舞台页（立绘占位）

- 新增 `live_hud/stage.html|css|js`：立绘占位（呼吸/眨眼/说话口型）、气泡台词、字幕、
  弹幕流、人数/精力/情绪、`开始/停止/单步` 本地模拟按钮；OBS 可直接作浏览器源。
- 免 token 的 `/live/data` 扩展为 `{snapshot, events, line, room}`；新增
  `GET /v1/live/room`、`POST /v1/live/sim`。
- **语音改走免 token 的 `/live/audio/<hash>.mp3|wav`**：`<audio>` 标签与 OBS 浏览器源
  带不了 `Authorization` 头，原先的 `/v1/tts/audio` 会 401——表现就是「有字幕、没声音」。
  文件名是内容哈希，舞台与 HUD 按 `audio_seq` 判重播。

#### 五、修复（本轮同批）

- **首次弹幕被判"复读"**：`submit` 会把当前事件记进去重窗口，打分时又把它自己算成复读
  （−2.4 分），结果普通弹幕几乎都不回，只有带问号或礼物的勉强过线。
  `Room.repeated(..., before=ev.ts)` 现在排除事件自身；新增回归用例。
- 舞台页弹幕昵称取错字段（`user` → `user_name`）；立绘补了尾鳍/背鳍/高光。

#### 四、配置与测试

- 新增配置：`live_persona_id`（角色卡）、`live_idle_speak_seconds`（冷场阈值）、
  `live_max_lines_per_minute`（限速）。
- 新增 `tests/test_live_room.py`（20 用例）：观众关系、精力衰减、注意力打分、导演决策、
  限速待回队列、模拟器剧本、舞台音频归属、门面接线。

### 🩹 直播玩法与「配置项空转」修复（2026-11-10）

本轮来自一次真实排障：修的都是**能复现的功能缺陷**，不是风格问题。每条都带回归用例。

#### 一、直播角色（`live_state` / `live_engine`）

- **饱腹衰减改为按每笔打赏计时**：旧实现用「当日重置时刻」统一起算衰减，
  开播 6 小时后衰减量就 ≥ 1 个额度——观众打赏满当日额度，`filled` 仍是 0、
  角色永远显示"极度饥饿"，付费玩法下午直接失效。现在每笔打赏从到达时刻起
  按 `hunger_hours` 线性流失（新增 `satiety_yuan`/`satiety_at`，旧状态文件自动迁移）。
- **`reset_hour` 配置真正生效**：`_today_key()` 改为接收实例配置，不再读模块级
  `DEFAULTS`（此前在设置里改重置时刻毫无效果）。
- **合规过滤不再误杀英文**：`_SELF_EXPOSE` 的 `AI` 改为带拉丁字母边界
  （`(?<![A-Za-z])AI(?![A-Za-z])`）。此前 `said` / `again` / `main` 都会命中，
  任何英文台词必然被丢弃并回退成兜底句。
- **打赏/弹幕接口不再被 TTS 拖住**：语音合成移入后台线程，台词立即发布供 HUD
  轮询（响应新增 `audio_pending`）；LLM 超时上限收敛到 10s（模型慢即降级兜底）。
  HUD 端改用 `audio_seq` 判重播，异步语音后到也能正常播放（按 `seq` 判重会永远不播）。

#### 二、配置项不再是摆设

- **`life_tick_seconds` 生效**：生命循环 `tick()` 按配置节流（租约仍每轮续期，
  不会因此掉线；`force=True` 不受限）。
- **`life_auto_archive` 生效**：睡眠结束前自动生成一次大脑快照（`brain_v{n}.whale`），
  失败只记 degrade，不影响睡眠结果。
- **删除死配置**：`plugin_market_url` / `plugin_market_public_key` / `PLUGIN_MARKET_URL`
  ——在线插件市场已随 v3.18 能力包重构移除，这些键没有任何读取点；
  文档同步删除过时的 `/v1/plugin_market*`、`/v1/plugin_studio*` 端点清单。

#### 三、MCP 入口接线（此前是死代码）

- 新增能力执行体 `exec.type = "mcp"`（[docs/能力协议.md](docs/能力协议.md) §4.5）。
- `mcp_client.load_into_runtime()`：把 `config.json` 的 `mcp_servers` 里每个外部工具
  翻译成 `p_mcp_<server>_<tool>` 能力包（工具名归一化、schema 兜底为 object）。
- `api_server.start_server()` 在能力包装载后用**后台线程**调用它（未配置=no-op，
  单 server 失败只降级）。外部 MCP 工具因此真正进入能力地图并享受超时/熔断/卸载。

#### 四、更新链路验签落地

- 新增 `update_verify.py`：Ed25519 签名（公钥支持 base64 原始公钥或 PEM）+
  产物 SHA-256 校验；`verify_release()` 对"去掉 signature 字段的规范化 JSON"验签。
- `GET /v1/update/check` 接上它：配置 `update_public_key` 后**fail-closed**
  （缺签名/验签失败不报告可更新，并把原因回给前端）；响应新增 `verified`。
- README / AI 指南 / TECH_NOTES 更正为真实能力：检查更新只做版本比对，
  不自动下载安装；签名校验针对**发布清单**，产物用 `verify_sha256()`。

#### 五、门禁与测试卫生

- `tools/check_docs.py` 的 23 处数字漂移已对齐（路由 123 / 测试文件与用例数随本轮更新）。
- `tests/test_evolve_guard.py` 的 skip 条件改为「git 与 ruff 都齐全才跑」：
  此前缺 git 会 skip、缺 ruff 却硬失败，形成只在开发机上红的测试。
- 新增回归：`tests/test_live_engine.py`、`tests/test_update_verify.py`，
  并给 `test_live_state.py` / `test_life_core.py` / `test_mcp_client.py` 补用例。
- 修掉 `api_server._channel_action` 中恒等于 name 且从未使用的 `label` 表达式。

## v3.28.0（2026-10-24）—— 🐧 QQ 官方 Bot 接入

**版本号 3.27.0 → 3.28.0。** 在本地 OneBot/NapCat 之外，新增腾讯官方 QQ Bot API v2
通道：不依赖 NapCat / OpenClaw / Hermes，鲸语自己完成鉴权、WebSocket 网关、
C2C 私聊、角色与会话。

### 一、官方 QQ Bot 通道

- 新增 `qq_official.py`：
  - `POST /app/getAppAccessToken`（AppID + AppSecret）获取 Access Token；
  - `GET /gateway` 获取 WebSocket 网关；
  - `C2C_MESSAGE_CREATE` 私聊事件；`GROUP_AND_C2C_EVENT` intent（`1<<25`）；
  - 心跳、断线重连、消息去重、`msg_id + msg_seq` 被动回复；
  - 单聊被动回复 60 分钟 / 每条消息最多 4 次，按官方限制截断。
- 每个 `user_openid` 独立「联系人 → 会话 → 角色」映射
  （`DATA_DIR/qq_official_state.json`）；切换角色自动重置会话。
- 回复复用 `api_server._companion_reply`：dialog 模式、无 Agent 工具、角色卡 +
  角色级记忆；会话落盘后可在网页会话列表查看。
- 图片：下载官方附件到本地后作为原生视觉输入；语音：优先使用官方
  `asr_refer_text`，否则下载 WAV 转写（可选 faster-whisper）。
- 安全与限额：默认关闭、AppSecret DPAPI 加密、允许 openid 白名单、每联系人限流、
  静默时段、回复长度上限；主动测试消息可能受官方频控限制。
- 新增「QQ 官方」页：AppID/AppSecret、默认角色、openid 白名单、限流、静默时段、
  启动/停止、连接检测、测试发送、最近联系人。

### 二、接口与依赖

- 新增 `GET/POST /v1/qq-official`（状态 / save / start / stop / probe / test）。
- 新增核心依赖 `aiohttp>=3.9`（WebSocket），并加入 `deps.py` 自动安装清单。
- 新增 `tests/test_qq_official.py`，覆盖配置、命令、被动回复体、路由与 API。
- 文档同步 `README.md`、`MODULES.md`、`docs/AI_PROJECT_GUIDE.md`。

### 三、官方 Bot 使用前提

- 在 `q.qq.com` 创建机器人，启用单聊/C2C 与 `GROUP_AND_C2C_EVENT`；
- 官方接口用 `user_openid`，不是 QQ 号；
- 沙箱阶段只能接收沙箱测试入口的消息；主动消息受官方频控限制；
- AppSecret 一旦泄露必须立即在开放平台重置。

### 四、验证

- 后端全量：**1286 passed, 1 skipped**（131 个 pytest 文件 / 1287 用例）。
- 前端：**32/32** 套件通过，`typecheck`、`build` 通过。
- 工具门禁与 `check_docs.py` 全通过；文档规模数字与源码一致。

## v3.27.0（2026-10-24）—— 🐋 角色扮演 + 本地 QQ 陪伴

**版本号 3.26.1 → 3.27.0。** 新增「角色」与「QQ」两条产品线，并把长期陪伴需要的
记忆隔离、媒体消息与安全边界一起补齐。QQ 通道默认关闭，不配置即不外发。

### 一、角色扮演（网页版）

- 新增 `personas.py`：角色卡单一事实源，`DATA_DIR/personas.json` 原子读写。
- 角色卡字段：头像、名字、一句话设定、性格、说话方式、背景、世界场景、关系、
  开场白、对话示例、角色边界。
- 新增「角色」页：内置 3 个角色，支持新建 / 编辑 / 复制 / 删除；点「开始对话」直接
  进入绑定该角色的会话。
- 对话页头部新增角色选择器；`persona_id` 随会话保存，重新打开会话自动恢复。
- 角色只作用于 dialog 模式；任务模式完全忽略；「纯净模式」下不注入角色。
- 角色提示词自动附加安全底线：不冒充真人、不编造共同经历、可随时出戏、不诱导
  排他依赖。

### 二、角色级记忆（与全局记忆隔离）

- 新增 `persona_memory.py`：`DATA_DIR/persona_memory/<persona_id>.json`，每个角色
  一份独立长期记忆。
- 角色对话自动提炼只写当前角色，不写 `memory.json` / 大脑投影，避免多角色串记忆。
- 新增 `context.persona_memory` Provider：按当前用户消息相关度检索后注入。
- 角色卡片显示记忆条数；「记忆」面板支持查看、单条删除、清空；删除角色时同步清理。

### 三、本地 QQ 陪伴（OneBot v11 / NapCat HTTP）

- 新增 `qq_onebot.py`：本地事件监听（默认 `127.0.0.1:8756`）+ OneBot HTTP API 出站，
  不新增第三方协议依赖，也不内置 QQ 登录。
- **仅私聊**：`message.private` 才处理，群消息忽略。
- 每个 QQ 独立「联系人 → 会话 → 角色」映射（`DATA_DIR/qq_state.json`）；切换角色
  自动重置会话。
- 回复走 `api_server._companion_reply`：dialog 模式、无 Agent 工具、复用角色卡与
  角色记忆，会话落盘后可在网页会话列表查看。
- 安全与限额：默认关闭、访问令牌 DPAPI 加密、允许 QQ 号白名单、每联系人限流、
  静默时段、单条回复长度上限、出站 `auto_escape=True` 防 CQ 码注入。
- 私聊命令：`/角色 <名字>`、`/重置`、`/记忆`、`/帮助`。
- 新增「QQ」页：连接配置、默认角色、白名单、限流、静默时段、启动/停止、测试发送、
  最近联系人。

### 四、QQ 媒体消息

- 图片：下载 OneBot `image` 段到 `DATA_DIR/uploads/qq/`，经 SSRF 校验与 12MB 上限，
  作为原生视觉输入交给模型；图片路径随会话落盘。
- 语音：下载 `record` / `voice` 段，可选 `faster-whisper` 转写后继续对话；未安装时
  自动降级提示，不中断通道。
- 媒体下载上限：图片 12MB / 语音 20MB；失败只影响本条消息。

### 五、接口与文档

- 新增 `/v1/personas`、`/v1/personas/memory`、`/v1/qq`（GET/POST）。
- 同步更新 `README.md`、`MODULES.md`、`docs/AI_PROJECT_GUIDE.md` 的模块地图、端点
  清单、数据目录与测试资产索引。
- 新增 `tests/test_personas.py`、`tests/test_persona_memory.py`、`tests/test_qq_onebot.py`，
  前端新增 `webui/tests/personaRequest.test.mjs`。

### 六、验证

- 后端全量：**1282 passed, 1 skipped**（130 个 pytest 文件 / 1283 用例）。
- 前端：**32/32** 套件通过，`typecheck`、`build` 通过。
- 工具门禁：`audit_tools.py --strict`、`validate_tools.py`、`island_check.py --strict`
  全通过；`check_docs.py` 文档数字一致。

### 七、升级注意

- 角色卡与角色记忆均为新增文件，不迁移旧数据；旧会话无 `persona_id` 时按普通对话处理。
- QQ 通道默认关闭。使用前需在 NapCat 开启 HTTP API 与 HTTP POST 上报，并在「QQ」页
  填写同一访问令牌；语音转写需可选安装 `faster-whisper`。

## v3.26.1（2026-10-19）—— 🧹 修容量回填切片 + 清洗历史噪声

**版本号 3.26.0 → 3.26.1。** 依据一份对 v3.26.0 的复核报告。报告指出两处，一处我确认
为真并已修，一处我**先判为误报、用随机数据验证后发现自己错了**——过程值得留档。

### 一、容量回填的切片下界算错（我引入的 bug）

复核说 `rest` 回填"与设计意图相反"。我先按推理反驳（认为容量未满时回填是对的），
但用 300 组随机数据跑了两个实现的对比，**35 组输出不同**——于是去查，发现真 bug：

```python
rest[len(rest) - need:]   # ✗ 我写的
rest[-need:]              # ✓ 正确
```

当 `need > len(rest)` 时，前者得到 `-(need - len(rest))` 这个**错误的负索引**：
实测 `need=38 / len(rest)=30` 时只回填了 8 条（应为 30 条），库被莫名截断。

注意 Python 负索引会 clamp，所以差异只在 `L < need <= 2L` 区间出现——我第一版回归
测试的数据（L=4、need=44）正好落在盲区，**测试全绿但没抓到**。重设数据后
（L=34、need=44）才验证到会红。

> 教训：**"测试通过了"不等于"测试有效"**。我差点把一条没验证过的断言当成保障。

### 二、历史噪声清洗（复核指出的第一点，成立）

30 条里 `run_python 17 / run_command 7`，且多为无 `args_sig` 的旧格式——它们绕过新准入，
靠注入端"限 1 席"压着，一旦限额调大就会浮现。

新增 `tools/clean_patterns.py`（默认只报告、`--yes` 执行并自动备份）。
**判据与复核的建议不同**：它建议"只删没有 args_sig 的条目"，但那会误伤
`write_file` / `list_dir` / `get_weather`——它们同样没有 args_sig，却是有价值的
参数化调用。真正的判据是「这条是不是可复用的调用模式」：

| 处置 | 规则 |
|---|---|
| 删 | 无参数 / 结果仅 "ok" 等 / 工具名 toolN / **通用逃生舱**（args 是一次性脚本代码） |
| 迁移 | 其余旧条目补 `args_sig`（不删） |

执行结果：**30 条 → 6 条**（删 24 条通用工具，迁移 6 条有价值的）。注入内容现在
4 条全是参数化专业工具。

### 三、关于复核提到的"测试仍在污染真实数据"——实测不成立

跑全量 pytest 前后比对 `data/patterns.json` 指纹：**完全一致**（`df26c839ea4f`，6 条）。
所有涉及 `PATTERNS_PATH` 的测试都用 `tmp_path` 隔离。13:02 那批旧条目来自诊断脚本
本身直接调用记账函数，不是 pytest。

### 四、测试

- 新增 `tests/test_clean_patterns.py` **15 例**：四条删除规则、有价值的旧条目必须迁移
  而非删除、幂等、CLI 默认不动手 / 执行前必须备份 / 文件缺失与格式错误。
- `tests/test_context_injection.py` 新增 **2 例**：容量未满时必须全保留（41 条）、
  超容量时截断且低频工具保底。
- **两处已验证会红**：注入 `rest[len(rest)-need:]` → 1 failed；清洗工具的判据本身
  由用例直接锁住。
- 后端 1210 → **1227 passed**（+17）。

## v3.26.0（2026-10-19）—— 🧾 上下文注入：从「名字列表」改回「可判定的信息」

**版本号 3.25.0 → 3.26.0。** 依据一份实测诊断（`data/workspace/上下文注入问题诊断/`）
修复。诊断的核心判断我完全认同并已逐条核验：**问题不在提示词文本，而在两段 Provider
把结构化数据压成了无判据的名字列表**——`args`、`result`、`chain` 都存了，注入时扔了。

### 一、`context.success_patterns`（问题 A）

```
修复前                          修复后
- write_file                    - get_weather  {'location':'上海'} → 上海天气：Cloudy，25°C
- list_dir                      - list_dir  {'path':'...'} → FILE 上下文注入两处缺陷_...md 19542B
- get_weather                   - write_file  {'path':'...'} → 已写入 ...
                                - run_python  {'code':'...'} → 退出码 0 ...
```

`- run_python` 这种行**无法判定**：同样是 run_python，`print('hi')` 与「生成 docx 表格」
的复用价值天差地别。剥掉 args 后这行提示只剩"这些工具能用"——而这一点工具定义里就有。

采样侧同时修了分布倾斜：实测 20 条里 `run_python` 占 11 条，`pats[-3:]` 必定被通用
逃生舱占满。改为**倒序 + 按工具去重 + 通用工具限 1 席 + args 为空即跳过**。

> 对诊断建议的一处修正：它给的过滤条件是"args 与 result 双空才跳过"，但实测的
> 测试残留是 args 为空、result 恒 "ok"（非空）——拦不住。改为**以 args 为准**。

### 二、记账侧 `_record_success_pattern`（问题 B）

| 项 | 改前 | 改后 |
|---|---|---|
| 准入 | 一律记账 | 三条准入：空参数 / 结果仅 "ok" 等 / 工具名形如 toolN |
| 去重键 | 截断到 200 字符的 args 做等值判断 | **完整参数的 md5**（截断值做等值判断在逻辑上不成立） |
| 异常 | `except: pass` | 走 `degrade()` 留痕（与"失败如实报"一致） |
| 容量 | 全局 FIFO 20 条 | 50 条，且**每工具保底 3 条**（防止低频专业工具被冲掉） |

### 三、`context.tasklog`（问题 C）

实测窗口被「激活」「是否真的落盘了」「需要你真实查看一下，避免幻觉」这类碎片占满，
而真正有交接价值的是「公众号封面图（用 HTML 渲染，不调用接口）」——带决策约束。
改为：长度 ≥8 + 停用词过滤 + **带 `chain`**（"上次怎么做的"的证据）+ 凑不满就少给。

### 四、诊断未覆盖的第四处：`context.plugins` 每轮抛 TypeError

v3.18 拆掉 plugins.py 后，该 Provider 仍写着 `ctx.dep("plugins_hint")()`。生产 deps
里早没这个键，`dep()` 返回 None 后被当函数调用 → **每轮抛 TypeError → 每轮 degrade 记账**。

一个早已失效的 Provider 在后台持续制造噪声，却因为"看起来还在"而无人发现。
改为 `context.capabilities`（读 `capability.list_plugins()`，deps 置空）。

> 教训：**拆掉一个模块后，要反过来查它的依赖方**。

### 五、测试

- 新增 `tests/test_context_injection.py` **18 例**：参数/结果摘要必现、同工具只留最新、
  通用工具限额、专业工具不被冲掉、测试残留过滤、脏数据不崩、任务记录门槛与 chain、
  记账三条准入、哈希去重、**每工具保底**、失败走 degrade。
- `tests/conftest.py` 新增 `isolate_patterns` fixture（显式，非 autouse）。
- 已验证会红：取消通用工具限额 + 改回只输出工具名 → 2 failed。

### 验证

后端 1192 → **1210 passed**（+18）；六道门禁 + ruff 全绿；真实数据下注入效果已复验。

## v3.25.0（2026-10-19）—— 🎯 提示词改为「目标 + 判据 + 边界」+ 能力可用自然语言发现

**版本号 3.24.2 → 3.25.0。** 起因是一份来自模型的自我批评：现有提示词是**禁令清单**
（假设我会犯错 → 处处设卡），结果是把我调教成"安全的执行者"，而非"可信赖的专业人士"。
我认同其中大部分，并按它自己给的三段式重写；同时修掉它指出的第 4 条机械性限制。

### 一、任务纪律重写（`TASK_QUALITY_CORE`）

从「否定式约束为主」改为**目标 → 分级 → 判据 → 硬边界 → 用满能力**：

| 段 | 内容 |
|---|---|
| 目标 | 让用户用最少往返拿到**能直接用、已验证、真实存在**的东西；拿不准就问「能不能让用户少跑一趟」 |
| 执行分级 | **按风险而非按任务类型**：只读/可逆/低成本 → 直接做不预告；可回滚 → 一句话说明；不可逆或涉外部 → 先确认 |
| 验证判据 | 写成**动作**而非态度：写文件→核验存在；写代码→语法自检+测通，没过不算完；引用事实→给来源与时间 |
| 硬边界 | 收缩到 3 条（防注入、不改没让改的、失败如实报）——其余都可裁量 |
| 用满能力 | 有工具就别用代码硬凑；审查自身代码 = 读+小修+跑测试，小修直接改并自证 |
| 成本 | 先给结果再给理由；不展示内部纠结 |

**保留了那条长度守卫没有放宽**：新版本一度超 900 字符上限，我没有改门禁，
而是把措辞压紧到 684（常驻合计 893）。门槛存在的意义就是逼你把话说清楚。

### 二、能力发现：`activate_tools` 接受自然语言（第 4 条限制）

分组懒加载省了上下文，代价是**发现性**——模型不知道自己有什么，只能猜名字，
猜不中就宣称"我没有这项能力"，转头用 Python 硬做一遍。这是本次批评里唯一一条
真的在削弱能力的机械性限制。

现在三种输入都接受：工具名 / 组名 / **中文描述**。传「读文件」会返回候选并激活。

匹配实现（`_discover_tools` + `_tool_haystack`）：
- 索引 = 工具名 + description + 动作短语，**只在本次调用返回，不注入上下文**；
- 中英混合分词：英文取整词、中文取单字（试过 2-gram，"读文件"→"读文" 命中不了
  "读取文件"，因为两字不相邻）；
- 打分 = **加权覆盖率**（长片段权重高）+ 名称命中英文词（强信号可破门槛）；
- 覆盖率 < 0.6 且无名称命中 → 返回空。**噪声比不返回更糟**：实测 "zzzz不存在"
  会撞出 verify_files 等无关工具，模型会把猜测当事实；
- 单个汉字（"的"）直接返回空，改由组名点菜；
- 回传措辞强制带「候选 / 未必精确」，不替模型做决定。

### 三、测试

- 新增 `tests/test_tool_discovery.py` **15 例**：既有行为不变（工具名/组名/未知名）、
  中文描述召回（读文件→read_file、写文件→write_file、查天气→get_weather）、
  英文关键词优先名称命中、中英混合、**噪声必须返回空**（3 条）、单字返回空、
  空值不崩、措辞含不确定性、索引随 TOOLS 重建失效。
- 已验证会红：移除覆盖率门槛后 2 例失败（`zzzz不存在` 与单字噪声回来了）。

### 验证

后端 pytest（+15）；前端未改动；六道门禁 + ruff 全绿。

## v3.24.2（2026-10-19）—— 📐 修「回答只占半屏」：正文宽度上限重复施加

**版本号 3.24.1 → 3.24.2。** 症状：AI 回答只占正文栏的左半，右侧一大片空白。

### 根因：两层宽度上限叠在一起

`.msg-body` 早就有 `max-width: 860px`（阅读栏），而 v3.23 我又给 `.md` 的每个段落加了
`max-width: 72ch`（约 500px）。外层收一次、内层再收一次 —— 文本停在 500px 处，
看起来就像「气泡宽度坏了」。

### 修复

| 改动 | 说明 |
|---|---|
| 删除段落级 `max-width: 72ch` | 宽度上限**只能有一处**，且必须在容器上 |
| `.msg-body` 860px → `min(1100px, 100%)` | 1920 屏上 860px 只占 ~45%，仍像「半屏」；1100px 在保留可读行长的同时明显更充分利用宽度 |

### 验证（截图对比，非目测估计）

用 Chrome 无头 + 静态复现页（真实 app.css + 真实消息结构）截 1440 / 1920 两张：
修复前文本在 ~540px 折行；修复后铺到 1100px 再折行。

### 新增回归（已验证会红）

`webui/tests/readWidth.test.mjs`（2 例）：
1. `.md` 的直接子元素上**不得**声明 `max-width`（防止再次叠加）；
2. `.msg-body` 必须有且仅有 1100px 这一处阅读栏上限。

已注入 `72ch` 规则验证：测试变红并指名 `.md > p`；删除后转绿。

### 验证

前端 30 → **31 套件**全绿；`npm run build` 通过；后端 1177 passed（未改动）。

## v3.24.1（2026-10-19）—— 🚑 修整页崩溃：TDZ（Cannot access 'busy' before initialization）

**版本号 3.24.0 → 3.24.1。** v3.24.0 的首屏是白屏 + 「页面出错了」——**我的错**。

### 根因

时间预算的提醒 effect 被插在 `const { toast } = useContext(...)` 之后、而 `busy` 的
`useState` 声明在 **35 行之后**。`useEffect(fn, [busy, toast])` 的**依赖数组在渲染期求值**，
于是每次渲染都先访问尚未初始化的 `busy` → `ReferenceError: Cannot access 'B' before initialization`
（生产包被压缩成单字母，所以报的是 `'B'`）。

压缩后的名字让人无法一眼看出变量，这也是我第一轮没能定位的原因。

### 修复

effect 移到 `const [busy, setBusy] = React.useState(false);` **之后**。

### 复现与验证（这轮真正花时间的部分）

1. 用本机 Chrome 无头模式 + 探针页（覆盖 `console.error` 与 `window.onerror`，把栈写进
   `data-log` 属性）跑真实产物，拿到带行列号的栈：`index-*.js:34:13933` → 再回读该偏移处的
   源码，看到 `useEffect(..., [B, _])` 紧邻后面的 `let [B,V]=useState(!1)`，确认是 TDZ。
2. 修复后同一探针复跑：无错误日志，`composer-input` / `intent-sum` / `chat-scroll` 全部渲染。

### 新增回归（并已验证它真的会红）

`webui/tests/chatPageSmoke.test.mjs`（2 例）：SSR 渲染 **ChatPage 首屏**，断言不抛错、
渲染出输入框与意图条、且不是错误边界兜底页。

> 为什么这个测试能抓住：`useEffect` 的依赖数组在**渲染期**求值，SSR 也会执行到。
> 已验证：把 bug 注回去 → 测试红，报错正是 `Cannot access 'busy' before initialization`；
> 还原 → 绿。**没有验证过「会红」的回归测试，只是装饰。**

### 顺带修好的测试基础设施

`tests/ssrRender.mjs` 原先把 SSR 产物只写「入口 chunk」，一旦 Rollup 抽出共享块
（如 `quiet.js`）就会 `Cannot find module .../assets/quiet-xxx.js`。现在把**全部 chunk**
按原相对路径落到同一个临时目录再 import 入口——这使得「渲染整页」这类测试成为可能。

### 验证

前端 29 → **30 套件**全绿；`npm run build` 通过；真实产物在 Chrome 无头下首屏正常。

## v3.24.0（2026-10-19）—— 🗂 执行作业落盘：任务成为一等对象

**版本号 3.23.0 → 3.24.0。** v3.23 把过程搬到了仪表，但仪表只活在**当前会话的内存里**——
刷新就没了，换会话就断了。「昨天那个跑挂了」依然只能翻聊天记录。

这一轮补上地基：**一轮生成 = 一条作业记录，落盘、可列表、可筛选、可跳回会话。**

### 一、作业记录（`jobs.py`，新增）

| 项 | 设计 |
|---|---|
| 存放 | `data/jobs/YYYY-MM-DD.jsonl`，**只追加不改写**——进程被杀也写不坏已有记录 |
| 内容 | id / 会话 id / 状态（done·error·stopped）/ 起止时间 / 耗时 / 步数 / 失败数 / 用量 / 步骤列表 |
| 步骤 | `fold_events()` 从作业事件流折叠：`tool_start` → `tool_duration` → `tool`；**按 tool_call id 对齐**，并行调用不会串成一步；无 id 时退回「同名最近一个未完成」 |
| 隐私 | **只存参数与结果的 200 字预览 + 结果长度**，完整内容不落盘（可能是密钥或隐私） |
| 失败语义 | 与后端 `TOOL_RESULT_FAIL_PREFIXES` 一致（`错误：`/`工具执行失败`/`工具参数`/`权限被拒绝`） |
| 健壮性 | 所有 IO 失败只返回 `False`；单行 JSON 损坏跳过不影响其它记录 |

落盘点在 `_run_chat_job_thread` 的收尾处（与 `job.finish` 之后、`_end_job_state` 之前），
异常只记日志——**记账不得影响生成**。

### 二、接口与页面

- `GET /v1/jobs?limit&status&session_id` → `{jobs, summary{count,failed,seconds}}`
- `GET /v1/jobs/<id>` → 单条（含完整步骤列表）
- 新页面「任务」（侧栏）：状态点 + 用户意图 + 时间 / 步数 / 失败数 / 耗时，
  按「全部 · 出错 · 完成 · 已停止」筛选，点击**跳回对应会话**；每 20s 刷新，页面不可见时暂停。

### 三、边界（继续不伪造）

作业记录在**结束**时写入，因此列表里没有「进行中」状态——正在跑的轮次由会话页的
「过程」时间轴负责，两处各管一段。**单步重跑**仍未做：它需要「步骤级执行入口 + 副作用确认」，
不在本轮范围内。

### 四、测试

- 新增 `tests/test_jobs.py` **13 例**：事件折叠（含并行 id 对齐、无 id 合并、失败前缀、
  未完成步骤收口、垃圾数据）、记录构造（字段/耗时/**完整结果不落盘**）、
  追加与倒序列表、按状态/会话筛选、无 id 拒写、目录不可写不抛错、坏行跳过、汇总。
- 后端 1164 → **1177**；前端 29/29；`npm run build` 通过。

### 验证

pytest 1177 passed · 五道门禁 + ruff 全绿 · 端到端：造记录 → 起服务 →
`GET /v1/jobs` 列表/汇总/单条/筛选全部正确 → 清理。

## v3.23.0（2026-10-19）—— 🧭 过程成为仪表 + 意图进入输入框

**版本号 3.22.0 → 3.23.0。** 前两轮修的是「卡」和「吵」，这一轮动结构：
把**执行过程**从正文搬到常驻侧栏，把**授权与预算**从设置页搬到输入框旁边。

### 一、过程时间轴（右栏新增「过程」页签）

过去过程长在正文里，一轮 5–15 步会把回答挤出屏幕；折叠它又只是把信息藏起来。
正确的形态是仪表：常驻一侧、可回放、可筛选、可定位。

| 能力 | 说明 |
|---|---|
| 跨轮汇总 | 轮数 / 步数 / 失败数 / 总耗时（始终按全部轮次统计，筛选不改变总量） |
| 筛选 | 全部 / 仅失败 / 执行中 |
| 定位 | 正文锚点「时间轴」→ 打开右栏并滚动到该轮，高亮 1.2 秒；若当前筛选隐藏了目标轮次，自动切回「全部」 |
| 单步详情 | 失败步骤默认展开（异常不该需要二次点击才发现），其余收起；参数与结果就地可读 |
| 并行可见 | 每轮独立成段，竖线表达时间顺序，为后续并行泳道预留结构 |

正文那一行仍是折叠态「执行过程 · 6 步 · 12.3s · web_search · read_file +2」，
但多了一个「时间轴」入口——一句话概括：**正文只留锚点，过程去仪表看**。

### 二、意图条（输入框下方）

一次委托有三样东西：目标（你打的字）、预算（能跑多少步）、授权（能不能动手）。
后两样过去只在设置页，而它们其实是**单次**决定。

- **授权**：可执行 / 只回答，复用既有 `mode`（task/dialog），不新造权限体系；
- **步数预算**：不限 / ≤8 / ≤20 / ≤50 / 自定义，作为 `max_tool_rounds` 随本次请求下发；
- **时间提醒**：到点弹一条提示，**不中断执行**——没有后端时钟就不假装能拦。

默认只显示一行摘要（`可执行 · ≤20 步 · 提醒 5 分钟`），点开才展开控件。

后端配套：`_Handler._round_budget(body, cfg)` —— 显式优先、非法回退配置、
负数视为不限；`0` 保留「不限」语义，不会被当成「没设」而回退。

### 三、材质与阅读宽度

- 聊天顶栏去掉 `backdrop-filter: blur(8px)` 改实色 + 分隔线：它是**常驻**层，
  滚动时每帧都要重新模糊整条横带，是低端机上最稳定的一类掉帧来源。模糊只留给
  模态/浮层（出现短、面积小，且模糊本身传达「下方不可交互」）。
- 正文段落 `max-width: 72ch`：宽屏下一行 1200px 的中文长行极难回行定位。

### 四、测试

- 新增 `webui/tests/traceModel.test.mjs`（10 例）：耗时解析、步骤/跨轮汇总、
  三种筛选、`fmtSeconds` 进位、脏数据不产生 `NaN`。
- 新增 `webui/tests/intent.test.mjs`（10 例）：归一化（负数/小数/超大值）、
  读写与局部更新、损坏 JSON、存储抛错退化、`0` 不带请求字段、摘要文案。
- 新增 `tests/test_round_budget.py`（5 例）：显式优先 / 缺省回退 / 非法不报错 /
  负数=不限 / `0` 不被当成缺省。
- 前端套件 26 → **29**（traceModel 10 + intent 10 + traceRender 5）。

### 五、边界（如实说明）

「任务台」的完整形态（作业状态机、跨会话任务列表、单步重跑）需要后端把**一轮执行**
持久化成独立对象——目前只有会话级落盘。本轮交付的是它的前端可完成部分：
跨轮汇总 + 筛选 + 定位 + 单步详情。**没有伪造任务状态**。

### 验证

`npm test` 29/29 · `npm run build` 通过（index 297KB / react 219KB）·
后端 pytest · 五道门禁 + ruff 全绿。

## v3.22.0（2026-10-19）—— 📦 执行过程默认折叠 + 入场动画收敛

**版本号 3.21.0 → 3.22.0。** v3.21 那轮把「卡顿」修掉了，这轮修「吵」：
一轮对话里 5–15 个工具步骤全摊在正文中，会把真正的回答挤出屏幕。同时补掉
一个此前漏掉的性能点（切换会话时几十条消息同时播放入场动画）。

### 一、执行过程默认折叠（`toolRail.js` + `Message.StepGroup`）

| 情形 | 折叠/展开 | 理由 |
|---|---|---|
| 历史消息（步骤全部完成） | **折叠** | 用户 90% 的时候只想知道「跑了没、成没成」 |
| 任一步骤失败 | 展开 | 异常不能藏在折叠里 |
| 挂载时正在执行 | 展开 | 否则看起来像卡住了 |
| 用户手动展开过 | 之后都展开 | 折叠是默认值，不是教条（偏好存 `whaletalk.railOpen`） |

**判定只在挂载时做一次**，不随 streaming 实时重算——一轮里工具是分段的，
两次调用之间存在「全部完成」的瞬间，实时重算会让面板反复折叠/展开地闪。

折叠态不是信息黑洞：头部仍显示 `执行过程 · 6 步 · 共 12.3s · web_search · read_file +2`，
失败组额外带红边与「有失败」标记，三角箭头指向展开。

### 二、入场动画只给新消息

`.msg` 原来无条件 `animation: msgIn`：打开一个 60 条消息的历史会话，等于同时启动
60 个合成器动画 + 逐条布局，这正是「点旧会话卡一下」的来源。改为只有末尾两条
（新到达的）带 `.msg-enter`。`React.memo` 比较器同步纳入 `enter`，避免类名不更新。

### 三、测试

- 新增 `webui/tests/toolRail.test.mjs` **11 例**：默认折叠 / 失败必展开 / 执行中展开 /
  偏好优先但失败优先于偏好 / 空脏数据不崩 / 摘要去重与 +N / 偏好写入读回 /
  存储被禁用（SecurityError、QuotaExceeded）时静默退化。
- 前端套件 24 → **26**（`toolRail` 11 例 + `railRender` 4 例 SSR 渲染断言），全绿。

### 验证

`npm test` 26/26 · `npm run build` 通过（index 286.9KB / react 219KB 分包）·
后端 pytest 1159 · 五道门禁 + ruff 全绿。

## v3.21.0（2026-10-19）—— 🎨 界面细节与渲染性能（一轮以「可回归」为前提的优化）

**版本号 3.20.0 → 3.21.0。** 这轮没有加功能，只做两件事：让界面在
可读性/动效可访问性上不再靠「看着还行」，让长对话不再因为全量重解析而掉帧。
两条原则贯穿全程：**能用测试钉住的就钉住**，**不引入新依赖**。

### 一、性能：三处真实热点

| 问题 | 数据 | 改法 |
|---|---|---|
| **流式 Markdown 每帧全量重解析** | 5000 字回复约 60 次/秒 O(n) 解析 | 新增 `renderBudget.js` + `useGatedText`：按**上次解析实测耗时**自适应限流（<2ms 不节流；之后间隔 = 耗时×6，上限 240ms），流结束立刻对齐终态 |
| **后台轮询空转** | 状态栏 8s / 侧栏 10s / 工作台 30s / 安装进度 2.5s / 控制台 2.5s，`document.hidden` 时仍请求并重渲染 | 新增 `usePoll.js` 统一处理：隐藏时不发请求**也不挂定时器**，切回立即补一次；`setTimeout` 链替代 `setInterval`（慢请求不再叠加） |
| **滚动事件逐次 setState** | 每个 scroll 事件触发一次 React 更新（60 条消息列表） | `onScrollThrottled`：`atBottomRef` 立刻更新（发送依赖它），`setShowJump` 合并到每帧一次且值不变不动状态 |

顺带：`vite.config.js` 手动分包（react 运行时 219KB 独立，业务 chunk 504KB → 286KB），
升级代码时 react 块仍命中缓存。

### 二、UI：可量化的问题 + 细节补齐

| 问题 | 事实 | 改法 |
|---|---|---|
| **次级文字对比度不足** | `--text-3` 在抬升面（`--bg-3`）上：starfield 3.93 / deepsea 3.98 / arctic 4.50，低于 WCAG AA 4.5，而它承载 9–12px 的时间戳与提示 | 三主题分别提到 4.57 / 4.53 / 4.67，仍显著低于 `--text-2`（层级不塌） |
| **完全没有 `prefers-reduced-motion`** | 全仓 0 处；脉动、声纳扩散、浮动 logo、呼吸光标 4 类无限动画对前庭敏感用户不友好 | 装饰性无限动画直接关闭；一次性过渡压到 1ms（保留状态变化，去掉运动） |
| **键盘焦点不可见** | 仅 13 处控件自定义 `:focus-visible`，其余靠浏览器默认轮廓（深色底上几乎看不见） | `:where(...)` 低特异性兜底：品牌色 2px 光环，不覆盖既有 `box-shadow` 焦点样式 |
| **数字抖动** | token 数/费用/计时/时间戳为变宽数字，刷新时左右跳 | `font-variant-numeric: tabular-nums` |
| **中文孤行** | 长段落末行常剩 1–2 字 | `text-wrap: pretty`（不支持的浏览器自动忽略） |
| **按压无反馈** | 只有 send/confirm 有 `:active` | 次要操作（msg-op / dlv-ops / st-chip / 菜单项）统一 2% 回弹 |
| **滚动条出现时内容左移** | 短会话跨过一屏时横向跳动 | `.chat-scroll { scrollbar-gutter: stable }` |

### 三、新增两道可回归的门禁（重点）

- `webui/tests/renderBudget.test.mjs`（9 例）：非流式永远立刻解析、短文本不节流、
  等待时间随耗时单调递增且被上限截住、非法耗时（NaN/负数/字符串）不产生 NaN。
- `webui/tests/contrast.test.mjs`（11 例）：**三套主题 × 三层文字 × 四层表面**全部
  ≥ 4.5:1，并断言 text-1 > text-2 > text-3 的层级不倒挂。以后谁调色导致不可读，
  `npm test` 直接红——把「好看」变成可回归的断言。

### 验证

前端 `npm test` **24/24**（新增 2 套件 20 例）· `npm run build` 通过 ·
后端全量 pytest · 五道门禁 · ruff 全绿。

## v3.20.0（2026-10-18）—— 🧬 自进化放权：默认走可验证路径，小改动自动合入

**版本号 3.19.0 → 3.20.0。** 起因是一次关于「提案制度是否低效」的辩论。核对代码后发现：
`self_evolve` 早就是「git 分支 + 四层验证 + 自动回滚 + 待合入」，而 `create_evolution` 只是把
文件写进 `evolutions/`，**不执行、无法验证**。所以低效的根源不是"不许改源文件"，
而是**两个工具的能力差距被一句纪律抹平，模型只能靠猜选路**——结果往往选更省事的那个。

### 三条改动

1. **纪律第 7 条重写**（`config_defaults.TASK_QUALITY_CORE`）：按「能否被自动证明」选路——
   能被编译/测试证明的走 `self_evolve`；跑不起来的架构/产品取舍才用 `create_evolution`。
2. **两个工具的 description 说清分工**：`create_evolution` 明确写「不会执行、无法验证，
   能验证的改动一律别用它」；`self_evolve` 标注为「改主程序的默认路径」。
3. **`self_evolve` 新增 `tier` 参数**：
   - `branch`（默认）：提交分支待人合入；
   - `auto`：验证全过**自动合入当前分支**，并返回合入前的 HEAD 作为一键回滚点。

### auto 档的硬边界（放权的前提，由代码守）

| 边界 | 值 | 理由 |
|---|---|---|
| 信任内核 / 权限 / 网络出口文件 | 禁止 | 这类改动必须有人看一眼 |
| 文件数 | ≤ 5 | 改动面大就要看 diff |
| 改动行数 | ≤ 400 | 同上 |
| 验证 | 四层全过 | 否则自动回滚，不留分支 |
| 回滚点 | 合入前 HEAD | 一条 `git reset --hard` 就能退回 |

### 顺手补上的一道缺口

`self_evolve` 现在**动手前先自检验证链**：缺 `ruff` / `pytest` 直接拒绝演进。
此前缺工具时那两层会以"跳过"形态返回，判定很容易当成通过——等于「分支 + 四层假装」。
这个坑与 v3.18 那次「门禁以崩代红」同源，都是**把失败当成了通过**。

### 验证

- 新增 `tests/test_evolve_policy.py` **9 例**：纪律文本包含判据、auto 边界（敏感文件/文件数/行数）、
  正常通过、非法 tier、缺工具链拒绝、边界判定先于任何 git 操作、两个工具描述的分工。
- 全量回归 + 六道门禁 + CI 四道。

## v3.19.0（2026-10-18）—— ⚙️ 公众号写作三层可配置

**版本号 3.18.1 → 3.19.0。** 把「让 AI 自主决定 vs 能力里硬性规定」这道选择题拆成三层，
每层只负责它该负责的东西（规范见 [docs/能力协议.md §8.5](docs/能力协议.md)）。

### 三层分工

| 层 | 归属 | 落地 |
|---|---|---|
| 配置层（长期偏好） | 用户 | 新端点 `GET/POST /v1/wechat/config`，配置落到 `data/wechat_writer.json`；设置页新增「📝 公众号写作」页签（字数区间、小节数、受众、文风、信源分组、代理开关、时间窗） |
| 参数层（单次） | 模型填，配置兜底 | `run_wechat_writer` 新增 `chars` / `audience`；能力 `p_wechat_article` 声明同名参数（**不写死默认值**） |
| 硬边界层 | 代码 | 字数夹进配置区间、受众只认 `general/geek`、发布永不自动、质检不过不落盘、信源只取配置里的组 |

### 关键实现

- `wechat_writer/config.py`：`load_config(path, overrides)` / `load_config_with_notes()` /
  `apply_overrides(cfg, overrides)`——覆盖**只改内存里的 cfg**，绝不写盘；被夹住的情况返回中文提示。
- `run_once(..., chars, audience)`：把覆盖应用到 `cfg["style"]`，`notes` 随结果返回；
  字数以目标为中心收窄质检窗口（`±10%`），所以"这次要 2000 字"就按 2000 判定，而不是按区间上限。
- 配置读取/写入共用同一个归一化函数：保存后**回读**再返回，越界值由 `load_config` 钳制
  （min≥500 / max≤8000 / sections 2–10 / audience 枚举），设置页看到的永远是生效值。
- 保存是**合并**而非覆盖：只提交 `sections` 时，磁盘上已有的 `tone` 不会被抹掉；未知键直接丢弃。

### 一个刻意的不对称

配置层可以做"长期偏好"，参数层却只能"在偏好允许的范围内调整"——
用户说"写 800 字"而配置下限是 1200 时，**夹到 1200 并如实告知**，而不是照做或报错。
理由：单次指令不该悄悄推翻长期设定，但也不能装作没听见。

### 验证

- 新增 `tests/test_wechat_config.py` **11 例**：越界夹取、区间内收窄、非法受众、sections 钳制、
  旧行为兼容、读写回环、未知键丢弃、部分提交不抹除其它键。
- HTTP 端到端：起服务 → GET 默认配置（1200–2500 / 8 个信源组）→ POST 改 1500–2800 + geek →
  回读生效 → 清理，恢复全新状态。
- 后端全量 + 前端 build / 22 套件 + 六道门禁全绿。

## v3.18.1（2026-10-18）—— 🔄 数据重置工具（可重复的「全新安装」）

**版本号 3.18.0 → 3.18.1。** 新增 `tools/reset_data.py`：把「想要一个全新程序」变成一条
可重复、可解释、可回滚的命令，而不是手删一堆散落的 json。

三级：`cache`（语音合成 398MB / 浏览器配置 75MB / 日志 / 撤销栈 / 旧 plugins 残留，直接删）
→ `business`（再清会话/记忆/统计/产物/上传/引导标记，业务数据**移到** `_archive/reset-<时间>/`）
→ `all`（含配置）。

安全设计：默认只报告不动手（`--yes` 才执行）；只处理**已知名字**的条目，不递归猜测；
`config.json` / `permissions.json` / `secrets.json` / `profiles.json` 永在保留名单；
检测到 8745 端口在监听时直接中止（运行中的进程会继续写这些文件）。

本轮用它把本机两个数据目录（Documents 565.6MB + 仓库 data 80.1MB）重置为全新安装状态，
API Key 保留；冷启动烟测：3 个内置能力包装载（社区按 `default_enabled` 跳过）、172 项工具、无报错。

## v3.18.0（2026-10-18）—— 🧹 拆掉旧插件体系，装 4 个内置能力包

**版本号 3.17.0 → 3.18.0。** v3.17 把能力主干打通了，但旧插件体系还在——两套东西
并存意味着两套心智、两套维护成本，而且旧的那套只会继续漂移。本轮把它**整条拆掉**，
换成 4 个走主干的内置能力包。

### 删除（净减约 1,700 行）

| 对象 | 说明 |
|---|---|
| `plugins.py`（457 行） | `.wtplugin` 校验/安装/卸载/评分 |
| `plugin_app.py`（70 行） | 应用型插件执行器（触发词直跑，绕过 AI） |
| `user_tools.py`（87 行） | 自定义 HTTP 工具加载（插件工具的真正入口） |
| `sample_plugins/`（10 个） | 示例插件：PDF摘要 / SQL查询 / 会议纪要 / 公众号排版 / 周报 / 小红书 / 图表 / 飞侠 / 网页监控 / 翻译润色 |
| 8 个端点 | `/v1/plugins`(GET/POST) · `/v1/plugins/<name>` · `/v1/plugins/run` · `/v1/plugin_market`(+install) · `/v1/plugin_skills` · `/v1/plugin_studio/{generate,install}` |
| 前端 | `PluginsPage.jsx`（484 行）+ 输入框触发词执行链路 + 指令页「插件技能」来源 |
| 工具 | `create_plugin` → 换成 `create_capability` |

示例插件已归档到 `data/archive/sample_plugins_20261018/`（不入库），需要时可取回改造。

**`deepseek_client` 的第二条工具路径也一起拆了**：`custom_tools` 参数、`custom_map` 分发
分支、`_run_custom_tool`（直发 HTTP）、`_custom_tools_fingerprint` 全部移除。`chat()` 现在
只有一个工具来源——`TOOL_CALL_MAP`，而它就是注册表的视图。这条比删文件更重要：
**只要旁路还在，迟早会有人把新工具塞进去。**

### 新增：4 个内置能力包（`capabilities/`，随包分发）

| 能力包 | 能力 | 封装 | 分组 |
|---|---|---|---|
| **公众号写作** | `p_wechat_article` | `run_wechat_writer`（采集→选题→三阶段写作→质检→草稿箱） | 🧩 内置能力 |
| 音乐 MV 成片 | `p_mv_make` | `mv_produce`（音频分析→歌词对轴→分镜→渲染） | 🧩 内置能力 |
| 每日简报 | `p_daily_brief` | `daily_brief`（按主题聚合当日信息） | 🧩 内置能力 |
| 社区互动 | `p_community_cycle` | `community_cycle`（**默认不启用**，需先配密钥） | 🧩 内置能力 |

四个都是 `builtin_ref` 执行体——**重组而非复制**：能力包只声明"用户要什么"，
实现仍在内置工具里，所以不会出现两份代码各自漂移。

### 新增：内置包语义（`bundled`）

- **可停用，不可卸载**：`unregister_plugin` 对 `bundled=true` 直接拒绝（`force=True`
  仅内部热替换用）。理由很实际——卸载掉「公众号写作」这种开箱能力，用户会当成 bug 报。
- `meta.default_enabled: false`：装但不启用（社区这类要有配置才有意义的能力）。
- 加载顺序：先仓库 `capabilities/`（内置），再 `data/capabilities/`（用户自建）。

### 新增：`create_capability` 工具（取代 `create_plugin`）

直接说「加一个能 XX 的工具」，它会把能力声明校验 → 写成 `data/capabilities/<slug>.json`
→ 立即装载。走的是与手写 manifest 完全相同的校验链路，**AI 造的能力和内置能力同一等级**。

### 界面：不再出现「插件」

侧栏「插件市场」→「能力」，页内是能力包（内置/自建、可停用/可卸载）+ 能力清单
（执行体、分组、调用次数、失败率、均耗时）。旧页面里画廊、市场、工坊、触发词全部下线。

### 顺带调整的测试

- `test_tool_split`：AST 重建只比**源码声明**的工具（运行时能力包不在源码里，不该参与比对）；
  内置工具数仍锁 169。
- `test_api_routes`：插件路由断言 → `/v1/capabilities`。
- 删除 `test_plugin_app.py`、`test_custom_tools_cache_uses_content_fingerprint`、3 条插件下载校验用例。
- `permissions.ACTION_TOOLS` 的 `create_plugin` → `create_capability`（信任内核已按流程 `accept`）。

### 验证

- 后端 `pytest` **1135 passed**（删 4 插件相关用例、增 3 内置包语义用例后）；前端 `npm run build` 通过。
- `check_docs` / `check_silent_except`（383 处）/ `check_tool_budget`（169 项，`create_plugin→create_capability` 已留痕）
  / `validate_tools` / `island_check` / `audit_tools` 全绿。

### 已知遗留

- `permissions.ACTION_TOOLS` 等处的旧名字已同步；`trust/baseline` 已按流程推进。
- 旧的 `data/plugins/`（若用户机器上有）不再被读取，可手动删除；不会自动清理用户数据。

## v3.17.0（2026-10-18）—— 🧩 能力主干：插件工具成为一等公民

**版本号 3.16.21 → 3.17.0。** 本轮打通一件结构性的事：**运行时装载的工具与内置工具
进同一张注册表**。这不是"插件功能增强"，是把插件从一条旁路并回主干。

### 缺陷取证（改造前）

插件工具和内置工具走两条互不相交的路，四条证据都能在代码里指到具体位置：

| 链路 | 内置工具 | 插件工具 |
|---|---|---|
| 注册 | `@tool()` → `toolkit._REGISTRY` → 六层 | 写 `user_tools.json` |
| 执行 | `TOOL_CALL_MAP[name]`（注册处已过 `tool_hooks.wrap`） | `chat(custom_tools=…)` → `_run_custom_tool`（`deepseek_client.py:6464`）只发 HTTP |
| 能力地图 | 分组 + 动作短语 + 关键词预激活 | **没有分组** → smart_tools 模式下列不出来 |
| 横切 | 快照 / 信任声明 / 出网账本 / 降级记账 | 全无 |
| 卸载 | —— | 改写 `user_tools.json`，靠 `_source` 标记反删 |

结果是"装了但模型找不到"——它进不了让工具变可靠的那条流水线。

### 新增：能力注册表（`capability.py`）

- **同一张表**：`toolkit.ToolDef` 增加 `source`（`core` / `capability`）与 `plugin_id`；
  `_order_check` 只把 **core 子集**与 `_TOOL_ORDER` 比对（否则插件一装载，六层构建就报
  "顺序表遗漏"）；`build_groups` / `build_preactivate` 把能力工具追加在核心成员之后，
  **声明了已有组名的直接并入**（插件不必自造分类）。
- **六层即时重建**：`deepseek_client.refresh_capability_layers()` 就地改写
  `TOOLS` / `TOOL_CALL_MAP` / `TOOL_GROUPS` / `_PREACTIVATE_HINTS`，并清三处能力地图缓存
  （不清会让模型拿到装载前的地图）。
- **四种执行体**：`builtin_ref`（复用内置工具做组合，**最有价值**）/ `http` / `cli` / `python`。
- **声明即最小权限**：`net` / `tools` / `cli` / `python` / `files`，装机时校验一次、
  **调用时每次强制**。未声明 = 无权限。
- **超时 + 熔断 + 截断 + 记账**：超时返回「错误：…」；连续失败 3 次熔断 60s（坏能力不再
  反复吃掉超时预算）；输出超限截断并注明；失败/超时/权限拒绝全部进 `degrade` 账本。
- **温和失效卸载**：epoch 递增使旧句柄返回「已卸载」，但已进入执行的调用不打断。

### 新增：标准接入与迁移桥

- manifest 规范见 [docs/能力协议.md](docs/能力协议.md)：七个必填项（`api` / `name` / `description` /
  `parameters` / `exec` / `perms` / `groups`），**不声明分组即拒装**——没有分组的能力进不了
  能力地图，等于没装（正是旧插件的病根）。
- `adapt_legacy()`：把 `.wtplugin` v2 的 HTTP 工具转成能力声明，迁移期单向桥。
- 启动自动装载 `data/capabilities/*.json`（单个坏包只报错，不影响其余）。
- 端点：`GET /v1/capabilities`（包 / 清单 / 健康度）、`POST /v1/capabilities`（load/reload/unload，
  `file` 只接受目录内文件名，防任意装载）。

### 新增：核心工具预算门禁（`tools/check_tool_budget.py`）

有了主干，"加功能"有两条成本不同的路。门禁不做禁止，只要求**一次辩护**：新增/删除内置
工具即红灯，需 `--waive "为什么不能做成能力包"` 才放行，变更写进 `core_tool_budget_log.txt`
（时间/作者/增减清单/理由）。已固化 169 项基线并接入 CI 的 `gate-tools`。

### 顺带修复

- `tests/test_model_unified.py` 的旧模型名扫描未排除 `data/`、`workspace/`，本机被运行时
  脚本误伤（同 `check_silent_except` SKIP_DIRS 那类缺陷）。已排除，测试恢复可移植。

### 验证

- 新增 `tests/test_capability.py` **25 例**：manifest 七类拒绝、进六层与分组、`builtin_ref`
  实调、命名冲突整包回滚、热替换、旧句柄温和失效、cli 越权拒绝、路径越界拒绝、熔断、
  超时、截断、健康度、迁移桥。
- 后端 `pytest` **1143 passed**（原 1120 + 25，含两条修复）；`audit_tools --strict` error 0；
  `validate_tools` 169 全链路正常；`island_check --strict` 无孤岛；
  `check_docs` / `check_silent_except` / `check_tool_budget` 全绿。
- 无内置工具改动，`_TOOL_ORDER` 与 169 项 schema 未变。

### 已知边界（v1 有意为之）

- **进程内执行，无沙箱**：与 `run_python` 同一安全模型；故 `python` 执行体必须显式声明
  `perms.python=true`。
- **超时不中断线程**：Python 无法中断线程，超时后工作线程仍会跑完（结果丢弃）。
- 插件工具仍走旧旁路（未迁移）；工具管理页与「能力」文案统一在下一轮。

## v3.16.21（2026-10-18）—— 📏 文档数字的第三轮补盲：11 处漂移 + 4 条规则缺陷

**版本号 3.16.20 → 3.16.21。** 本轮不新增产品能力，只做一件事：把「门禁说全绿、文档却写错」
的残留清掉。起因是一次常规的项目通读——`check_docs.py` 报告「校验通过」，实际核对下来有 **8 处**数字对不上。

### 规则缺陷（为什么门禁看不见）

三处漂移逃逸的病因完全一致：**规则只覆盖某一种写法**，换个标点、加粗或后缀就整段失效。

| 缺陷 | 后果 |
|---|---|
| AI 指南测试文件数规则写作 `个(?: pytest)?文件`——`pytest` 后缺 `\s*` | 正文是「106 个 pytest 文件」（中间有空格），**该规则自入库起从未命中任何一例** |
| README 没有任何路由数规则（只有 MODULES「N /v1 端点」与 AI 指南加粗式） | README 的「106 个 \`/v1\` 路由」长期错到 111 而门禁全绿 |
| MODULES 加粗式「**N 个 /v1 端点**」不被 `N\s*/v1 端点` 覆盖（中间多一个「个」） | 同一段里「106 个端点（等 111 端点…」自相矛盾，且 `--fix` 无法修正 |
| MODULES 的前端套件数、标题版本号均无规则 | 21 vs 实测 22；标题停在 v3.16.17（落后三个小版本） |

### 修正的数字

| 位置 | 原值 | 实测 |
|---|---|---|
| README / MODULES / AI 指南 §4.3 路由数 | 106 | **111** |
| AI 指南 §1 / §14 测试文件数 | 106 | **114** |
| MODULES 前端 node 套件 | 21 | **22** |
| MODULES 标题 / 正文版本 | 3.16.17 | **3.16.21** |
| `api_server.py` 行数（MODULES / AI 指南 4 处） | 10,351 | **10,724** |
| `deepseek_client.py` 行数（MODULES / AI 指南 4 处） | 5,927 | **6,540** |
| `web_app.py` 行数 | 925 | **989** |
| 源码总行数 | 7.2 / 7.6 万 | **8.3 万**（4.1 + 1.9 + 2.4） |

顺带修掉 `MODULES.md` 里 `--fix` 自动改写留下的病句「**106 个 /v1 端点**（等 111 端点…」。
行数类数字**不进门禁**：任何一次提交都会让它失效，逐次 `--fix` 只会制造噪声——这类数字以源码为准。

### 新增四条门禁规则（`tools/check_docs.py`）

`README` 路由数、`MODULES` 加粗端点式、`MODULES` 前端套件数、`MODULES` 标题版本号；
并把 AI 指南测试文件数规则的空格缺陷改正。加规则前先验证「能抓到当前的 6 处」，避免又写一条永不命中的规则。

### 顺带修复：`gate-tools` 连续 4 个提交红灯

查 CI 时发现 `gate-tools` 从 `13a0373` 起一直 failure，但四个提交的说明都写着「门禁全绿」。
日志给出的是**崩溃而非判红**：

```
UnicodeEncodeError: 'charmap' codec can't encode characters in position 1-2
  File "tools\check_silent_except.py", line 210, in main
    print(f"[提示] 有 {len(fixed)} 处基线位置已不存在…")
```

两个缺陷叠在一起：

| 缺陷 | 后果 |
|---|---|
| `check_silent_except.py` 缺 `sys.stdout.reconfigure(encoding="utf-8")`（其余四道门禁都有，唯它漏配） | windows-latest 的 cp1252 控制台编不出中文，**任何一句输出都会让它崩**，以崩代红 |
| `SKIP_DIRS` 未排除 `data/` 与 `workspace/` | 扫描把 agent 运行时写出的脚本当源码：本机因此多出 3 处 `data/workspace/*.py` 的「新增」，基线里同时冻结了 3 条本机才有的指纹——**同一道门禁在本机与 CI 得出两种结论** |

修法：补 stdio 加固（与 `check_docs.py` 同款）＋ `SKIP_DIRS` 增加 `data` / `workspace` / `.venv` / `venv` /
`.pytest_cache` / `.ruff_cache`，然后 `--update-baseline` 把被污染的基线收紧到 **390 处**（原 393，剔除 3 条
运行时产物指纹）。并核对「扫描到的 57 个文件全部被 git 跟踪」，确保基线可跨机器复现。

### 验证

- `python tools/check_docs.py` → **校验通过**（实测：169 工具 / 111 路由 / 14 域模块 / 版本 3.16.21 / 114 测试文件 / 22 前端套件）。
- `python tools/check_silent_except.py` → **通过（390 处全部在基线内，无新增）**；
  `PYTHONIOENCODING=cp1252` 下复跑同样通过（模拟 CI 的 cp1252 控制台，验证不再崩溃）。
- `tools/audit_tools.py --strict` → error 0；`tools/validate_tools.py` → 169 工具全链路正常；
  `tools/island_check.py --strict` → 无孤岛。
- 无代码逻辑改动，`api_server.py` / `deepseek_client.py` / `agent_tools/` 均未触碰。
- 本机未安装 pytest，用例数校验按既有约定跳过（不影响本轮改动判定）。

## v3.16.20（2026-10-17）—— 🩺 可诊断性：诊断包 + 静默失败基线门禁

**版本号 3.16.19 → 3.16.20。** 本轮不新增产品能力，补的是**排障能力**。起因是一个量化事实：

| 指标 | 实测（改造前） |
|---|---|
| 静默吞异常（`except` 体只有 `pass`） | **393 处** |
| `degrade()` 调用点 | **30 余处** |
| 用户遇到「AI 变笨/工具没反应」时能拿到的东西 | **没有**——只能翻 `data/logs/` |

`degrade.py`（P0-3）、`tool_trace`、出网账本三套器件早已在位，缺的是**出口**。

### 新增：诊断包（`diagnostics.py` + `/v1/diagnostics`）

一份 JSON 收齐七类事实：版本与平台、**与默认值不同的配置项**（凭据自动打码、长串截断）、
降级账本（哪项能力在静默失效、累计次数、critical 标记）、最近错误日志尾部、
工具与路由规模、可选能力可用性、数据目录占用 Top-10。

- 入口三处：UI「设置 → 诊断」两个按钮（导出 / 查看摘要）、`GET /v1/diagnostics`（`?summary=1`
  只回摘要）、`POST /v1/diagnostics`（导出到 `DATA_DIR/diagnostics/`）、CLI `python diagnostics.py --export`。
- **永不抛出**：每段采集独立 try，失败进 `collection_errors` 而不是让整份报告崩掉（有测试锁定）。
- **默认脱敏**：只输出与 `DEFAULT_CONFIG` 不同的键；键名含 password/token/key/secret 一律 `<redacted>`；
  容器值只留类型与规模（有测试锁定「明文密码不出现在报告里」）。
- 顺带接上了 `toolkit.registry_names()`——它此前是「有实现、零调用」的一员，现在负责报告工具数。

### 新增：静默吞异常门禁（`tools/check_silent_except.py`）

不搞「一次性全改 393 处」——多数是无害探测/清理。做法与 `self_evolve` 的 lint 闸门同源：**基线差分**。

- 存量按**指纹**固化（`文件 | 函数限定名 | except 类型 | try 首句 | 同签名序号`），不按行号，
  所以改一行不会让整份基线失效；同一函数里两处「长得一样」的静默点也能各自计数。
- 新增 → 红灯；豁免写 `# noqa: silent-except: 原因`；修完可 `--update-baseline` 收紧。
- `--report` 给出分类视图：资源探测/清理 138 · 可选依赖 87 · **待人工评估 168**（含 Top 模块），
  避免「一把抓」。已接入 CI（`gate-tools`）。

### 修复：9 处「失败会让用户看到假象」的静默点

不追求干净，只修「失败时用户会被误导」的那些，全部补上影响描述：

| 位置 | 失败时的假象 |
|---|---|
| `api_server._handle_chat` → `_chat_harvest` | 这轮对话没进长期记忆，用户以为它记住了（critical） |
| `api_server` 流式作业 → `_record_tasklog` | 任务链缺失，热图/统计少一次记录 |
| `api_server._record_tasklog` → 落盘 / `_crystallize_skills` | 任务统计重启即丢 / 成功经验不沉淀为技能 |
| `context_providers` → self_profile / memory_full 去重 | 目标与记忆段落重复注入，占用预算 |
| `deepseek_client` → `on_metrics` | 界面不显示本轮速度与 token |
| `deepseek_client` → 工具开始事件 | 工具卡片不出现，界面像卡住 |
| `deepseek_client` → `_bind_thread_client` | 并发会话可能串用网关配置 |

### 测试与门禁

- 新增 `tests/test_diagnostics.py`（11 例：分节齐全、单段失败不传染、凭据打码、导出落盘、
  导出失败降级、日志尾部、指纹稳定、两个端点注册）与 `tests/test_silent_except_gate.py`
  （6 例：抓新增、认豁免、基线覆盖、重复点各计数、仓库基线自洽、基线有序唯一）。
- 后端 `pytest` **1060 passed**；前端 `npm test` 22/22、`npm run build` 通过；
  五道门禁全绿（新增 `check_silent_except`）。
- `check_docs` 口径随之更新：路由 106 → **107**（`/v1/diagnostics` 一个路径、GET+POST 两个端点）。

### 遗留

- 168 处「待人工评估」的静默点仍在（基线内）。**它们不会自己变好**：改到某个模块时顺手看一眼
  `--report` 里该模块的清单，比一次性大扫除有效。

## v3.16.19（2026-10-17）—— 🔐 授权面板接管社区侧真实授权

**版本号 3.16.18 → 3.16.19。** 本条修的是 v3.16.18「已知遗留」里那处**安全承诺落空**：
面板写着「未勾选的权限，大脑一律不能做」，但实际约束大脑行为的是**社区侧**的授权，
而面板改的是**本机**另一份 grant——两套存储互不影响，用户勾选与撤回都不产生效果。

### 缺陷取证（改造前）

- `community_client.plan(who, …)` 用 `who["scopes"]`（社区站 `whoami` 返回的授权）过滤动作，
  未授予的 `post`/`reply`/`like`/`message_*` 一律不产出——**真正的闸门在社区侧**。
- 而 `POST /v1/brain/grant` → `brain_grant_adapter` → `brain_grant.py` 写的是
  `DATA_DIR` 下的本机 `brains.json`/`grants.json`；`brain_grant.check_scope()` 与
  `brain_identity.verify_brain_key()` **全仓库零调用点**（含测试），只有定义没有使用者。
- 词表也不一致：社区侧实际会校验 `play`（进游戏房间），本机 `SCOPES` 里没有这一项，
  于是「已授予游戏权限」在面板上无处显示。

### 改造

- **`community_client.py`** 新增授权读写通道（`SCOPE_META` / `grant_snapshot()` /
  `grant_write()` / `grant_revoke_all()`）：面板读的就是 `GET /api/v1/brain/whoami` 的
  真实 scopes，写的是 `POST /api/v1/brain/grant` 的全量覆盖语义，**写完回读一次**，
  面板显示与事实一致。远端独有、面板词表未收录的维度**保持原值**，不会被静默关掉。
- **`brain_grant_adapter.py`**：配置了社区大脑密钥（= 已一键接入）时，`list`/`set_grant`/`revoke`
  直接作用于社区侧，返回 `source: "community"`；`create_brain`/`rotate`/`status`/`audit`
  给出「去哪儿做」的具体指引，而不是静默改一份无效的本地记录。未接入社区时仍走原本地路径
  （`source: "local"`），本地实验行为不变。
- **`brain_shared.SCOPES`** 补 `play`（参与游戏），与社区侧校验维度对齐。
- **`BrainGrant.jsx`**：按 `source` 提示当前作用域（社区侧 / 本机），社区模式隐藏
  「创建大脑 / 轮换密钥」（这两件事属于接入流程），保留「撤回全部授权」。

### 验证

- 新增 `tests/test_brain_grant_remote.py` **9 个用例**（社区站替身，全程无网络）：
  未接入时给出接入指引、读取真实 scopes、HTTP 401 透出、全量覆盖写 + 回读、
  远端独有维度不被关掉、撤回全关、adapter 的三条社区路由、本地兜底。
- 后端 `pytest` **1043 passed**（原 1034 + 9）；前端 `npm test` 22/22、`npm run build` 通过；
  四道门禁全绿。

### 边界说明

- 本次只让「授权」变成事实，**没有**给社区能力增设新的外发路径：社区实验仍默认关闭，
  未配置密钥即不外发；`experiments/` 社区站本体依旧不入库。
- 授权读取依赖社区站可达；不可达时面板明确报「连不上社区站：…」，不伪造一份空授权。

## v3.16.18（2026-10-17）—— 🔬 门禁补盲：文档数字的最后两块盲区 + 测试可移植性

**版本号 3.16.17 → 3.16.18。** 本轮不新增产品能力，只做**门禁与测试**：
把两处「门禁口径存在、但实际从不生效」的盲区补上，让发版时的数字同步不再靠人记。

### 门禁盲区（`tools/check_docs.py`）

- **多捕获组规则只校验第一组**：AI 指南的测试规模规则原为
  `(\d+)\s*个文件 / (\d+) 用例`——主循环只用 `group(1)` 比对，**用例数自入库起从未被检查**。
  后果实测：README/MODULES 已同步到 1032 时，AI 指南仍写 1032（本轮实测 1034），
  门禁全程常绿。已拆成两条单组规则（`测试文件数` / `测试用例数`），并把
  「每条规则必须恰好一个捕获组」变成门禁自身的**不变式**——再写出多组规则会直接报
  `[规则缺陷]`，这一格从「靠人看」变成「机器拦」。
- **版本号完全在门禁之外**：`config_defaults.VERSION` 是单一源，但 README 两处、
  AI 指南三处的「当前 3.16.x」此前**只能靠人记得手改**（发版必踩）。本轮新增 5 条
  版本声明规则（`README 单一源说明` / `README 英文简介` / `AI 指南标题` / `AI 指南单一源说明`
  / `AI 指南页脚口径`），并让比对逻辑支持字符串型声明（原实现 `int(group(1))` 遇到版本号会抛异常）。
  本版发版即由 `--fix` 自动同步 5 处，未手改任何一处。
- **孤儿文档**：`docs/提案-修复self_evolve的lint闸门被基线告警卡死.md`（89 行）在上一版
  末尾合入后**未被任何文档引用**，直接触发 v3.16.17 新增的孤儿文档门禁。已挂进
  AI 指南 §16 文档地图。
- 两条新规则均做过**反证测试**：临时把 AI 指南用例数改回旧值、并插入一条双捕获组规则，
  门禁分别报 `[不一致]` 与 `[规则缺陷]`，确认不是「写了不生效」。

### 测试可移植性（`tests/test_node_resolve.py`）

- **本机（nvm + node 在 PATH）跑整套 pytest 必挂 1 项**：`test_resolve_node_env_returns_npm_and_env`
  在 `if dirs:` 分支里断言「第一个探测目录已前置进子进程 PATH」，而 `resolve_node_env()`
  在 `node`/`npm` 已在 PATH 时**走快路径提前返回、根本不改写 PATH**。
  CI（Linux，探测目录为空）恰好绕过该分支，所以长期未被发现——属「只在开发机上红」的
  测试缺陷，会让本地回归的可信度归零。
- 已拆成两条**分支明确**的用例：`…_prefers_path_when_node_available`（快路径不改写 PATH）
  与 `…_prepends_discovered_dir_when_node_missing`（nvm 兜底必须前置，用 monkeypatch 模拟 node 缺席）。

### 验证

- 后端 `pytest` **1034 passed**（原 1032 + 本版新增 2 条分支用例）。
- 前端 `npm test` **22/22 套件通过**（全新检出需先 `npm --prefix webui install`，缺 `vite` 时
  `markdownRender` 套件会报 `ERR_MODULE_NOT_FOUND`——是依赖未装，不是渲染回归）。
- 四道门禁全绿：`check_docs`（含新增 5 条版本规则）/ `audit_tools`（169 工具 error 0）/
  `island_check`（无孤岛）/ `validate_tools`（169 工具全链路）。

### 已知遗留（下一轮）

- **`brain_grant.check_scope` / `brain_identity.verify_brain_key` 仍无任何调用点**：
  社区周期实际按**远端** `whoami.scopes` 过滤动作（`community_client.plan`），而
  「授权」面板写的是**本机** DATA_DIR 里的 grant，两者互不影响——面板文案
  「未勾选的权限，大脑一律不能做」当前**不成立**。→ **已在 v3.16.19 修复**（面板接管社区侧授权）。

## v3.16.17（2026-10-01）—— 🧩 修复「写了没接上」的隐藏缺陷 + 门禁加固

**版本号 3.16.16 → 3.16.17。** 本轮为**修复与加固**版本，不新增产品能力：把三个
「完整实现 + 有测试 + 有后端接口，却没有任何调用点」的功能接回去，并修掉三处
「机制存在但不生效」的门禁/可移植性缺陷。

### 修复的真实缺陷

- **三个功能此前「写了却没接上」**（编译器/测试/门禁都不会报错——没人 import 就不进构建）：
  - **产物预览**：`OfficePreview.jsx`（247 行，xlsx/Word **就地编辑回写**）与
    `PixelDocViewer.jsx`（84 行，pdf/docx/pptx 像素级渲染）零调用点，而后端
    `/v1/files/preview`、`/v1/files/raw`、`xlsx_edit`/`docx_edit` 工具一应俱全。
    用户实际只能看到文件名列表、无法预览任何产物。现由 `FilesPage` 点击文件即预览。
  - **`team_run` 流水线展示**：后端仍在输出 `__TEAM_JSON__{...}`，但唯一解析它的
    `ToolCard.jsx` 已无调用点，用户看到的是原始 JSON。现由 `Message.jsx` 的 `Step`
    内联解析为步骤条，并从展示与「复制」内容中剥离该 JSON 尾巴。
  - **`mcp_client.py`（195 行 / 5 个公开函数 / 5 个用例）永远拿不到配置**：它读取
    `config_utils.load_config()["mcp_servers"]`，而**该键从未存在于 `DEFAULT_CONFIG`**，
    即便被调用也永远返回空列表。已补配置键（默认 `[]` = 不连接任何外部 server）。
- **CI 的孤岛门禁此前永远为绿**：`island_check.py` 仅在带 `--strict` 时「有缺口返回 1」，
  CI 却调用时不带该参数 → 门禁恒返回 0，形同虚设。已改为 `--strict`（当前实测无缺口）。
- **大小写可移植性 bug**：`BrainPage.jsx` 以 `./BrainGrant.jsx` 导入，而磁盘/git 上的真实
  文件名是 `braingrant.jsx`。Windows 大小写不敏感所以本地正常，**Linux/macOS 上会直接构建失败**。
- **`webui/src/extractProducts.js` URL 误报为产物路径**：盘符正则 `[A-Za-z]:[\\/]` 会把 URL 的
  scheme 当盘符——`http://x/a.png` 提取出伪路径 `p://x/a.png`、
  `https://cdn.example.com/img/photo.png` 提取出 `s://cdn.example.com/img/photo.png`，
  污染右栏「本会话产物」列表。修法：正则加前缀断言 `(?<![A-Za-z0-9])`。
  **该缺陷此前一直躲过 CI**——对应的 `extractProducts.test.mjs` 从未被 runner 执行（见下）。

### 结构性修复：前端套件「存在即被跑」

- **`webui/runTests.mjs`（新增）**：前端跑测器改为**自动发现** `tests/*.test.mjs`。
  旧写法是在 `package.json` 里手写 `node a.mjs && node b.mjs && …` 长链，实测已漂移——
  `extractProducts.test.mjs` / `segmentNotes.test.mjs` 两个套件躺在 `tests/` 却**不在任何 runner 里**，
  其中前者带着真实失败断言长期静默。现 `npm test` 跑全部 **22 个**套件（原为 20），
  新增套件零配置即进 CI。`test:fast` 保留（跳过重型渲染套件）。

### 门禁加固（`tools/check_docs.py`）

- **新增实测口径**：工具域模块数（`agent_tools/tool_*.py` = 14）、前端 node 套件数（= 22）。
- **新增坏链检查**：文档内相对链接目标不存在即失败——`experiments/鲸群实验场/` 被剥离且
  **在 `.gitignore` 内、不随仓库分发**，README 却长期链过去（点开即 404），本轮已改为纯描述。
- **新增孤儿文档检查**：`docs/*.md` 必须至少被一份文档引用。`插件开发指南.md`（296 行）曾长期
  **零引用**——内容正确但没人找得到。已挂进 README 文档表，并给 AI 指南新增「§16 文档地图」。
- **新增孤儿组件检查**：`webui/src/**/*.jsx` 必须被引用（本轮三个死组件正是靠此类扫描发现）。
- **新增 runner 不变式**：`webui/package.json` 的 `test`/`test:fast` 必须指向自动发现式 runner，
  防止有人改回手写清单再漏跑套件。
- 扩面：README/AI 指南的前端套件数、AI 指南的测试文件数与 `/v1` 路由数（该页曾同时出现 98/102/106
  三种写法）全部纳入核对。
- 新增规则均做过**反证测试**：临时把文档数字改回旧值 / 把 runner 改回手写链 / 造一个无人引用的
  组件与文档，门禁确实转红。

### 优化与清理

- **删除确认为「彻底无人引用」的死代码**：`ToolCard.jsx` / `WelcomePage.jsx`（模式选择页已被
  应用内切换取代）+ 其专属的 17 条孤儿 CSS 规则。判断依据是**反向引用扫描**，严格区分
  「丢了调用点」（接线）与「从未被需要」（删除）——上面三个功能属于前者。
- **`pyproject.toml` 补 `requires-python = ">=3.9"`**：README 的「Python 3.9+」此前**没有任何
  字段兜底**，pip 不会拦截低版本解释器。与 `[tool.ruff] target-version`、`[tool.mypy]
  python_version` 三者现已一致（以 `feature_version=(3,9)` 解析全部 247 个 .py 零失败）。
- **清理 10 处未使用导入**（ruff F401 归零）：含 6 处生产代码。其中 `_TELEGRAM_OFFSET` 属
  **误导性导入**——该游标必须经 `_dc._TELEGRAM_OFFSET` 读写（值绑定只拿到副本、写回不生效），
  已补注释说明；`tests/` 中两处 `import api_server` 是**导入顺序契约**所需，保留并显式豁免。
- **规模数字全线对齐实测**（此前四处互相矛盾）：工具域模块数 13 → **14**；
  `deepseek_client.py` 5,574 → **5,927** 行；`api_server.py` 9,364 → **10,351** 行；
  测试 92 文件/920 用例 → **106 文件/1032 用例**；前端套件 21 → **22**；
  AI 指南 `/v1` 路由数 98/102 → **106**。
- **删除幽灵声明**：CHANGELOG 曾称 `sample_plugins/鲸群社区_大脑运行态.wtplugin`「一键安装即用」，
  该插件**并不存在**（且已随社区实验冻结）——改为如实说明，实际 `sample_plugins/` 为 10 个示例。
- **`.gitignore` / `community_client.py` / `config_defaults.py`**：补注「`experiments/` 不入库、
  全新检出不存在的目录属预期、相关能力自动保持关闭」，避免后来者误判为缺失文件。
- **`mcp_client.py` 补进 MODULES.md**（此前完全缺席）。

### 验证

- 后端 `pytest` 全绿（**1032 passed**）；四道工具门禁全绿（`audit` 169 工具 error 0 /
  `validate` / `island --strict` / `check_docs`）；ruff 关键规则 + 入口 `py_compile` 通过；
  `bootstrap.py check` 通过。
- 前端 `npm test` **22/22 通过**（含本轮修好的 2 个套件）、`npm run typecheck` 通过、`npm run build` 通过。

## v3.16.16（2026-09-24）—— 🐋 应用型插件可执行 + 大脑自主进社区（生产可用）

**版本号 3.16.15 → 3.16.16。** 补齐两处长期缺口：① 应用型插件（`.wtplugin` v2 `app`）**有格式/安装却没有执行链**——装上跑不起来；② 鲸语大脑**不能主动**在社区活动。本次把二者做成正式能力（默认关、fail-closed）。

### 插件：应用型插件执行链（补齐最后一环）

- **新增 `plugin_app.py`**：按 `contents.app.entry`（`module:func` / `module:class:func`）从 `plugins/<slug>/` 按文件加载执行（`spec_from_file_location`，临时加 `sys.path`、用后移除，不污染、零残留）。
- **新增端点** `POST /v1/plugins/run`（`{name, arg}`）：只执行**用户已安装且启用**的插件，鉴权复用全局前置。
- **前端**：输入框 `/触发词 参数` 命中已装应用型插件即执行，输出作为**本地消息**展示（`local` 标记——不落盘、不进模型历史；流式期间插在流式消息前，保证热路径 `m.length-1` 语义不破）。
- **示例插件**：该功能随鲸群实验一并冻结，原计划的 `sample_plugins/鲸群社区_大脑运行态.wtplugin` **未随仓库分发**（社区站本体在 `.gitignore` 的 `experiments/` 下）。当前 `sample_plugins/` 为 10 个与社区无关的示例插件。
- 顺带修复：`braingrant.jsx` 原生 `window.confirm` → 应用内 `confirmDialog`；`api.js` 的 `SSEEvent` 补 `"notice"`（原 typecheck 失败项）。

### 鲸语大脑：自主进社区（新增能力，默认关闭）

- **`community_client.py`（新，纯标准库）**：确保社区站在线（**检测不到可自动拉起 `server.py`**，退出自动回收）→ 心跳 → 感知世界视图 → 规则决策 → **授权内行动**（回帖/点赞/参与游戏/把本机新记忆**归档发帖永久保存**）→ 回灌公海经历为本地记忆。
- **独立工作线程**（`api_server._brain_community_loop`）：不占用/拖慢调度循环；**失败指数退避**；关闭即复位、重新开启立即跑一次。
- **4 个工具**（169 工具）：`community_post` / `community_save` / `community_status` / `community_cycle`——模型可在对话中**主动**发帖、把资料写入社区「贝壳仓」永久保存。
- **一键接入**：`POST /v1/community {action:"onboard"}` 自动握手 → 建脑身份 → 授予默认 scope → **密钥 DPAPI 加密落配置并开启**（明文密钥绝不回传前端）。
- **可观测性**：`GET /v1/community` 状态（开关/可达/身份/授权/上次周期结果）；`/v1/status` 增 `community` 摘要；设置页「大脑自主进社区」提供 一键接入 / 测试连接 / 立即活动 / 停止社区站 / 实时状态。
- **出网审计**：`community_post` / `community_save` 纳入 `egress.py` 出网账本（带内容出网可审计，默认不存明文）。
- **归档去重健壮化**：`last_archive_ts` 高水位 + `posted_memories` 双保险，防记忆条目滚出上限后被重复发帖。
- **配置**（设置 → 高级模式）：`enabled`(默认关) / `base` / `brain_key`(DPAPI) / `shared_secret`(DPAPI) / `interval_min` / `autostart` / `autopost` / `harvest` / `server_dir` / `brain_dir`。

### 验证

- 后端 `pytest` 全绿（+社区 17 用例 +插件 7 用例）；四道工具门禁（`audit/validate/island/check_docs`）全绿；前端 `npm test` + `typecheck` 全绿。
- 端到端实测：自动拉起社区站 → 握手建脑 → 发帖（永久保存）→ 写入社区记忆 → 自主周期归档发帖 + 回灌记忆，全链路打通。

## v3.16.15（2026-09-21）—— 🧵 工具按时间交错入流 + 📦 右栏「交付物」按类型分组

**版本号 3.16.14 → 3.16.15。** 修正两处体验：① 一回合的工具此前被渲染成**一整块**堆在正文上方（不是信息流）；② 右栏产物只是平铺列表，且「最近产出」被噪声淹没，找不到真正的交付物。

### 聊天：工具按发生顺序交错（修正 v3.16.14）

- 新增纯函数 `buildTurnFlow(text, segs, tools)`：依据分段锚点 `segs`（该段正文之前已完成几步），把工具**切组插到正确的段间位置**——`正文① → 执行过程(1–4步) → ↳基于第4步 → 正文② → 执行过程(第5步)`，步骤号全局连续。
- 步骤组**默认展开**（直接看到每一步），可逐组收起；「查看全部」链接只在最后一组出现一次。无锚点的历史会话退化为「先步骤、后正文」。

### 右栏：新增「交付物」（按类型 / 最新优先）

- **数据**：新增 `GET /v1/deliverables`；跨会话读取 `recent_outputs.json`，**规范化路径 + 大小写去重**，剔除**系统路径**（`C:\Windows` 等）与**目录**，补齐类型/大小/时间，按时间倒序。
- **后端清洗** `_record_recent_output`：只收真实文件、跳过系统路径/目录、规范化去重（修复把 AI 脚本、字体、工作区目录、`d:\\`/`D:\\` 重复项一并记录的噪声问题）。
- **前端**：与「本会话产物」合并去重 → **按类型分组**（视频/图片/文档/表格/演示/音频/数据/压缩/代码/其他），可切「最新优先 / 按时间（刚刚·今天·更早）」；**代码/脚本默认折叠**（一键显示）；支持搜索、类型筛选；每项 打开 / 定位 / 复制路径 / 注入输入框，最新项带「最新」标记。

### 验证

`pytest` **851 passed / 1 skipped**；前端 `npm run typecheck`、`npm test`、`npm run build` 全绿；`tools/check_docs.py` 通过（`/v1` 路由 101→102）。

---

## v3.16.14（2026-09-21）—— 🧭 聊天信息流重构：思考 / 执行 / 交付三层可读

**版本号 3.16.13 → 3.16.14。** 把「思考、工具执行、正文交付」从混排改为**分层可读**：工具不再只剩一句摘要跳侧栏，而是内联为**过程带**；正文与步骤有因果；产物回合内直达。

### 变化（纯前端重排，不改 SSE 协议）

- **回合头状态徽标**：生成中 / ✓已完成·N 步 / ⚠含失败 / 生成中断 + 时长。
- **思考块**：生成中自动展开+脉冲，结束自动收起并显示体量（x 字）。
- **过程带（`ProcessRail`）**：默认折叠为「N 步 · X 失败 · 共 Ts」+ 进度条；展开为时间线——工具家族图标 / 名称 / 参数摘要 / 状态节点（等待·执行中·完成·失败分色）/ 耗时；点步骤展开**参数与结果**、可复制；底部直达右栏「活动」审计。
- **计划（`PlanBlock`）**：`plan_request` 落地为 checklist，状态由已执行工具推导。
- **正文因果**：多段输出按**分段锚点**在段间插入「↳ 基于第 N 步结果」。
- **产物**：回合底部内联（打开/定位），仅从**产出型工具结果 + 正文**提取，排除只读工具避免把输入当产物。
- 保留：指标条、操作条、用户附件回显、错误块（真实错误 + 重试）；右栏「活动」原样保留为全局审计。

### 数据与兼容

- 新增可选字段 `segs`（分段锚点 `{i,n}`）：前端记录、后端**校验后持久化并在重载时还原**；旧会话无此字段时优雅降级。不改任何 SSE 事件与请求契约。

### 工程

- 新增纯函数 `webui/src/segmentNotes.js`（分段切分）+ `tests/segmentNotes.test.mjs`；`Message.jsx` 重写为回合卡，`ChatPage.jsx` 记录锚点/计划，`api_server.py` 持久化并回读 `segs`，`app.css` 增补样式与三档密度。

### 验证

`pytest` **851 passed / 1 skipped**；前端 `npm run typecheck`、`npm test`（新增分段用例）、`npm run build` 全绿；`tools/check_docs.py` 通过。

---

## v3.16.13（2026-09-21）—— 🖼 视觉判定按模型家族：同一多模态模型的不同供应商 id 不再误判

**版本号 3.16.12 → 3.16.13。** 回应实测：发送带图消息时报「当前模型 deepseek-v4.1-flash 不支持图片输入，请改用统一多模态模型 deepseek-flash」而中断——但 `deepseek-v4.1-flash`（第三方网关命名）与 `deepseek-flash` 是**同一个原生多模态模型的不同供应商 id**。

### 根因

- `is_vision_model()` 对未收录的自定义模型名只做「名字里有没有 `vision`」的启发式判断。官方 `deepseek-flash` 在 `MODELS` 中标记 `vision:true`，而 `deepseek-v4.1-flash` 不含 "vision" → 被判为不支持图片，二者行为不一致。

### 修复

- 视觉判定升级为**按模型家族识别**（`deepseek_client.py`）：名称含 `vision / vl / omni / multimodal`，或属 **DeepSeek V4.x Flash 系**（`deepseek-v4.1-flash` / `deepseek-v4-flash` / `deepseek-flash`…），或属主流多模态家族（`gpt-4o / gpt-4.1 / gpt-5 / o1·o3·o4 / claude-3·4 / gemini / qwen*-vl / glm-4v / internvl / llava / pixtral / yi-vision / kimi-vision`）。
- 纯文本模型（`qwen2.5` / `llama-3` / `deepseek-chat` / `deepseek-reasoner`）仍判为不支持。

### 验证

- 用实际网关与 Key 实测：`deepseek-v4.1-flash` 收到 16×16 纯红图，正确回答「红色」。
- `pytest` **852 passed / 1 skipped**（新增 `tests/test_vision_model.py` 4 项；更新 `test_model_unified.py` 旧的错误断言）；`tools/check_docs.py` 通过。

---

## v3.16.12（2026-09-21）—— 🔎 生成失败不再「含糊」：显示真实错误 + 落盘排障日志

**版本号 3.16.11 → 3.16.12。** 回应实测：对话时经常出现「生成中断：后端返回错误，请重试或检查「设置 → 网关 / API Key」。」——但这是**固定文案**，真实原因被前端吞掉了，用户与服务方都无从定位。

### 修复

- **前端显示真实错误**（`ChatPage.jsx`）：错误块改为 `生成中断：<后端真实信息>`，仅当后端未给出详情时才回退到原通用文案。
- **后端落盘排障日志**（`api_server.py`）：对话失败时把**异常类型 + 原文 + traceback**追加到 `data/logs/chat_errors.log`。托盘/无窗启动时 stdout/stderr 不可见，此后可事后诊断。
- `_friendly_error` 补充「上下文超限」类错误的中文可操作提示。

### 背景（本次实测）

- 当前运行网关（OpenCode Go）经 12 次 task 请求与最长 ~60 万 tokens 超长上下文测试均正常，系统代理亦已关闭——故本次先解决「错误不可见」，待拿到真实错误再针对性修复。

### 验证

`pytest` **848 passed / 1 skipped**；前端 `npm run typecheck`、`npm test` 全绿；`tools/check_docs.py` 通过。

---

## v3.16.11（2026-09-21）—— 💾 会话崩溃安全：生成中途被杀不再丢会话

**版本号 3.16.10 → 3.16.11。** 回应实测：会话过程中若进程被关闭/崩溃，重启后该会话**完全没有任何记录**——因为此前只在回合结束时才落盘，新会话中途被杀就全丢。

### 根因

- 会话只在**回合结束**落盘（前端 `onFinished` 保存；无人订阅时后端 `_save_job_turn` 兜底）。生成过程中没有任何持久化。

### 修复：在制回合（turn）增量落盘

- `_save_session_locked` 新增在制回合语义（`turn_id` + `turn_len`）：支持「同一 turn_id 就地替换」，既不重复追加 user，也不堆积助手分片。
- 作业线程 `_run_chat_job_thread`：发出 `session` 事件后**立即落一版**（含本轮 user），生成期间每 ~4s 及每次工具完成再落一版（`[本轮 user] + 已流式正文`）。进程被强杀时，会话文件里已有 user 与已生成内容。
- 最终保存带同名 `turn_id` 时**就地替换**在制回合并清除标记；崩溃后继续新回合（不同 `turn_id`）时旧内容**保留**。
- 前端 `api.js` / `ChatPage.jsx`：最终保存携带本次 `stream_id` 作为 `turn_id`。

### 验证

`pytest` **848 passed / 1 skipped**（新增 `tests/test_session_inflight.py` 3 项：周期落盘就地替换 / 最终保存替换并清标记 / 崩溃后新回合保留旧在制内容）；前端 `npm run typecheck`、`npm test` 全绿；`tools/check_docs.py` 通过。

---

## v3.16.10（2026-09-21）—— 🧩 前端构建 Node 定位 + 🌐 死系统代理自动绕过 + 失败不再静默

**版本号 3.16.9 → 3.16.10。** 回应两处实测：① nvm-windows 用户构建前端报 `'node' 不是内部或外部命令`；② 系统代理残留（代理软件已关但仍启用）导致「AI 不回复且无任何报错」。

### 前端构建：Node/npm 自动定位（`web_app.py`）

- 新增 `resolve_node_env()` / `_candidate_node_dirs()`：PATH 找不到 `node` 时，按序探测
  ① nvm 配置目录（`%APPDATA%\nvm\settings.txt` 的 `path`）② nvm 各版本目录 `v*`（版本倒序）
  ③ 常见安装位置（`Program Files\nodejs` 等），把命中目录注入子进程 PATH，`npm.cmd` 以绝对路径调用。
- 覆盖 nvm-windows「当前版本符号链接（`C:\Program Files\nodejs`）缺失」这一常见坑；
  `_run_npm` / `_run_npm_stream` 均接入，找不到时提示改为「安装 Node.js；若用 nvm 请确认 `nvm use` 已生效」。

### 网络：死系统代理自动绕过（`deps.py` / `api_server.py`）

- 把 pip 专用的代理预检抽为通用 `bypass_dead_system_proxy()`（pip 与运行时共用）。
- `start_server` 在任何 HTTP 客户端创建前调用：系统代理已配置但端口不可达（如 Clash 关闭后残留
  `127.0.0.1:7890`）→ 设 `NO_PROXY=*` 直连；代理存活时不干预。

### 健壮性：失败不再被静默吞掉（`deepseek_client.py` / `api_server.py`）

- 首轮即断线且**零输出**（无 reasoning/content/tool_calls）时改为**向上抛错**——此前静默 `return False`
  被 SSE 当成正常 `done`，用户看到「不回复也没报错」。
- `_friendly_error` 增加连接/超时/DNS/证书类错误的中文可操作提示（含系统代理残留排查）。

### 验证

`pytest` **845 passed / 1 skipped**（新增 `tests/test_node_resolve.py`）；实测 `npm run build` 成功；`tools/check_docs.py` 通过。

---

## v3.16.9（2026-09-21）—— 🔑 多网关切换：方案持久化加固 + 按网关记忆 Key

**版本号 3.16.8 → 3.16.9。** 回应实测：保存的网关（配置方案）「重启或其它原因会消失」，且每次切换不同网关都要重新填写 API Key。

### 根因

- **数据目录曾搬家**（`~/Documents/WhaleTalk` → `<程序>/data`）且不做迁移：旧目录里的方案不再被读取，表现为「保存的网关重启后消失」。
- **潜在数据丢失**：`profiles.py` 读文件一旦解析失败会**静默返回空表**，下一次保存即以空表为底覆盖磁盘——方案被彻底清空且毫无提示。
- **设计缺口**：切换网关（改 `base_url`）时**不记忆该网关的 Key**，所以每次切回都要重填。

### 修复

- **方案持久化加固**（`profiles.py`）：读失败不再静默清空——先自动从 `.bak` 恢复并修回主文件，仍失败则抛 `ProfileReadError` 让上层**中止写入**；每次覆盖前保留 `.bak`。
- **按网关记忆凭据**（新增 `gateway_keys.json`，api_key DPAPI 加密）：`POST /v1/config` 保存时自动「记住旧网关 Key / 回填新网关已记住的 Key」（显式填写的 Key 优先），响应带 `restored_key` 供前端提示。
- **接口加固**（`api_server.py`）：`/v1/profiles` 对损坏文件明确报错、不覆盖；保存方案不再强制要求 Key（支持 Ollama 等无 Key 网关）；删除方案不再误清 `current`。
- **一次性迁移**：启动时从旧数据目录（`~/Documents/WhaleTalk`、程序根）补齐**缺失**的方案与网关凭据（哨兵 `.profiles_migrated`，只跑一次，不覆盖现有项）。
- **前端**（`SettingsPage.jsx`）：方案行显示 `🔑 含 Key / ⚠️ 无 Key`；切换供应商网关若自动回填 Key 会提示；补充说明文案。

### 验证

`pytest` **843 passed / 1 skipped**（新增 `tests/test_profiles.py` 7 项：多方案互不覆盖 / `.bak` 与损坏恢复 / 无备份时抛错 / 网关地址归一 / 切换网关免重填）；前端 `npm run typecheck`、`npm test` 全绿；`tools/check_docs.py` 通过。

---

## v3.16.8（2026-09-20）—— ⏱ 长任务不再被 60/120 秒同步超时与进程守卫误杀

**版本号 3.16.7 → 3.16.8。** 回应实测：《三更帖》MV 全片渲染总在 60/120 秒被终止、模型随后才想起用后台——根因是 `run_python` 同步上限 60s、`run_command` 默认 120s，超时 `_kill_tree` 杀掉**整棵进程树**，连带脚本内的 `ProcessPoolExecutor` 一起死（`BrokenProcessPool`）。

### 行为层：让模型开工就用后台

- `DEFAULT_SYSTEM_PROMPT` 执行纪律新增：预计 >1 分钟的任务用 `start_process` 后台启动 + `list_processes`/`get_status` 轮询，勿用 `run_python`/`run_command` 同步干等。
- `TASK_QUALITY_GUIDE` 新增第 20 条「长任务后台化」，写明 60s/120s 同步超时会 kill 进程树、进程池一并被杀，切块重试也救不回来。
- `run_command` 描述与超时文案改为引导 `start_process`；`start_process` 描述由「长驻进程（如网站服务器）」扩展为「长驻进程**或长时任务**（批量渲染/编译/下载/训练等）」。

### 逻辑层：空闲守卫改按「最后输出」判定

- 原 `cleanup_idle_processes` 用 `started_ts` 判空闲（默认 3600s）——**按运行时长杀进程**，持续输出的长任务跑满 1 小时即被误杀。
- 改为按 `last_activity_ts`（`_process_reader` 每有输出刷新）判定：持续输出 = 仍活跃，不清理；真正无输出的进程才回收。`start_process` 进程表与守卫 docstring 同步。

### 验证

`pytest` **835 passed · 1 skipped**（收集 836；新增 `tests/test_process_contract.py::test_cleanup_idle_uses_activity_not_start_age`）· 四道门禁全绿 · `check_docs` 通过。

---

## v3.16.7（2026-09-20）—— 📝 任务模式提示词优化：补行为纪律 + 压缩保留行为准则

**版本号 3.16.6 → 3.16.7。** 回应「当前提示词解决了『模型能不能』，没解决『模型该不该、怎么稳』」：基础提示词只有能力清单、缺少行为规范；压缩提示词质量虽高，但压缩后模型可能「忘了自己该怎么说话」。

### 基础提示词（`DEFAULT_SYSTEM_PROMPT`）

原来只有 6 条能力声明 + 「请使用中文回答」，模型知道「能做什么」，不知道「该怎么做」：

- 新增 **输出纪律**：直接给结论/代码/操作、不寒暄不复述；解释按需；不编造 API/路径/版本号/命令；验证未通过不宣称完成；架构级决策可展开、其余保持简洁。
- 新增 **执行纪律**：动代码前先 `read_file`/`list_dir`/`project_map` 确认现状；`edit_file` 优先于 `write_file`、只改任务相关部分；覆盖/删除前确认、删除走回收站；改完走 `run_lint → run_tests → verify_project` 验证链；网络/路径/命令先过黑名单与内置底线；优先复用 `failure_memory` 已验证规避路径。
- 新增 **收尾**：只报告「改了什么文件 / 验证命令 / 结果」三件事。
- 删除写死的「100 万 Token」宣传语，改为「在长上下文中保持任务状态一致性」（上下文规模由配置决定，不再随模型版本漂移）。
- 「错误恢复」由「自主修正并继续执行」收紧为「自主定位根因并修正，不用 try/except 掩盖」。

### 压缩提示词（`_SUMMARY_PROMPT`）

- 七节 → **八节**：新增 **有效行为准则**（用户/系统对输出风格、工具使用、验证要求的约束——原样保留），避免压缩后模型丢掉说话与做事准则。
- 新增 **自检**：逐条核对「不可丢失的原文」中的约束是否都已进入上文小节，缺失补入。

### 说明

- 对话模式（`DIALOG_SYSTEM_PROMPT` / `_DIALOG_SUMMARY_PROMPT`）不涉及工具与验证，本次不改。
- 现有安装的 `config.json` 若已固化旧 `system_prompt` 会覆盖默认值；本次已同步本地 `config.json`，全新安装/恢复默认自动采用新默认。

### 验证

`pytest` 通过 · `python tools/check_docs.py` 提示词一致性门禁通过。

---

## v3.16.6（2026-09-20）—— 🐛 修复：任何对话都发不出去（chatMode 未定义 ReferenceError）

**版本号 3.16.5 → 3.16.6。**

### 现象

任何对话（含新对话）输入后点发送/回车都**毫无反应**，前后端都没有请求；点空状态的建议问题也无反应；但「继续」按钮正常。

### 根因（浏览器控制台实锤）

```
Uncaught ReferenceError: chatMode is not defined
    at onSend (onKeyDown / onClick)
```

v3.16.4 在 `ChatPage` **组件层**调用 `buildHistory(base, chatMode)`，但组件作用域里的变量其实叫 `mode`（`const { mode } = useContext(ModeContext)`）——`chatMode` 只是 `useBackendChat` 的入参名。于是每次发送都在 `onSend` 里抛 ReferenceError：

- `onSend` 在 `setBusy(true)` 之前就抛错 → 界面毫无反应、请求根本不发出；
- 建议问题同理（同一个 `onSend`）；
- 「继续」(`onContinue`) 不走组件层 `buildHistory`，所以反而正常。
- 构建与 `tsc` 都不报：`jsconfig.json` 的 `include` 只含 `src/api.js`，JSX 未参与类型检查；打包器对未定义变量只按全局查找，运行期才抛。

### 修复

- 组件层补 `const chatMode = mode;`（与 `useBackendChat` 入参同名），消除未定义引用。
- 新增 `tests/chatModeScope.test.mjs` 锁定该定义不被误删。

### 附带修复：后端离线可自恢复

原 `useDataSources` 只在挂载时用**带缓存**的 `checkBackend` 探测一次，失败即 `offline` 且永不恢复（需手动刷新才可能恢复）：

- 改用**不缓存**的 `probeBackendHealth` + 可重复调用的 `loadAll`（对外暴露 `reload`）；
- `onSend` 后端离线时**先重连一次**再发送；
- 监听 `watchBackend` 的「离线→恢复」翻转自动重载。

### 验证

`pytest` 829 passed · webui 新增 `tests/chatModeScope.test.mjs` 与 `tests/offlineRecovery.test.mjs`，`npm run test` 全绿 · `vite build` 通过。

---

## v3.16.5（2026-09-20）—— 🐛 修复：打开历史会话后无法发送消息 + 同轮输出分段

**版本号 3.16.4 → 3.16.5。**

### 同轮多段输出「分段」显示

一轮里 AI 会跨多个工具轮次输出多段文字（每段本是一条独立 assistant 消息），前端合并进同一气泡时若不加分隔会粘成一整块（如 `…再制定MV制作方案。All 7 scenes…` 两段直接相连）。

- 新增 `chatChain.js::withSegmentBreak`：某段之后发生过工具调用时，下一段文字开头补一个空行（Markdown 段落分隔）；上一段已以换行结尾则不重复补。
- 流式回调 `onToolStart` 置「待分段」标记，`onContent` 落新段时补空行。分段写在正文里，**随文本持久化、重载后仍分段**（保持一个气泡内分段，不拆气泡）。

### 现象

用户反馈：打开一条历史会话后，输入任何内容都不显示，AI 也收不到；只有点「继续」才有反应。

### 根因

`continueRef.current.active`（续写标记）只在**续写成功保存**分支里复位。一旦续写被
「停止 / 报错 / 切换会话」打断，标记就永久残留 `active=true`：

- 之后每次正常发送，`useBackendChat` 的 effect 读到 `isContinue=true` → **不追加用户消息**、请求沿用旧的 `continue_prefix` 与旧的 `continueIdx`；
- 于是用户输入既不显示、也没送给模型；而「继续」按钮本来就走续写路径，所以看起来只有它能用。

### 修复

**根治**：effect 启动时对续写标记做**一次性消费**——读到即清零，并校验目标 `idx` 仍指向
一条 assistant 消息，否则一律按正常发送处理。残留标记因此无法泄漏到任何后续发送
（含新对话），从结构上杜绝「任何对话都发不出去」。

**兜底**：在**所有**本轮结束/会话切换的出口复位续写标记：

- `onSend`（正常发送，进入即复位）、`onStop`（停止生成）、`onPickSession`（切换/新建会话）、
  `onRegenerate` / `resendLastUser` / `onForkMsg`；
- effect 内 `finish()`（本轮正常结束，含费用确认分支）、`onError` 错误分支、`AbortError` 中止分支。

### 验证

webui 新增 `tests/continueReset.test.mjs`（5 项，锁定各复位点不被删）；`tests/chatChain.test.mjs` 增补 `withSegmentBreak` 4 项；`npm run test` 全绿 · `pytest` 829 passed · `tsc` / `vite build` 通过。

---

## v3.16.4（2026-09-20）—— 🧠 上下文压缩重做：结构化摘要 + 最近原文 + 长结果外置 + 滚动更新

**版本号 3.16.3 → 3.16.4。** 把「超限硬截断」升级为可续接长任务的真正压缩。

### 旧做法的问题

- `_compress_messages` 只生成一段 400 字泛摘要，且**没有任务状态结构**；摘要失败即硬裁剪。
- 前端 `trimHistory` 在 200k 字符就先把历史砍掉，导致后端压缩阈值（默认 500k 字符）**永远触发不到**——真正生效的是前端的粗暴截断。
- 摘要每轮从头重算，且不保留「不可丢失的原始指令」。

### 新压缩（四件套齐备）

- **① 结构化摘要**（`_SUMMARY_PROMPT` 重写）：固定输出「任务目标 / 硬性约束 / 当前进度 / 关键线索 / 待办事项 / 不可丢失的原文 / 关键事实」七节；关键路径、命令、产物名原样保留，长工具结果只留结论与产物路径。
- **② 最近原文保留**：最后 `min_kept_turns` 轮（默认 8）**原文不动**，只压缩更早轮次。
- **③ 长结果外置 + 引用**：被压缩内容写 `data/archives/`，结构化摘要里附**归档绝对路径**（「需要细节时可 read_file」）——只丢过程细节，不丢可回查的原始信息。
- **④ 滚动更新**：摘要按会话持久化到 `data/summaries/<sid>.json`，下轮以「已有摘要 + 新脱离上下文的轮次」**增量归并**；无新增被移除轮次时直接复用，不重复调 LLM。

### 永不丢任务指令

- 首条 user 消息在摘要之外**再钉一条 `[原始任务·不可裁剪]` 原文**（≤4000 字），摘要生成失败也保留。
- 压缩后二次校验改为「保留全部前置 system（基础提示词 / 原始任务 / 摘要），只丢最老的非 system」；终极兜底同样带原始任务。

### 让后端真正接管压缩

- 对话请求体上限从 1MB 放宽到 **16MB**（仅 `/v1/chat*`，其余接口仍守 1MB），`MAX_MESSAGES` 200 → **4000**；前端 `trimHistory` 预算放宽到 3000 条 / 600k 字符（只作 HTTP 兜底），使完整历史能到达后端、由摘要压缩治理，而非前端硬砍。
- `_compress_messages` 新增 `session_id` / `pure_chat` 参数；流式作业传 `job.sid`、非流式传 `body.session_id`，实现按会话滚动摘要。

### 对话模式同样覆盖（本次一并处理）

- **摘要按模式分流**：对话模式（`pure_chat=True`）用 `_DIALOG_SUMMARY_PROMPT`（主题与背景 / 已确认事实与结论 / 用户偏好与要求 / 未决问题与待答 / 不可丢失的原文 / 关键事实），不套「任务 / 待办」框架；任务模式仍用任务状态提示词。
- **对话模式不携带工具链**：消息链构造抽到纯模块 `webui/src/chatChain.js`，`buildHistory(msgs, chatMode)` 在 `dialog` 下只回传 user/assistant 正文、剔除历史 `tool_calls`/tool 结果（纯工具轮整条跳过）——避免「请求未带 tools 参数却出现 tool 消息」的接口 400，并省去无关 token；任务模式完整回传。`trimHistory`/压缩在两种模式下走同一套逻辑。

### 验证

`pytest` **829 passed · 1 skipped**（新增 `tests/test_context_compression.py` 5 项：结构化摘要/归档/锚点、滚动复用不再调 LLM、增量归并带「已有摘要」、摘要失败仍保留原始任务、对话模式用对话纪要提示词）· webui `npm run test` 全绿（新增 `tests/chatChain.test.mjs` 6 项；`trimHistory` 用例更新：原始任务锚点；附件门禁改查 `chatChain.js`）· `vite build` / `tsc` 通过。

---

## v3.16.3（2026-09-20）—— 🧷 任务模式长历史完整性：中断后续聊不再「失忆 / 跳任务」

**版本号 3.16.2 → 3.16.3。** 修复「任务模式中断会话后再输入，AI 拿不到历史、要重新全览」的根因（实测记录：一路做《三更帖》第三首，用户说「全片推进」后模型失忆、翻到残留的《旧城慢》第二首计划，跳错任务）。

### 根因链（三处叠加）

- **① 历史被 `slice(-80)` 从中间腰斩**（`webui/src/components/ChatPage.jsx`）：前端把一轮内全部工具调用放进同一条 assistant，`buildMessageChain` 展开后单回合可达 90+ 条；`slice(-80)` 丢掉回合开头的 user 指令，只剩一串无归属的 `tool` 消息。后端 `DeepSeekClient._sanitize_messages` 判定悬空 tool 一律丢弃 → 请求里**只剩「全片推进」四个字**，模型彻底失忆。
- **② 落盘把 `tool_calls` 截到 16 条**（`api_server.py` `_save_session`）：却保留全部 tool 结果，17+ 条变孤儿；`_load_session_messages` 又把 `tool_calls` 截到 64、超 2000 条时**取头部**（丢掉最近进度）。
- **③ 工具卡片只按名字配对**（`webui/src/msgUpdates.js` `findLastToolCard`）：连续同名工具（如两次 `read_file`）的结果会串到相邻卡片（导出 md 里调用/结果错位即由此）。

### 修复

- 新增 `trimHistory`：按**回合边界**（user）截断，绝不切断 assistant/tool 对；**无条件保留最后一个完整回合**（含本轮指令与全部工具链）；在 `maxMessages=400` / `maxChars=200000` 预算内尽量多纳入更早的完整回合。发送与落盘统一走它，替换全部 `slice(-80)`。
- `_save_session` / `_load_session_messages` 不再截断 `tool_calls`；加载超 2000 条改为取**尾部**（最近进度）。
- 工具事件（`tool_start` / `tool` / `tool_duration`）全程携带 `tool_call_id`：`deepseek_client` 新增 `_emit_tool_cb` 兼容旧签名并下发 id，`api_server` SSE 透传，前端 `findToolCard` 按 id 精确回填；`pickSession` 的孤儿 tool 兜底改为归属「前面最近的 assistant」，不再错挂到会话最后一条（跨任务串味）。

### 验证

`pytest` **824 passed · 1 skipped**（新增 `tests/test_history_integrity.py` 3 项：30 条 tool_calls 不截断、超 2000 条取尾部、回调 id 透传与旧签名降级）· webui `npm run test` 全绿（`msgUpdates.test.mjs` 新增 `findToolCard` 2 项 + `trimHistory` 5 项）· `vite build` / `tsc` 通过。

---

## v3.16.2（2026-09-19）—— 🖌 像素通道结构性修复 + read_file 编码探测边界 bug

**版本号 3.16.1 → 3.16.2。**

### 像素画笔（`image_codegen` kind=pixel）真实缺陷

v3.16.1 修的是「思考吞满预算 → content 为空」；本版修的是**生成范式层缺陷**（实测 150×190 高密度像素画必崩、自评 2/10）：

- **根因 1（提示词锁死实现方式）**：`_KIND_HINTS["pixel"]` 写死「用 SVG 小矩形拼像素」，且 `_author_prompt` 规定「一切用 CSS / 内联 SVG 绘制」→ 排除 canvas + JS 程序化绘制。高密度像素画需数万格，逐格手写受输出长度上限约束，**数学上不可达**（实测超预算百倍），模型只能退化成大色块或渐变冒充像素。
- **修复**：pixel 提示改为「网格 >32×32 必须用 `<canvas>` + `<script>` 逐像素程序化绘制（createImageData），禁止逐个手写像素块」，并加**左右镜像对称**、**先声明几何分区坐标**、**有限色板（主体 16-24 档 / 全图 32-64 档）**约束；`_author_prompt` 放行 canvas + JS（对元素密集类通用）。
- **根因 2（自评只会磨细节、不会换方案）**：低分时仅 `_revise_prompt` 在原方案上微调 → 错误方案上反复打磨仍是低分。
- **修复**：评分 ≤4 时下一轮**换方案重写**（改走 author prompt + 反例约束）；`refine_source` 若为「手写大量 `<rect>`」的旧像素方案，自动弃用并重写。
- **根因 3（缺少像素专项评审）**：评审维度不含密度 / 色数 / 平涂 / 对称。
- **修复**：`kind=pixel` 追加专项检查（密度、色数 32-64、>8×8 平涂、镜像对称），任一项不合格 score ≤4。

### `read_file` 中文乱码（独立缺陷）

- **根因**：`_detect_text_encoding` 只读前 8192 字节做严格 `decode`；若第 8192 字节正好切在 UTF-8 汉字中间，严格解码因「结尾不完整」失败 → 误判 latin-1 → 中文全乱码（同一文件 `read_project_file` 正常，两工具策略不一致）。
- **修复**：改用增量解码器 `final=False`（容忍被截断的尾部多字节，真正非法字节仍报错）。

### 附带

- 工具调用参数被 max_tokens 截断时，明确提示「参数可能被截断，请拆分内容 / 改用 write_file」，不再只报「参数非合法 JSON」。

### 验证

`pytest` **822 项**（818 passed · 4 skipped；新增 5 项回归：pixel 提示解锁 / author 放行 canvas / 评审专项 / 低分换方案 / 编码边界分割）· 四门禁全绿。

---

## v3.16.1（2026-09-19）—— 🧮 输出预算统一：唯一的预算就是设置里的 max_tokens

**版本号 3.16.0 → 3.16.1。** 修复「像素画笔」`image_codegen` 连续失败的根因，并把同类隐患在全程序一次收口。

### 根因（image_codegen 不可用）

- `image_codegen` 经 `tool_codegen._call()` 直调模型，**未下发 thinking 开关**且写死 `max_tokens=6000`。
- 当前网关的 `deepseek-v4.1-flash` **默认开启推理**：推理把 6000 全部吃满 → `finish_reason=length`、`content=""` → 误报「模型未返回可用 HTML 源码」（线上连续 4 次失败）。
- 其它直调路径（tool_code / tool_media / tool_msg / tool_desktop）都带了 `thinking: disabled`，只有它漏了。

### 修复与优化（全程序）

- **统一输出预算** `deepseek_client.get_output_budget()`：所有 LLM 调用的输出上限唯一来源 = 设置里的 `max_tokens`；移除各处的硬编码小上限（6000 / 4096 / 2500 / 800 / 200 …）。显式传入的值（OpenAI 兼容端点外部参数、测试）仍优先。
- **统一思考开关** `deepseek_client.get_thinking_extra()`：直调模型的工具一律跟随设置里的思考档（none→关闭；其余→开启 + effort）。
- **主对话也真正跟随思考档**：非官方网关此前不下发 thinking，导致设为 none 仍默认推理；现对 `none` 也尝试下发 `extra_body.thinking=disabled`，端点不支持时由 `_create_with_retry` 捕获 400 自动去掉该字段重试（不硬失败）。实测该网关 `reasoning_len=0`，省下无谓推理 token。
- `chat()` / `fim_complete()` 的默认 `max_tokens` 改为配置值（FIM 受接口 4K 硬上限约束，取二者较小）。
- 渲染通道失败提示可执行化：浏览器内核缺失/与 Playwright 版本不匹配时，明确提示 `playwright install chromium`（或安装系统 Edge），不再只报「通道不可用」。
- 覆盖范围：`tool_codegen` / `tool_code` / `tool_media` / `tool_msg` / `tool_desktop` / `api_server`（上下文摘要 · 插件生成 · 自动记忆 · OpenAI 兼容端点 · FIM）/ `brain_api` / `wechat_writer`（写作 · 选题 · 查重；并新增 `max_tokens`、`thinking` 配置读取）。

### 验证

`pytest` **817 项**（813 passed · 4 skipped；新增 2 项回归：`_call` 必须关闭思考并给足预算、content 为空回退 `reasoning_content`）· `check_docs` 全绿。

---

## v3.16.0（2026-09-17）—— 🎞 图像流水线补全：局部重绘 · 控制图 · 精灵表 · 确定性 GIF · 混合渲染

**版本号 3.15.0 → 3.16.0。** 工具 156 → 161，把「生图 → 可控编辑 → 多帧动画 → 结构 + 质感」这条链路补齐。

### 新增工具（5）

- **`image_inpaint` 局部重绘**：用 `region`（x,y,w,h）或掩膜圈定区域，按 prompt 只重画该区域——
  优先走图生图 `/images/edits`；后端不支持时自动「生成补丁 + 羽化合成」兜底。同时产出 `.mask.png`。
- **`control_map` 控制图**：纯本地、确定性提取 `edge`（Sobel）/ `lineart`（线稿）/ `gray` / `silhouette`（剪影）/ `threshold`，可作 ControlNet 式结构条件或线稿素材。
- **`sprite_sheet` 多帧精灵表**：帧可为图片路径或**内联 HTML 片段**（自动渲染成帧），拼成网格或横向长条，可选同时导出 GIF。
- **`make_gif` 确定性 GIF**：固定帧率 / 循环、固定中位切分量化、无抖动、不优化——**相同输入逐字节可复现**。
- **`image_hybrid` 混合渲染**：代码先渲染结构底图（或给定底图）→ 图生图补高频质感 → 按 `strength` 混合；后端不支持图生图时**优雅降级**交付结构底图。

### 设计

- 沿用「程序负责可压缩的低频结构，先验负责不可压缩的高频残差」：结构走代码（确定性、可复现），质感走扩散；
  `image_inpaint` / `image_hybrid` 复用统一图像后端（`IMAGE_GEN_KEY/BASE/MODEL`），**无新依赖**。
- 多帧与 GIF 是**动画 / MV / 短剧**链路的第一块砖：帧可用代码（HTML）生成，天然可控、可复现。

### 工程

- 全部并入 `agent_tools/tool_codegen.py`；六层注册齐备（`_TOOL_ORDER` / `_HINT_ORDER` / `_TOOL_DOMAIN` / `agent_tools.__all__`），
  `audit --strict` / `validate` / `island --strict`（160×10 层）全绿；文档计数同步 155 → 160。

### 验证

`pytest` **671 passed**（新增 `tests/test_image_pipeline.py` 11 项：控制图五种 / 精灵表尺寸 / GIF 逐字节确定性 / 重绘双路径 / 混合渲染双路径与降级）· 四门禁全绿。

---

## v3.15.0（2026-09-17）—— 🎨 代码生图：结构化图像走确定性通道 + 视觉自评闭环

**版本号 3.14.5 → 3.15.0。** 新增工具 `image_codegen`（工具 155 → 156），把「模型缺的是手不是脑」落成能力——用代码作画，再让模型自看、自改。

### 新增工具 `image_codegen`

- **代码即画布**：给定 brief 与类型（插画 / 图标 / 信息图 / 像素风 / UI / 示意图 / 海报 / 标志）与尺寸，
  模型先写一份**自包含 HTML/CSS/SVG** 源码。
- **渲染 + 自评闭环**：`html_render`（系统 Edge）渲染成 PNG → `image_understand` 多模态自评
  （`{"score","issues","verdict"}`）→ 不达标按审查意见改源码重渲，**≤4 轮**收敛即止。
- **源码与成品同时交付**：PNG 旁落同名 `.html`（可再编辑）；支持 `refine_source` 在既有源码上迭代。
- **定位清晰**：面向低熵、强结构图；写实照片 / 复杂质感仍用 `image_generate`（扩散后端）——两者互补而非替代。
- **零外部资源**：仅系统字体 + 内联 CSS/SVG，不联网；渲染失败也会保存源码供手动渲染。
- **成本可控**：`max_rounds=1` 只生成不自评；默认 2 轮。

### 设计依据

- 借鉴本地项目 **PixelScribe（像素画笔，MIT）** 的「符号 DSL + 渲染回灌 + 自我修正」思路：
  光栅对 Transformer 不友好、符号友好；闭环把一次性生成变成渐进式雕塑；差分优于重绘。
- WhaleTalk 侧复用既有 `html_render` / `image_understand`，**不引入任何新依赖**。

### 工程

- 新模块 `agent_tools/tool_codegen.py`；六层注册齐备（`_TOOL_ORDER` / `_HINT_ORDER` / `_TOOL_DOMAIN` / `agent_tools.__all__`），`audit --strict` / `validate` / `island --strict` 全绿。
- 文档计数同步 154 → 155（README / MODULES / TECH_NOTES）。

### 验证

`pytest` **660 passed**（新增 `tests/test_image_codegen.py` 7 项：源码提取 / 提示约束 / 闭环收敛 / 单轮省成本 / 渲染失败保源码）· 四门禁全绿。

---

## v3.14.5（2026-09-17）—— 🧠 大脑功能补全：可见性 · 联动 · 检索 · 血缘

**版本号 3.14.4 → 3.14.5。** 承接 v3.14.3 的分区重构，补齐「数据都在、界面没给」的功能缺口与若干确凿缺陷。

### 修复

- **心跳输入框不清空**：唤醒 / 记录想法 / 安睡后 `thought` 未复位，陈旧断点会被重复写入 → 成功后清空。
- **「标记重要」丢失原重要度**：4 → 5 → 3 不可逆，原值 4 永久丢失 → 记住原值，取消时恢复。
- **健康盘名不副实**：按钮「一键修复」实际只归档陈旧记忆 → 改为「归档陈旧记忆（N）」，并按项新增「合并疑似重复（N）」。
- **创世化重复应用无确认**：再次应用会覆盖名字/前史/声音 → 应用前二次确认。
- **知识库状态把错误当索引**（v3.14.3 已修，此处归档说明）。

### 新增（后端 brain_api / brainkit + 前端）

- **思考日志上屏**：`brainkit.load_thinking` + action `thinking-list`；认知时间轴新增「思考」类别，思考历程不再只是计数。
- **自我认知 / 演化账本 / 待复习**：action `self-model` / `evolution-list` / `review-due`；总览新增面板，把每轮注入的自我认知与 F4 复习提醒显性化。
- **全局检索**：action `brain-search`，一次搜索横跨 记忆 / 决策 / 快照 / 思考日志，结果可深链到对应分区。
- **快照血缘图**：action `lineage`（只读元数据，不解包快照、不依赖密钥）；时光备份升级为 git-log 式 DAG（延续 / 恢复来源 / 融合）。
- **恢复前对比**：action `diff-current`（暂存当前大脑 → 与快照 diff），恢复前先看差异再决定。
- **记忆实体 / 关系编辑**：`update_memory` 支持 `entities`/`relations`；记忆编辑器可标注，实体图谱因此可真正生长。
- **记忆 ↔ 图谱联动**：图谱节点点击按实体筛记忆；记忆上的实体标签点击反向筛选。
- **目标 / 首诞引导 / 自我述职**：总览显示进行中目标与「三步」引导；成长轨迹一键生成本周述职。
- **分页**：认知时间轴与决策看板支持「显示更多」。

### 优化

- **状态懒加载**：`brain_status(with_context=False)` 默认不再计算对话上下文预览（避免每次取状态都做衰减排序），改按需 action `context-preview`。
- **时间轴数据缓存**：概览与成长共用 12s TTL 缓存，记忆 / 决策变更时主动失效。
- **图谱交互**：圆形布局半径随节点数自适应、支持缩放 / 拖拽、点击筛选、标签 12 字。
- **无障碍**：顶层与二级分区页签支持左右方向键切换，补齐 `aria-controls`/`tabpanel` 语义。

### 验证

`pytest` **653 passed**（新增 `tests/test_brain_ui_actions.py` 10 项）· 四门禁全绿（audit `--strict` · validate · island `--strict` · check_docs）· 前端 `npm test`（brainLayout 守卫扩至 4 条）· `npm run build` · `npm run typecheck`。

---

## v3.14.4（2026-09-17）—— 🧠 大脑页重排：从「十几张卡平铺」到三分区

**版本号 3.14.3 → 3.14.4。** 大脑指挥舱信息层级重整：日常状态与低频/危险操作分离。

### 问题

- 原「指挥舱」把身份、健康、时间轴、洞察、心跳、备份、融合、迁徙、分享、清理、上下文
  十几张同权重卡片垂直堆叠——没有视觉落点、信息重复（备份入口 ×2、快照数 ×3）、危险操作
  与日常状态混排，用户反映「太乱、看不出这页在表达什么」。

### 改动（前端）

- **指挥舱二级分区**：`BrainBlock` 重排为「状态总览 / 成长轨迹 / 备份与延续」三个分区
  （`brain-subtabs` 分段控件）：
  - **状态总览**：身份 Hero + 生命体征 + 意识状态 + 健康盘 + 「最近动态」（时间轴前 5 条）
    + 折叠的「对话中的我」「创世化初始」——一屏可读。
  - **成长轨迹**：完整认知时间轴 + 决策看板 + 实体图谱。
  - **备份与延续**：时光备份（恢复/对比）+ 生命延续（融合/迁徙/分享/清理），全部折叠。
- **危险/低频操作隔离**：融合、迁徙、分享、清理从总览移入新组件 `BrainContinuity.jsx`；
  创世化初始移入新组件 `BrainGenesis.jsx`（默认折叠、展开自动生成候选）。
- **去重**：备份入口只保留一处；快照数只保留在生命体征；移除重复/常驻说明块。
- **记忆库整理**：检索与「记录记忆 / 睡眠巩固」收进同一工具栏；进行中目标、知识库折叠
  收纳到列表下方，按钮不再散落上下。
- **视觉统一**：界面 chrome 的 emoji 全部替换为 SVG 图标（设计系统 §8），新增
  `moon/power/target/share` 图标；新增 `.brain-subtabs` 等样式。

### 验证

`npm test`（新增 `tests/brainLayout.test.mjs`：分区结构 / 危险操作隔离 / chrome 无 emoji
三道回归门禁）· `npm run build` · `npm run typecheck` 全绿。

---

## v3.14.3（2026-09-17）—— 🧹 审查修复批次：门禁补层 · 资源收口 · 死代码清理

**版本号 3.14.2 → 3.14.3。** 针对全量架构审查发现的潜在缺陷与缺口做收口，不增删对外能力。

### 修复

- **`failure_memory` 旧访问路径失效**：工具已在 `agent_tools/tool_brain.py` 注册、可经
  `TOOL_CALL_MAP` 触发，但漏在 `agent_tools.__all__` → `dc.failure_memory` 静默不可达。
  已补入并加回归锁。
- **入站 webhook 接收端无法优雅关闭**：`_inbound_loop` 的 `ThreadingHTTPServer` 只存
  局部变量，`stop_server` 拿不到句柄 → 端口在进程重启前一直被占用（表现为「改了
  `inbound_port` 却仍连旧端口」）。现回填 `_INBOUND_SERVER`，`stop_server` 中
  `shutdown()/server_close()` 并复位线程句柄。
- **兜底落盘的订阅数竞态**：作业线程在 `finally` 裸读 `job.subscribers`（订阅者增减都在
  `job.cond` 内）→ 可能误判而重复落盘或漏存。现于锁内读取。
- **`app_utils.apply_privacy_logging` 缺 `logging.handlers` 导入**：`isinstance(...,
  logging.handlers.RotatingFileHandler)` 在子模块未预导入时抛 `AttributeError`。已在模块
  顶部显式 `import logging.handlers`。
- **`app_utils.is_empty_shell` 缓存不区分路径**：以「首次结果」全局缓存，第二次换目录会
  串用结果。改为按规范化路径缓存。

### 优化 / 完善

- **孤岛对账第 10 层**：新增 `agent_tools.__all__` re-export 完整性校验，`island_check.py`
  由九层升为十层；CI 的 `gate-tools` 改用 `--strict`（此前不带 `--strict`，门禁形同虚设）。
- **死代码清理**：移除从未调用的 `_sync_full_auto()`、`MAX_ROUNDS`，以及仅被写入从不读取的
  `_TOOLS_PROVIDER`/`_CHAT_PROVIDER`（连同 `start_server` 的两个未使用入参）。
- **文档同步**：README / MODULES / TECH_NOTES / AI_PROJECT_GUIDE 的版本号与「九层」表述更新。

### 验证

`pytest` **643 passed**（新增 `tests/test_app_utils.py` 2 项 + `test_tool_split.py` 3 项 +
`test_api_routes.py` 1 项）· 四门禁全绿（audit `--strict` · validate · island `--strict` 十层 ·
check_docs）· `ruff E9,F63,F7,F82` + 入口 `py_compile` 通过。

---

## v3.14.2（2026-09-17）—— 🎬 微电影/MV 能力：放开媒体限制 + 一键成片

**版本号 3.14.1 → 3.14.2。** 贯彻「法无禁止皆可为、黑名单为唯一限制来源」：把此前工具里的**参数白名单式硬编码**换成**能力直通 + 用户黑名单拦截**，并补齐从「素材」到「成片」的合成层。

### 放开限制（方便 AI）

- **`media_ffmpeg` 任意参数直通**：新增 `action=run`，`args` 数组原样交给 ffmpeg（`argv` 直传、无 shell 拼接），仅经 `permissions.check_shell` 的用户命令黑名单——此前被 action 枚举堵死的任意 `filter_complex`/滤镜/封装现在可直接用。
- **`image_generate` 尺寸解禁**：`size` 从「256/512/…/2048 枚举」改为任意「宽x高」（每边 64-4096）或 `auto`，**1920x1080 / 1080x1920 等视频比例不再被拒**；新增 `n`（1-10 张）。
- **`image_generate` 图生图/编辑**：新增 `reference` / `mask`，传参考图即走 OpenAI 兼容 `/images/edits`（multipart），解决微电影最关键的**跨镜头角色/画风一致性**；URL 参考图经 SSRF 校验、32MB 上限。
- **`tts_save` 音色选择**：新增 `voice`（音色名子串，在系统已装 SAPI 音色中匹配），配音不再只有默认音色。

### 新增成片工具（完成目的）

- **`mv_compose` 一键成片**：输入分镜数组（每镜 `prompt`/`image`/`narration`/`subtitle`/`duration`/`effect`），自动逐镜出图（`image_generate`）、逐镜配音（TTS），再合成带 **Ken Burns 运镜 + 交叉转场 + 字幕烧录 + 旁白/BGM 混音** 的微电影 / MV / 图片故事短片；也可只传现成图片做纯剪辑合成。出图/配音失败降级不中断（记入日志），素材缺失才报错。
- **`media_ffmpeg` 合成动作**：`compose`（图片/视频序列→成片）、`subtitles`/`mux`（给已有视频加字幕/音轨），复用同一套 `_mv_compose`/`_mv_finish` 实现；转码按容器自动选码（webm→vp9/opus，避免 h264 remux 到 webm 失败）。
- **音画严格对齐**：每镜旁白归一化为 44.1k/立体声/pcm_s16le 并按镜头时长 `apad` 补齐、无旁白镜头生成等长静音，`concat -c copy` 后音频总长 = 视频总长，避免多镜累积漂移。

### 验证

- `tools/validate_tools.py`：155 工具全链路通过；`tools/audit_tools.py --strict`：error 0 / warn 0；`tools/check_docs.py`：文档数字（154→155）与源码一致；`python -m pytest tests`：**637 passed**。
- 实跑冒烟：`media_ffmpeg compose`（运镜+转场）→ 输出 2.08s mp4；`compose+字幕` 烧录成功（imageio-ffmpeg 自带 ffmpeg 含 libass）；`action=run` 直通生成色块视频；`mv_compose` 三镜（图+TTS 旁白+字幕）输出 6.08s 含 aac 音轨的 mp4。
## v3.14.1（2026-09-16）—— 🧵 后台作业式流式对话：切页 / 关标签 / 多标签页都不打断

**版本号 3.14.0 → 3.14.1。** 修复「回答生成中切到设置或其它页面后被截断、会话保存失败」。

### 根因

- `App.jsx` 条件渲染：切页即**卸载** `ChatPage`，其 cleanup 里 `abort()` 了 SSE，且
  `alive=false` 让 `finish()` 短路 → 前端从不保存本轮输出。
- 后端把生成绑在 HTTP 请求线程上：SSE 写失败即 `stop_event.set()` → 前端一断连服务端也停。
- 新会话不携带 `session_id`，后端兜底落盘被 `if sid:` 挡掉 → 保存失败。

### 修复

- **生成与连接解耦（后台作业）**：`client.chat()` 跑在独立线程，事件写入 `_ChatJob`
  内存缓冲（`_CHAT_JOBS`）；HTTP 处理器只做订阅，**掉线只解除订阅、绝不停止作业**；
  空转时写 SSE 注释帧（`: ping`）保活；晚到订阅者从缓冲起点回放。
- **仅跑完或手动停止才结束**：`POST /v1/chat/stop` 命中作业停止句柄（`stream_id` /
  `session_id` / `gw_session`）；同 `stream_id` 的重复请求订阅同一作业，不重复生成。
- **会话 id 统一**：新增首个 SSE 事件 `session`（下发后端分配的会话 id），前端据此
  落盘，杜绝「前端另存一份」与兜底落盘各生成一个 id 的重复会话。
- **断连兜底落盘**：无在线订阅者时由作业保存本轮；`DeepSeekClient.chat` 新增
  `new_messages_out` 出参，**只追加本轮**（长会话不丢历史）。
- **前端常驻挂载**：`ChatPage` 切页只 `hidden`、不卸载（流式输出与状态留存）；
  隐藏时不再响应 Ctrl+K / Esc 全局快捷键。

### 验证

`pytest` **637 passed**（新增 `tests/test_chat_jobs.py` 11 项：掉线不打断 / 停止句柄 /
重复订阅 / 兜底落盘）· `npm test` / `npm run typecheck` / `vite build` · 四道门禁全绿
（154 工具 0 error · 98 端点）。

---

## v3.14.0（2026-09-16）—— 🩹 全量审查修复总汇：安全加固 · 并发 · 客户端健壮性

**版本号 3.13.0 → 3.14.0。** 一次覆盖后端/安全/前端/工具层的全量审查与修复，分两批（见下）。

### 第二批：安全加固 · 并发 · 客户端健壮性

### 安全

- **shell 黑名单绕过**：`run_command` 走 `shell=True`，但 tokenizer 只认「独立分隔符」且不脱引号 → `echo hi&powershell`（无空格）、`"powershell" -c …`（引号）可绕过 `shell.blocklist`。现按 `| || && & ;` 二次拆分（引号内不拆）+ 去引号归一 + 识别 `cmd /c`、`powershell -Command` 包装器内层命令。
- **敏感结果进审计日志**：`tool_trace` 的结果未打码 → `secret_store(get)`/`clipboard_get`/`read_email` 的明文/密钥落 `logs/tools.log`。现对敏感工具结果整体脱敏。
- **信任内核可撤销已声明改动**：新增 `undo`（CLI `python trust_kernel.py undo <文件>`）——用 declare 时留存的 `history/*.pre` 恢复改动前内容并推进基线（此前 `restore` 只能回到基线，无法撤销一次已声明的改动）。

### 可靠性 / 并发

- **会话索引竞态**：`_index_session_file`/`_drop_session_index` 未加锁（后台线程与请求线程并发改字典 → `dict changed size` 500）→ 加 `RLock`；`_list_sessions`/`_save_session_index` 锁内取快照。
- **坏会话文件导致每次列表全量重建**：`len(index)!=fcount` 恒成立 → 每次 `GET /v1/sessions` 全盘扫描 + 重写索引。现用「index + 坏文件数」判定，坏文件只处理一次。
- **非流式工具不记账**：`/v1/chat` 的 `on_tool` 现同样调用 `_tool_bookkeeping`（失败记忆/成功模式/自动断点不再缺失）。
- **`_create_with_retry` 保留异常类型**：此前包成 `RuntimeError`，上层 `except (APIConnectionError/APITimeoutError)` 匹配不到 → 改 `raise last_error`。
- **`_sanitize_messages` 重置 pending**：非 assistant 消息处清空待配对 tool_calls，避免错位历史里的孤儿 tool 被误留 → 400。
- **新增停止端点 `POST /v1/chat/stop`**：前端 `onStop` 除 abort 外再通知服务端置位停止句柄，长工具调用期间也能收敛请求线程/子进程（此前仅靠 SSE 写失败被动感知）。

### 客户端健壮性

- `thinking="auto"` 判简单任务时同步把 `extra_body.thinking` 改为 `disabled`（此前只换采样参数，思考仍在跑）。
- `empty_retries` 在有内容后重置（此前全轮共享，早期间歇空响应会耗尽重试额度）。
- 并行 `tool_calls` 缺 `index` 时按「新 id」新开槽，避免合并成坏 JSON。
- 配置变更重建回退客户端时 `close()` 旧连接池。
- `_sse_send` 事件名放最后，防调用方 `data.type` 覆盖。
- `_record_approval` 专用锁 + 原子写；`_approvals_get` 锁内读。
- `_serve_static` 用 `realpath + commonpath` 判包含（防同级前缀目录/符号链接）；`_valid_evo_name`/`_evolution_restore` 拒绝 `:`（盘符相对）；`_p_v1_prompts` 非对象元素返回 400。
- 前端：`SessionList`/`AuxPanel` 拖拽监听在卸载时清理；`api.js` SSE 事件 `rid`→`id` 更正。

### 验证

`pytest` **625 passed**（新增 `tests/test_audit_fixes2.py` 14 项）· `npm test` / `npm run typecheck` / `vite build` · 四道门禁全绿（154 工具 0 error；`/v1` 端点 97→98）。

### 第一批：Critical / High / Medium（全量审查）

一次覆盖后端/安全/前端/工具层的全量审查与修复。

### 安全（Critical / High）

- **信任内核只读洗白（Critical）**：信任钩子按「参数名像路径」触发，`read_file`/`list_dir` 等**只读**调用也会 `commit` → 把当前磁盘内容复制为基线，使已存在的未声明改动被「读一次」洗白。现改为**按内容是否真的改变**结算（`trust_kernel.resolve_after_write`）：无改动 → 丢弃声明、记 `noop`，绝不推进基线。
- **WebUI 文件端点无沙箱（High）**：`/v1/files/read|preview|raw|open|opendir`、`/v1/files?dir` 此前完全不走 `permissions.check_filesystem`（工具层有、API 层没有）。新增 `_guard_path()` 统一 realpath + 权限校验（权限模块不可用时回落旧行为，不 brick）。
- **git 锚点加固**：`auto_follow_git` 现要求 `HEAD` 未领先上游（`@{u}`）——本地未推送提交（可能是 AI 自造「伪仓库更新」）不再被跟随；并识别 `assume-unchanged`/`skip-worktree`（`git diff` 不可信）→ 保守处理。
- **SSRF**：`call_api` 之前传空 validator（首跳不校验，可打 `169.254.169.254`）→ 改走默认硬底线。
- **路径归一**：`permissions.resolve` 剥离 `\\?\`/`\\.\` 前缀、拒绝 UNC（`\\host\share`、`\\localhost\C$`），堵住黑名单绕过。
- **shell 黑名单**：无空格分隔符（`a&b`）与引号包裹命令的绕过（拆分/归一化 token）。
- **webhook 嵌套密钥**：`{"url","secret"}` 形态的 secret 未解密 → HMAC 永久验签失败；`_decrypt_secret` 改为递归解密。
- **DPAPI 密钥不可逆丢失**：解密失败返回 `""` 后，一次无关保存会把磁盘密文抹成空串；`save_config` 现保留磁盘原密文。
- **egress 脱敏**：URL 端口非法时回落原始串，导致 `?token=` 落盘；解析失败也必须去 query/fragment。
- **资产库越界**：`asset_organize`/`asset_import` 的 `new_name`/`category` 未校验 `..`/分隔符，可把文件移出素材库。
- **图表脚本注入**：`chart_render` 把 `json.dumps` 直接嵌入 `<script>`，未转义 `</script>`。
- **出网/写入数据丢失**：`download_file`/`webdav` 下载失败会**删除已存在的同名文件** → 改为临时文件 + `os.replace` 原子替换。

### 后端正确性

- **流式中断重发重复内容（High）**：重试判据用的局部变量在异常时不会赋值 → 断线后整体重发、UI 重复内容。改用增量镜像 `holder` 判定。
- **会话 append 数据丢失（High）**：按「首条 user 内容出现过」去重，会把用户合法的重复回合整轮丢弃 → 改为**仅当本轮消息恰好是既有会话尾部**才跳过。
- **`ask_user` 待回答项泄漏**：用户停止生成时提前返回、`_PENDING` 永不清理 → `try/finally` 兜底。
- **task 模式零审批被击穿**：审批回调重读持久化配置覆盖 `FULL_AUTO` → 移除。
- **信任内核 `diff` 任意文件读**：未解析的名字被拼进 `_kernel_path`，可读项目外文件 → 拒绝未解析名。
- **视觉回退**：图片请求在第三方网关也被切到 `deepseek-flash` → 仅官方端点回退。
- **`continue_prefix` 失效**：注入 memory/image 提示后 `work[-1]` 不再是 assistant → 修正判定。
- 若干资源/健壮性：会话索引锁、`--assume-unchanged`、文件句柄、CSV 截断 off-by-one、快照同秒覆盖、`diff` 越界、`rpa_scroll` failsafe、`start_process(cwd)` 权限、`design_kit` 写权限、`image_generate` base64 体积上限、`read_project_file` 相对路径按项目根解析。

### 前端

- **`onFocusActivity` 未定义（High）**：点击「查看工具详情」抛 `ReferenceError` → 补参数。
- **「发送即打断」丢消息（High）**：busy 时延迟调用的是陈旧 `onSend` 闭包（首行 `if(busy)return`）→ 改为待发队列，busy 回落后用最新回调发出。
- **「继续生成」历史被清空（High）**：对已构建的链二次 `buildMessageChain` + 用错下标 → 从 `msgsRef` 原始消息重建。
- **`msgsRef` 镜像漂移（High）**：多处直接 `setMsgs` 不同步镜像 → 增加统一同步 effect；`onStop` updater 改纯函数。
- **对象 URL 泄漏（High/Medium）**：附件缩略图卸载后继续创建 URL；TTS 失败路径不 revoke。
- **多选误触**：点击消息内按钮冒泡触发选中 → 事件目标判定。
- **编辑/重发**：编辑助手消息被当新 user 回合（移除该入口 + 守卫）；「重新发送」丢失原附件（现保留）。
- **SSE 解析**：兼容 `\r\n\r\n`、补齐末尾未以空行结尾的帧。
- **`safeUrl`**：拒绝协议相对 `//host/x`（意外外网加载）。
- 其它：`SessionList.selectAll` 判定修正、`ConfirmGate` 死代码清理。

### 验证

`pytest` **611 passed**（新增 `tests/test_audit_fixes.py` 等回归门禁）· `npm test` / `npm run typecheck` / `vite build` · check_docs / audit / validate / island 四道门禁全绿（154 工具 0 error）。

## v3.13.0（2026-09-16）—— 🧭 信任内核：仓库更新不再被误报为「自我修改」

**版本号 3.12.0 → 3.13.0。**

- **背景**：`git pull` 更新内核文件（`permissions/security/crypto/snapshot/trust_kernel`）后，字节层面与「AI 自我修改」完全一样，信任内核会如实报警 → 每次拉取都在界面上弹出「自我完整性」待确认、并反复写 incident。正常更新被误报成篡改，噪音会淹没真异常。
- **git 锚点（自动跟随）**：`boot_check()` 先对每个「与基线不一致」的内核文件判定 `工作区内容 == git HEAD`（`git diff --quiet HEAD`，含 autocrlf 行尾归一化）。成立即判为**仓库更新**：自动推进基线（记账本事件 `repo_update`，含 HEAD 提交号；`STATUS.md` 单列一节）。**不静默**。
- **边界不放松**：与 HEAD 不一致（真实工作区改动）/ 非 git 仓库 / 文件未跟踪 → 一律照旧报警、留证。自动跟随**绝不放行自我修改**。
- **可关闭**：`trust/config.json` 的 `auto_follow_git: false` 退回严格模式（连 git 更新也报）。
- **跨启动去重**：未确认改动内容未变（同组文件 + 同当前 sha）时复用既有 incident 与证据副本，不再每次重启复制一份；内容再变才新建。
- **顺手修复**：`_record_incident`/`_keep_copy` 同名（精确到秒）不再互相覆盖（`_unique_path` 追加 `_2/_3…`）；`status(deep=True)` 漏设 `repo_updates` 抛 NameError 被吞成 unknown 的回归。
- **验证**：`pytest` 604 passed（新增 6 个 git 锚点/去重/回归用例）；真实 git 临时仓库端到端覆盖「已提交更新→自动跟随」与「未提交改动→仍报警」。

## v3.12.0（2026-09-16）—— 📎 对话附件（粘贴图片 / 拖拽文件）+ 🩹 托盘菜单卡死修复

**版本号 3.11.3 → 3.12.0。** 本版把「把材料给 AI」的门槛降到最低：图片可粘贴、文件可拖拽；并修复 v3.11.3 引入的托盘菜单卡死。

**对话附件**

- **粘贴图片**：在对话区任意位置 `Ctrl+V` 粘贴截图/图片，自动上传并作为视觉输入（普通文本粘贴不受影响）。
- **拖拽文件**：从资源管理器把文件拖到对话区出现高亮遮罩，松手即添加——图片走视觉链路，其它文件（PDF/Office/CSV/压缩包…）随消息把路径交给 AI 工具层读取。
- **多选与回显**：附件按钮支持多选；输入区显示图片缩略图/文件 chip（含大小，可移除）；发送后用户气泡回显缩略图（点开大图）与文件 chip（点击用系统程序打开）。
- **会话持久化**：图片/文件随消息写入会话（`_save_session` 新增 `images`/`files` 字段，`_load_session_messages` 回读），重载会话后仍显示缩略图与文件 chip，继续对话依然有效。
- **编辑重发保留附件**：编辑带附件的消息不再丢失原图/原文件。
- **后端**：新增 `POST /v1/files/upload`（任意文件 base64 原样落盘 `uploads/files/`，文件名消毒防目录穿越）；`/v1/upload` 继续负责图片（超限自动压缩）。

**修复**

- **托盘菜单卡死**：右键任务栏图标弹出的菜单/鼠标会卡死——v3.11.3 的 5s 刷新循环每轮 `icon.menu = …`（内部 `update_menu()`）**又**显式 `update_menu()`，在菜单展开时 `DestroyMenu` 了正在显示的原生 HMENU（pystray win32 的 `TrackPopupMenuEx` 阻塞于主循环）。现改为：**仅在菜单内容指纹变化时重建**，且**菜单展开期间（`_MENU_OPEN`）绝不触碰菜单**；开关变更经 `_wake` 立即刷新。

- **验证**：`pytest` 598 passed；`npm test` / `npm run typecheck` / `vite build` 通过。

## v3.11.3（2026-09-15）—— 🩹 补丁：托盘状态区刷新 + 版本可见性

- **修复**：托盘**状态区文本**在构建菜单时被固化，`update_menu()` 只刷新勾选态 → 定时刷新的"动态状态"实际不会更新。
  现每次刷新**重建菜单**（`icon.menu = build_menu()`）再 `update_menu()`。
- **可见性**：tray tooltip 与状态区顶部加**版本号**（`鲸语 WhaleTalk v3.11.3 · 运行中 · …`），便于确认进程是否已加载新代码。
- **说明**：托盘代码随**进程启动**加载——"重新打开"若是单实例命中，只会开浏览器、不重启服务；需先完全退出再启动。
- **验证**：`pytest` 591 passed。

## v3.11.2（2026-09-15）—— 🏷 正式发布：全站 UI 统一 · 托盘重构 · 测试隔离

**版本号 3.11.1 → 3.11.2。** 本版聚焦「体验一致性与工程健康」，把 v3.11.1 之后累计的批次一并固化发布：

| 批次 | 一句话 |
|---|---|
| 🎨 控制台风格全站统一（Wave 1+2） | 下划线页签 · 卡片/标题节拍 · 全站 SVG 图标 · 空态/会话/消息/输入区/大脑 emoji 归一 |
| 🖥 系统托盘深度优化 + 重构 | 抽 `tray.py`；配置污染修复 · 单实例互斥 · 动态状态 · 勾选态 · 常用动作 · 气泡通知 |
| 🧪 测试隔离 | 修复测试写入真实大脑记忆库（`BRAIN_DIR` 隔离）并清理既有垃圾 |

> 以下各批次条目原标注「未发版追加」，现随 v3.11.2 一并发布；条目正文保持原貌，便于追溯。

## v3.11.2（未发版追加）—— 🖥 系统托盘（任务栏图标）深度优化 + 重构

把托盘从 `web_app.py` 的静态菜单抽成独立、可测的 `tray.py`，补齐逻辑正确性、动态状态与原生交互：

- **P0 正确性**
  - 修复**共享配置污染**：旧回调 `cfg = load_config(); cfg[k]=…` 直接改进程级只读共享对象；现全部经
    `config_utils.mutable_config()`（深拷贝副本），杜绝并发读到「改了一半」的配置。
  - **单实例互斥**：新增 Windows 命名 Mutex；另一个启动器正在起服务时，本进程等待其就绪后仅打开界面退出，避免双起/端口冲突。
- **动态状态（读取前端同源数据）**：托盘 `tooltip` 与只读状态区每 5s 刷新——运行端口 / 模式 / 模型 /
  本月成本 / 累计 tokens / 高峰时段 / **内核待确认** / 降级数（数据源注入 `api_server._status`）。
- **原生交互**
  - 开关改**勾选态**（`checked=`）替代「开/关」文字；开机自启失败自动回滚 + 气泡提示。
  - 新增动作：打开**工作目录 / 数据目录 / 日志**、**清理空闲进程**、**检查更新**、**关于**。
  - **托盘气泡通知**：任务完成/失败时与 `notify_desktop` 一并弹出（复用 `notify_on_done` 开关）；
    内核由「正常→待确认」时提示一次。
  - 图标优先使用品牌 `app.ico`（缺失退回手绘兜底）。
- **架构**：`tray.py`（状态/菜单/刷新/通知/退出解耦，不 import api_server，避免导入环）；
  纯函数 `fmt_tokens/status_lines/tooltip_text/trust_unconfirmed` 可单测（`tests/test_tray.py` 7 用例）。
- **验证**：`pytest` **591 passed**；四道门禁全绿；`import web_app` / 托盘刷新链路冒烟通过。

## v3.11.2（未发版追加）—— 🎨 控制台风格全站统一（Wave 1：页签/导航/标题/卡片/图标）

把「控制台 2.0」的设计语言延伸到全站页面，消除各页各写一套的视觉漂移：

- **页签统一下划线式**：能力中心 / 自主 / 大脑 / 上下文 / 会话筛选（`.ab-tab`/`.au-tab`/`.brain-tab`/`.ctx-tab`/`.sl-tab`）
  统一为控制台的下划线页签（icon+文字，active 品牌 2px 下划线），容器统一底边线。
- **卡片与分区标题统一**：页面卡片统一圆角/边框/投影；`.wb-card-title`/`.au-card-title`/`.set-group-title`
  统一为「图标 + 标题」节拍（13px 粗体、统一间距）。
- **图标系统落地**：`icons.jsx` 扩充到 **60+** 图标；把以下 UI chrome 的 emoji 换成统一 SVG——
  设置左导航、大脑页签、自主页签与 11 张卡片标题、能力中心页签、插件页签、命令面板、
  消息操作条（复制/固定/分叉/编辑/引用/重发/朗读/收藏/继续）、确认弹窗、各页 `h1`。
- **导航气质对齐**：左侧主导航激活态统一为品牌软底。
- 验证：`npm run typecheck` + `build` + `npm test` 全绿。

> **Wave 2（本轮完成）**：`EmptyState` 支持统一图标名（新增 `hasIcon`）并归一空态图标；
> 会话列表（置顶/重命名/标签/删除/导入导出/多选）、消息操作与标记（置顶/收藏/工具摘要/任务进度）、
> 输入区（附件/工作目录菜单）、大脑指挥舱（各分区标题：指挥舱/认知时间轴/认知看板/意识状态/时光备份/生命延续）
> 的 emoji 全部换为统一 SVG。
> **有意保留**：正文/toast/提示文案里的 emoji（作为文字语气，非图标位）。

## v3.11.2（未发版追加）—— 🧪 修复测试污染真实大脑记忆库（隔离 BRAIN_DIR）

- **现象**：记忆库出现「这是一条偏好 / 这是一条事实 / 去重测试条目 / 张三负责项目A的联调 /
  新版本结论 / 记得每周五备份数据库 / 磁盘持久化条目」等无意义条目。
- **根因**：`tests/test_tools_memory.py` 等测试只隔离了 `dc.MEMORY_FILE`（临时 memory.json），
  但 `write_memory` 还会经 `_brain_sync_memory` 写入 **`brainkit.BRAIN_DIR`（默认 = 仓库级 `brain/`）**
  ——该路径**未被隔离** → 测试夹具落进了真实大脑记忆库（实测 13 条中 9 条为测试垃圾）。
- **修复**：`tests/conftest.py` 新增 autouse 夹具 `_isolate_brain`，把 `brainkit` 的
  `BRAIN_DIR/MEMORIES_DIR/THINKING_DIR/ARCHIVE_DIR/KEYS_DIR/MEMORY_JSONL/…` 全部 monkeypatch
  到 `tmp_path/brain`——**任何测试都不得触碰真实 `brain/`**；夹具退出自动还原。
- **数据清理**：已删除真实大脑中 9 条测试夹具（保留 2 条真实记忆：视觉设计经验、自我形象设计定稿）；
  `brainkit status` 指纹完好、记忆条目 2 份。
- **验证**：全量 `pytest` **584 passed** 后 `brain/memories/memory.jsonl` 仍为 **2 条**（无新增污染）。

## v3.11.1（2026-09-15）—— 🏷 正式发布：设计/作图能力批次 + 自我洞察 + 前端精修

**版本号 3.11.0 → 3.11.1。** 本版把 v3.11.0 之后累计的多个「未发版追加」批次一并固化发布，
核心是**把「代码即设计」这条能力线补全并加装零部件**，以及一批 UI/正确性修复：

| 批次 | 一句话 |
|---|---|
| 🎨 设计/作图/排版/PDF/表格（工具 151 → 154） | 离线 Mermaid/KaTeX/ECharts + 矢量图表 + PDF 后处理套件 + 设计工具与模板 |
| 🖼 本地图片不嵌入修复 | HTML→PDF/PNG/PPT 相对图片改为内联 + `file://` 渲染 |
| 🌱 自我洞察 | 能力热力图 · 自我述职 · 信任内核故事线（工具 149） |
| 🎨 前端 UI 精修 P0→P2 | 可达性 / 令牌一致性 / 三态与无障碍 |
| 🛡 自我完整性提示 | 状态栏提示说人话 + 可点开；trust_kernel CLI 编码兜底 |
| 📋 聊天可复制 | 用户消息可选中/复制 + 复制按钮 |

> 以下各批次条目原标注「未发版追加」，现随 v3.11.1 一并发布；条目正文保持原貌，便于追溯。

## v3.11.1（未发版追加）—— 🛡 自我完整性提示说人话 + trust_kernel CLI 编码兜底

- **背景**：状态栏「内核 N 项待确认」过于隐晦。它来自**信任内核**——「决定 AI 能做什么」的代码
  （`permissions`/`security`/`crypto`/`snapshot`/`trust_kernel`）被改动且未声明；**是提醒而非错误**
  （常见于仓库更新带来的功能变化，如本机基线记录的是旧版 `trust_kernel.py`）。
- **UI 优化**：状态栏改为「🛡 自我完整性：N 处代码改动待确认」，**可点击**弹出说明面板——列出改动文件、
  给出 `diff/accept/restore` 命令、一键复制确认命令；支持 Esc / 点击外部关闭。
- **CLI 修复**：`trust_kernel.py` 在 GBK 控制台（重定向）下打印 ✅/❌ 会 `UnicodeEncodeError` 崩溃 →
  `__main__` 处对 stdout/stderr `reconfigure(errors="replace")` 兜底。
- **验证**：`npm run typecheck` + `build` + `test` 全绿；`trust_kernel.py accept --all` 不再崩溃，
  `status` 归为 `ok`（changed 为空）。

## v3.11.1（未发版追加）—— 📋 修复聊天消息不可选中/复制

- **根因**：`theme.css` 给 `body` 设了全局 `user-select: none`（界面防误选）；助手正文 `.md` 有
  `user-select: text` 覆盖，但**用户消息气泡 `.msg-user-bubble` 未覆盖** → 用户消息不可选中、
  浏览器右键「复制」置灰；且用户消息操作条**没有复制按钮**。
- **修复**：`.msg-user-bubble` 与 `.msg-body` 增加 `user-select: text`（含 `-webkit-`）；
  用户消息操作条新增「📋 复制」按钮（复用统一样式与「✓ 已复制」反馈）。
- **验证**：`npm run typecheck` + `npm run build` + `npm test` 全绿。

## v3.11.1（未发版追加）—— 🎨 设计/作图/排版/PDF/表格 能力批次（离线全家桶 · 工具 151 → 154）

**主题：给已很强的「代码即设计」补上缺的零部件与质量门禁**（不重造，只增强）。

### B · 离线渲染组件库（`assets/render/`，零网络）
- **Mermaid**（流程图/时序图/ER/甘特/思维导图）+ **KaTeX**（数学公式，含 20 个 woff2）+ **ECharts**（矢量图表）本地打包
- `wt-design.css`：文档设计系统（封面/章节/卡片/指标/时间线/专业表格/引用/双栏/页脚 + 3 套色板）；
  **元素级默认全部包在 `:where()`**（零特异性）——只兜底、绝不覆盖 AI 自己的样式
- `wt-render.js`：按需初始化 Mermaid/ECharts/KaTeX 并置 `data-wt-ready` 就绪标志

### A · 渲染内核升级
- HTML 管线**按需自动注入**上述资源（按 `class="mermaid"`/`wt-chart`/`tex` 检测）
- 渲染前等 **`document.fonts.ready` + JS 库就绪标志**（`_wait_render_ready`），不再截到半成品
- `html_render` 新增 `media="print"`（所见即 PDF 预览）与 `wait_selector`
- HTML→PDF 自动注入**打印分页基线**（标题不落单、图表/表格行不撕裂、表头跨页重复）

### C · 矢量图表
- 新增工具 **`chart_render`**：数据 → ECharts 矢量图（line/bar/area/pie/scatter），出 PNG 或**矢量 PDF**

### D · PDF 排版与后处理
- `html_to_pdf` 新增 **`header`/`footer`/`page_numbers`/`title`/`css_page_size`**；页脚支持 `{n}`/`{total}` 占位符（中文页码）
- 新增工具 **`pdf_toolkit`**：`merge/split/watermark/page_numbers/compress/encrypt/extract_images/to_images/set_toc/info`（PyMuPDF）
- **`pdf_create` 收敛到 HTML 管线**（MD→HTML→高质量渲染），reportlab 仅作无浏览器兜底；保留封面 + 「共 N 页」页脚

### E · 设计规范自检
- 新增工具 **`design_kit`**：`lint`（配色数/字号层级/图片 alt/内联样式）、`templates`/`template`（内置报告/一页纸/16:9 幻灯片模板）、`brand-set`/`brand-get`/`brand-css`（品牌套件）

### F · 设计资产复用
- `assets/render/templates/`：`report.html`（多页报告）/`onepager.html`（一页纸）/`slide.html`（16:9 演示页）
- 品牌套件落盘 `WORKSPACE_DIR/.wt_brand.json`，可导出 `brand-css` 统一文档配色/字体

### 同步点与验证
- 新增工具已同步全部 8 处（`@tool`/领域 `__all__`/包 `__all__`/`_TOOL_ORDER`/`_HINT_ORDER`/`_API _TOOL_DOMAIN`/`test_tool_split`/文档数字）
- 实机自检：图表（PNG/PDF）、PDF 后处理 10 个动作、设计工具、`pdf_create` 全通过；Mermaid/ECharts 渲染经像素分析确认
- **pytest 584 passed**（+9）；`audit_tools --strict` 154 工具 0 error；`validate_tools`/`island_check`/`check_docs` 全绿

## v3.11.1（未发版追加）—— 🖼 修复 HTML→PDF/PNG/PPT 本地图片不嵌入

**症状**：`html_to_pdf` 生成的 PDF 里，本地图片全部渲染成「撕裂占位图标」；
`html_render`/`html_to_ppt` 同理。

**根因**：三个工具都用 `data:text/html;base64,...` 通过 `page.goto` 载入 HTML——
`data:` 文档没有 base URL，`<img src="../pic.png">` 无法解析；且 HTML 稍大（如内联 4MB
图片）会让 `page.goto` 直接 `ERR_ABORTED`（Chromium 对 data: URL 导航有体积上限）。

**修复**（`agent_tools/tool_docs.py`）：
- 新增 `_inline_local_images()`：把 HTML 中引用的**本地图片（相对/绝对路径）内联为
  data URI**（仅图片扩展名；http(s)/data/#/缺失文件原样跳过；同时处理 CSS `url()`）。
- 新增 `_goto_html_doc()`：把 HTML 写入 `<base>/.render_tmp/` 临时文件，改用
  **`file://` 导航**——大内容不再撞 data: 上限；渲染后 `_safe_rm_temp()` 清理（含空目录）。
- 三个工具统一走上述路径（`html_to_pdf` 去掉手写 data URI；`html_render`/`html_to_ppt`
  增加 `base_dir`，相对图片以源文件/输出目录为基准解析）。

**验证**：对 `data/workspace/自我形象设计/src/manual.html` 重新生成，
PDF 由 237.7KB → **2474.7KB**，PyMuPDF 确认每页图片 XObject `[1,0,1,2,0]`（头像/色卡/标志+主视觉）；
`tests/test_html_image_inline.py`(8) 锁定内联语义，全量 **570 passed**；四道门禁通过。

## v3.11.1（未发版追加）—— 🎨 前端 UI 精修（P0→P2 三批）

**主题：不追新功能，只把已有界面的边界与细节打磨到一致。** 三次审计（令牌合规 /
三态与无障碍 / 响应式与动效）定位 120+ 处问题，分三批修复；仅动 `webui/` 与设计文档，
不改任何后端契约。

### P0 · 正确性与可达性

- **悬停操作可达**：`.msg-ops`/`.sl-item-actions`/`.md-code-copy`/`.fx-act` 原 `opacity:0`+`:hover`
  揭示，触屏与键盘完全够不到 → 增 `:focus-within` + `@media (hover:none)` 恒显；会话行/工具卡/
  思考块等 `div onClick` 补 `role`/`tabIndex`/Enter·Space
- **窄屏抽屉**：`listOpen`/`auxOpen` 默认 `true` 却在 ≤1000/860px 变浮层遮挡对话 →
  按 `matchMedia` 初始化 + 跨断点自动收起
- **浅色主题对比度**：新增 `--text-on-brand`/`--ok-text`/`--warn-text`/`--danger-text` 等令牌，
  语义色当文字一律走可读变体；北极冰 `--text-3` 调深；修深色主题白字于亮蓝底的对比不足
- **三态不再造假**：`BrainBlock` 加载中不再闪「创造大脑」；`Prompts/Autonomy/Tasks` 等
  失败不再伪装成空态/成功态，统一 `empty-tip.is-err` + 重试
- **动效功能 bug**：开关旋钮改 `transform`（原 `left` 不在过渡属性中→瞬移）；6 处
  `transition: … var(--ease, 0.2s)`（缓动误当时长→无效）→ `--t-colors`；消除重复入场动画

### P1 · 一致性收敛

- 去掉 **109 处**冗余令牌兜底；裸 hex 仅剩已登记的主题预览色块
- 值保持地把 **456 处**间距、全部可映射的字号/圆角吸附到 `--sp-*`/`--fs-*`/`--r-*`；
  新增 `--fs-4xs/--fs-3xl`、`--r-2xs/--r-xs`、`--dur-slow` 收敛到 ≤240ms
- 组件归一：卡片圆角、Tab 家族（`ab/au/brain`）、图标尺寸、阴影；新增
  `--danger-strong/--ok-strong/--warn-strong` 承接横幅渐变端点
- 响应式补 ≤1100px 顶栏换行、抽屉宽度钳制、grid `minmax(min(320px,100%),1fr)`、横幅换行
- 进度条 `width`→`transform: scaleX`；`box-shadow` 呼吸→伪元素 `transform/opacity` 光环

### P2 · 无障碍与错误反馈

- **语义**：流式正文 `role="log" aria-live="polite"`；状态条 `role="status"`；
  折叠项 `aria-expanded`；图标按钮 `aria-label`；标签组 `role="tablist"/"tab"+aria-selected`；
  装饰元素 `aria-hidden`；模式切换 `aria-pressed`
- **弹层**：`role="dialog" aria-modal` + Esc + `useFocusTrap` 焦点陷阱（PluginsPage/ToolTest/
  AutonomyPage/Overlay）；ChatPage 抽屉支持 Esc 关闭
- **错误反馈**：清除全部 `alert()`（插件装卸/进化采纳/记忆增删/导入校验）→ 页内 tip/toast；
  流式报错不再把原始技术文本写进助手气泡
- **微交互**：修复 `.slash-menu` 滚动条拇指不可见；代码块 chrome 改恒深底令牌（修浅色主题白底错位）；
  「回到最新」浮钮按输入区实测高度定位（不再硬编码 `bottom:152px`）

### ✅ 验证

`npm run typecheck` + 7 套 node 测试 + `npm run build` 全绿；
`python tools/check_docs.py` 数字一致（151 工具 / 96 端点 / v3.11.0）。
真机深浅主题目检与触屏/键盘走查建议在浏览器端复验。

### 📄 设计系统

`docs/DESIGN_SYSTEM.md` 增补：可访问性前景令牌表（§1b）、`--r-2xs/--r-xs`/`--fs-4xs/3xl`
/`--dur-slow` 标尺、三态与无障碍评审 Checklist、已登记例外（`exporters.js` 模板、主题预览色块、
超大图标字号、少量历史微调间距）。

## v3.11.1（未发版追加）—— 🌱 自我洞察批次：能力热力图 · 自我述职 · 信任内核故事线

**主题：让智能体「看见自己」。** 原料早已存在（tasklog / 失败库 / 成功模式 /
技能结晶 / 预激活命中 / 大脑决策目标 / 信任账本），缺的是把它们变成自我认知的一环。
本批次新增纯函数模块 `insight.py` + 两个 AI 工具 + 三个只读端点 + 前端「自主 → 成长」栏目。

| 特性 | 一句话 |
|---|---|
| 📊 能力热力图（工具 + 端点） | 聚合工具使用频率/任务链长度/失败率/技能结晶数/预激活命中，一眼看出「哪里用得多、哪里总出错、哪里没用过」 |
| 📋 自我述职（工具 + 端点） | 汇总一段时间内的任务/决策/目标进度/进化/技能结晶/用量，生成可写入工作目录的 Markdown 周报（可定时） |
| 🛡 信任内核故事线（端点 + 前端） | 把账本 + 未声明事件合并为统一时间轴（`trust_kernel.timeline()`），让「护栏改动史」可读、可回滚 |

### 新增

- **`insight.py`（纯函数 · 仅标准库）**：`build_heatmap` / `build_self_report` / `render_report`，
  不依赖运行时，便于单测与复用。
- **工具 `capability_heatmap(days=30)`**：能力热力图文本摘要（最常用 / 薄弱项 / 技能结晶 / 预激活命中）。
- **工具 `self_report(days=7, write=False)`**：自我述职，`write=true` 写入工作目录 `self-reports/`。
  工具数 **149 → 151**。
- **端点** `GET /v1/insight/heatmap?days=N` · `GET /v1/insight/report?days=N`；
  `GET /v1/trust?timeline=1` 追加故事线时间轴（默认不返回，避免响应膨胀）。端点 **94 → 96**。
- **`trust_kernel.timeline(limit)`**：账本（declare/commit/accept/restore…）+ `incidents/`（未声明事件）
  合并为按时间倒序的统一事件流。
- **前端「自主 → 🌱 成长」栏目**：能力热力图（带条形图与时间窗切换）+ 自我述职摘要 + 信任内核故事线。

### 设计立场

- 热力图与述职均为**只读聚合**，不改动任何既有数据；`self_report` 仅在 `write=true` 时写盘。
- 故事线**不新增写路径**：只是把既有的账本/事件读出来合并（不阻断、可回滚的立场不变）。
- 接入方式遵循既有基建：工具走 `@tool()` 六层注册；路径经 `_dc_wiring_table` 单一注入点
  （新增 `PROMPTS_FILE` / `TASKLOG_FILE`）。

### 验证

`audit_tools --strict` 151 工具 error 0 · `validate_tools` 151 全链路 · `island_check` 无孤岛 ·
`check_docs` 数字一致 · `pytest` 544 passed（+12：`test_insight.py` 8 + 信任时间轴 4）·
前端 typecheck + 29 个 node 用例 + build 全通过 · 实机端点冒烟通过。

## v3.11.0（2026-09-11）—— 🏷 正式固化 v3.10.0 之后 7 个批次 · 工具 148 → 149

**版本号 3.10.0 → 3.11.0**。本版不追能力宽度，而是把 v3.10.0 之后累计的
**7 个「未发版追加」批次一并固化发布**——补的都是已有能力的**边界与自我认知**：

| 批次 | 一句话 |
|---|---|
| 🔍 能力自省（本版核心） | 新增只读自省工具 `list_my_capabilities`（工具 148 → 149）；追问不丢预激活；预激活可度量 |
| ⇡ 边界收口 P1 | `egress.py` 出网账本（安全模型入强出弱 → 对称化）+ 记忆单一门面（血缘标注 / 作废可回溯） |
| 🧭 架构收口 P0 | 横切关注点收进钩子管线：上下文装配 · 退化日志 · 工具钩子 |
| 🛡 自我完整性 | 信任内核：自我修改**可声明 · 可见 · 可回滚** |
| 🔍 搜索健壮性 | 引擎软超时 · 翻页/站点诚实报错 · 额度预警 |
| 🗄 数据安全与进程契约 | 忽略=软删除 · 进程孤儿修复 · 契约别名 |
| 🧠 认知质量收敛 | 失败记忆生命周期 · 提案可见性 · 技能结晶 · 长任务打点 |

### 🔍 能力自省（本版要点）

- **B 新增只读自省工具 `list_my_capabilities`**：此前 AI 要确认「我到底有多少项能力」
  只能去读源码——自我认知是外挂的（上次诊断中 activate_tools 只枚举到 133 项，与声明的
  148 差 15，最终靠读 `toolkit.py` 做 AST 重建才查明）。现在一行核验 149 项 / 11 组。
  **刻意不默认全量 dump**：那会与能力地图等重（≈1.8k token），等于把按需加载省下的上下文
  又还回去——无参只给分组汇总（约百 token），再按 `group=` / `query=` 下钻；并主动解释
  「组内成员合计 150 > 总数 149」的跨组重复归属，专治「数对不上就去读源码」。
- **A 预激活扫描窗口 1 → 3**：原实现把 `return` 写在循环内，只扫最近 1 条 user 消息 →
  「帮我抓取这个网页」→「继续」，第二句不含关键词导致预激活整体失效，模型多一次
  `activate_tools` 往返。现扫最近 3 条取并集，空文本消息（纯图片）不占窗口名额。
- **C 预激活命中埋点**：86 条关键词手工维护、无命中率也无漏激活率 → 现按关键词计数 +
  尽力落盘（失败静默，埋点绝不干扰对话主流程），出口在 `usage_report`：
  「命中最多 / 从未命中 N 条（可考虑删改）」，让关键词表第一次有数据可依。

### 🧩 同步点认知修正：4 → 8 处

新增工具此前被记为「动 4 处」，实测漏了两层 re-export 闸门——只改 `@tool` +
`_TOOL_ORDER` 会让 `from agent_tools import *` 当场抛 `AttributeError`、
`deepseek_client` 导入失败。完整清单：① `@tool` → ② 领域模块 `__all__` →
③ `agent_tools/__init__.py.__all__` → ④ `_TOOL_ORDER` → ⑤ `_HINT_ORDER`
（声明 `preactivate` 时关键词元组必须逐字一致，否则 `build_preactivate` 抛错）→
⑥ `api_server._TOOL_DOMAIN` → ⑦ `tests/test_tool_split.py` 工具总数 →
⑧ 文档数字（`check_docs.py --fix` 代劳）。

### ⚠️ 明确不做

- **不**再次尝试「截断工具描述省 token」：v3.9.x 已证伪（省 0.01%、损 4,984 字关键信息，
  直接导致模型用错工具）。控上下文只能靠子集注入，不能靠削描述。
- **不**做 `activate_tools` 模糊名匹配：能力地图已给名字 + 短语，收益低而误匹配风险实。

### ✅ 验证

`audit_tools --strict` 149 工具 error 0 · `island_check` 无孤岛 · `validate_tools`
149 工具全链路 · `check_docs` 数字一致 · ruff CI 门禁通过 · `pytest` **532 passed**
（505 → +27）· 前端 typecheck + 11 套 node 测试 + 构建全绿 · 端到端冒烟
（「你有哪些能力？」→ 预激活 → 返回 149 项）

> 以下 7 个批次条目原记于 v3.10.0 名下（标注「未发版追加」），现随 v3.11.0 一并发布；
> 条目正文保持原貌，仅统一版本标签，便于追溯。

## v3.11.0（未发版追加·能力自省批次）—— 🔍 自我认知内生 · 追问不丢预激活

**版本号不变**（工具 148 → 149）。一次「AI 自我能力诊断」暴露：按需加载机制本身
已经成熟（能力地图 5.7% / 精简提示 0.1%，比全量省 94%~99.9%），缺的不是机制，
而是这套机制的**三个边界场景没堵死**。本批次只补边界，不回退任何既有设计。

### 🔍 B（核心）新增只读自省工具 `list_my_capabilities`

- **问题**：能力地图只在 smart_tools 首轮注入、之后降级为精简提示。AI 要确认
  「我到底有多少项能力、某组有哪些」**只能去读源码**——自我认知是外挂的。
  上一次诊断中 activate_tools 只枚举到 133 项、与声明的 148 相差 15，最终靠读
  `toolkit.py` 做 AST 重建才查明。这类"能力错觉"会直接变成对用户的错误自述。
- **不默认全量 dump**（关键取舍）：无参时只返回「分组 → 成员数 + 总数」（约百
  token），看明细再 `group=` / `query=` 下钻。默认全量输出会与能力地图等重
  （≈1.8k token），等于把按需加载省下来的上下文又还回去。
- **主动解释「成员合计 ≠ 总数」**：组内成员合计 150 > 总数 149，差额来自跨组
  重复归属（`screen_find_click` 同时属「媒体与图像」和「桌面自动化」）。这正是
  「133 / 148 对不上」的成因，所以工具把这段算术直接摊给模型看。
- **总数直取注册表**，与 activate_tools 的组名展开同源，不会与能力地图分叉。

### 🔄 A 预激活扫描窗口 1 → 3（省略式追问不再丢预激活）

- **问题**：`_preactivate_from_messages` 把 `return activated` 写在循环内，**只扫
  最近 1 条 user 消息**。用户先问"帮我抓取这个网页"、再追问"继续"——第二句不含
  任何意图关键词，预激活整体失效，模型得额外一次 `activate_tools` 往返才想起能力。
- **修复**：扫描最近 `_PREACTIVATE_WINDOW = 3` 条 user 消息取并集（旧话题关键词
  最多往回带 2 轮，是命中率与误激活之间的保守折中）；空文本消息（纯图片）不占
  窗口名额。仅提前加载定义，**不改变权限、不影响 enabled_tools 之外的任何工具**。

### 📊 C 预激活命中埋点（手工维护的关键词终于有数据了）

- **问题**：86 条预激活关键词是手工维护的，既无命中率也无漏激活率——哪条该加、
  哪条从未生效、哪条在误触发，全靠感觉。
- **修复**：命中时按关键词元组首词累加计数，惰性加载 + **尽力落盘**（
  `HINT_HITS_FILE`，落盘失败静默，埋点绝不干扰对话主流程），快照经 `usage_report`
  出口暴露为「命中最多 / 从未命中 N 条（可考虑删改）」，供定期数据驱动复盘。

### ⚠️ 明确不做

- **不**再次尝试"截断工具描述省 token"：v3.9.x 已证伪（省 0.01%、损 4,984 字关键
  信息，直接导致模型用错工具）。控上下文只能靠子集注入，不能靠削描述。
- **不**做 `activate_tools` 模糊名匹配（D 方案）：能力地图已给名字 + 短语，收益低
  而误匹配风险实；暂缓。

### 🧩 新增工具要动的同步点：4 → 8 处（本次踩坑记录）

领域模块 `__all__`、包级 `__all__` 两层 re-export 闸门此前未被文档记录——只改
`@tool` + `_TOOL_ORDER` 会让 `from agent_tools import *` 当场抛
`AttributeError: module 'agent_tools' has no attribute ...`。完整清单：
① `@tool` 装饰器 → ② 领域模块 `__all__` → ③ `agent_tools/__init__.py.__all__` →
④ `deepseek_client._TOOL_ORDER` → ⑤ `_HINT_ORDER`（声明了 preactivate 时必须
逐字一致，否则 `build_preactivate` 抛错）→ ⑥ `api_server._TOOL_DOMAIN`（能力域）→
⑦ `tests/test_tool_split.py` 工具总数 → ⑧ 文档数字（`check_docs.py --fix` 代劳）。

### ✅ 验证

- `audit_tools.py --strict` 149 工具 error 0 · `island_check.py` 无孤岛 ·
  `validate_tools.py` 149 工具全链路 · `check_docs.py` 数字一致 · ruff CI 门禁通过
- `pytest tests/ -q` **532 passed**（505 → +27，新增 `test_capability_introspection.py`）
- 前端 typecheck + 11 套 node 测试 + 构建全绿

## v3.11.0（未发版追加·边界收口批次 P1）—— ⇡ 出网账本 · 🧠 记忆单一门面

**版本号不变**。P0 解决了"横切关注点没有收口"，P1 解决**两个最不对称的边界**：
安全模型入强出弱，记忆体系有写无治。详见 `docs/出网账本.md`（记忆门面部分已随该能力移除）。

### ⇡ P1-A `egress.py` — 出网账本（安全模型对称化）

- **问题**：入网有 SSRF 硬底线，出网全裸——`send_email`/`im_send`/`send_webhook`/
  `publish_draft` 内部审批与审计调用为 **0**（只有 agent_mail 有两阶段确认）。
  一个能读全盘、能发邮件、默认零审批的执行体，"数据不出本机"只覆盖了存储与监听。
- **不阻断**（与信任内核同构：不夺权，只可审计）：每次带内容出网留痕
  通道/目的地/字节数/内容 sha256 摘要/结果；落盘 `DATA_DIR/egress.jsonl`
- **默认不存明文内容**；目的地 URL 去 query（防 token 进账本）；`store_preview` 可选
- **达阈值（3 次或 1MB）向模型注入「出网留痕」**：让它知道自己往外发了什么并如实告知用户
- **接线只用了一个钩子 + 7 处声明，工具体零改动**——P0-1 钩子管线的价值兑现；
  新增出网工具只需在 `EGRESS_SPECS` 加一行。读操作显式排除（agent_mail list /
  call_api GET / 无 body / webdav list，均有测试锁定）

### 🧠 P1-B `memory_facade.py` — 记忆单一门面（血缘 + 作废）

- **问题一（无血缘→注入可持久化）**：`_chat_harvest` 自动提炼的记忆此后每轮注入，
  而外部网页内容只靠文本标记隔离 → 「网页→我复述→提炼→永久记忆」成立。
  **根本缺陷是模型无法区分「用户明说的」与「我自己推断的」**。
  修法：每条记忆带 `origin`（user/agent/web/system），注入时对非 user 来源加
  `〔推断〕`/`〔来自外部内容〕`标注；`_chat_harvest` 固定 `origin=agent, confidence=0.4`
- **问题二（无作废→新事实被静默丢弃）**：原"近重复合并"只并 tags/type/entities，
  **新的 value 被丢掉**。修法：`supersedes`/`superseded_by` 双向链接 + `status`，
  可回溯、可 `restore`
- **作废只认显式 key，绝不按相似度**——实测结论（固化成回归测试）：

  | 记忆对 | 相似度 | 期望 |
  |---|---|---|
  | 偏好中文回复 ↔ 偏好英文回复 | 0.556 | 应作废 |
  | 每周五备份 ↔ 每周五备份（改为周四） | 0.636 | 应作废 |
  | 纯静态架构 ↔ 改用 Next.js 架构 | **0.154** | 应作废 |
  | 项目**A**用 PG ↔ 项目**B**用 PG | **0.600** | **绝不能**作废 |

  相似度无法区分「应作废」与「绝不能作废」——自动作废改走显式 `key`（tags 首项），
  相似度仅用于**冲突提示**（把判断交还给具备判断能力的角色，而不是替它猜）

### 兼容性与接线

- 沿用 `{enabled, facts:[{key,value,type,ts,entities,relations}]}` 结构与既有字段名，
  **只新增** `origin/confidence/status/supersedes/superseded_by/superseded_at/reason/id`；
  旧数据读时补默认值、**不改写文件**（有测试断言磁盘未被改写）
- 用 `origin` 而非 `source`：`memory_store.py` canonical schema 里 `source` 已是
  「数据来源」（memory.json/brain/knowledge），不能占用
- `write_memory` 新增 `origin`/`confidence` 参数（schema 同步，实体别名归并与
  `_brain_sync_memory` 同步保持原样）；不接管大脑记忆（它已有 `source/importance/supersedes`）
- 可观测性：`/v1/status` 加 `egress` 摘要（alert 阈值与注入一致）、`/v1/context` 加
  `egress` 明细；`GET /v1/memory` 返回生效条目并带血缘；前端状态栏加 ⇡ 出网指示灯
- **Provider 显式声明 `deps`**：依赖未注入记为「依赖未注入」跳过，不再计为假降级告警

### 🐛 过程中被测试抓出的自身缺陷（均已加回归）

- **相似度自动作废的假设是错的**：原设计「同 type 且 ≥0.75 自动作废」实测推翻——
  0.556（应作废）低于 0.600（绝不能作废）→ 方案整体改为显式 key + 冲突提示
- **缺依赖被当成失败报警**：Provider 依赖未注入按异常计入 degrade，会变成永远刷屏的
  假降级告警 → 改为显式 `deps` 声明 + 如实记入回执
- **按下标而非派生 id 定位条目**：条目被其它写入方改写后派生 id 会变，按 id 反查会
  静默失配 → 改为按下标就地作废 + 固化 id
- **`write_memory` 新增参数未同步 schema**：被 `audit_tools.py --strict` 抓出
- **测试文件被重复追加**：`cat >>` 执行两次，重复的测试函数名会**静默覆盖**前者
  （pytest 只跑最后一个）→ 已去重并加重复函数名检查

### 🧪 测试与验证

新增 `tests/test_egress.py`(16) + `tests/test_memory_facade.py`(15) + 接线用例，
全量 **500 passed / 0 failed**；`audit_tools --strict` 0 error、`validate_tools`
148 工具全链路、`island_check` 无孤岛、`check_docs` 数字一致、ruff 通过；
前端 typecheck/build/test 全通过；实机起 API 验证 `/v1/status`（egress 摘要）、
`/v1/context`（egress 明细 + 记忆血缘标注进入真实装配）。

## v3.11.0（未发版追加·架构收口批次 P0）—— 🧭 上下文装配 · 退化日志 · 工具钩子管线

**版本号不变**。一次架构评审的结论：缺的不是能力宽度，而是**横切关注点没有收口**——
每加一个保障要改 N 个文件，出了问题没有信号。取证：`except …: pass` **326 处**；
`_inject_system_messages` 单方法 **128 行**串 9 个来源全在静默 `pass` 里；`snapshot_before`
散在 2 文件 4 处、`clamp_int` 散在 6 模块 17 处。详见 [docs/架构收口-P0.md](docs/架构收口-P0.md)。

### 🧾 P0-3 `degrade.py` — 退化日志（静默降级的唯一出口）

- `degrade(component, exc, impact, critical=)`：按 key 归并计数 + 节流日志 +
  原子落盘 `DATA_DIR/degradations.json`；**永不抛出**（记录自身出问题不得反噬主流程）
- **critical 分级**：只有影响回答质量的降级才进注入文本——326 处无害降级不该占 token，
  也不该让模型以为自己随时在坏掉
- `critical_notice()` 是**自我状态**而非错误日志：让 AI 知道自己的能力状况并**如实告知用户**

### 🧩 P0-2 `context_providers.py` — 上下文装配 Provider 化

- 9 个来源 → `Provider(name/priority/budget/critical/enabled/provide)` 表 + 统一排序 +
  预算截断 + **回执**（谁注入了/各占多少字符/谁被跳过/谁失败了）
- 失败逐个隔离并走 `degrade`（带影响说明），取代原先 9 个 `try/except: pass`
- **行为等价是硬约束**：注入内容与顺序与改造前完全一致，`tests/test_quiet_mode.py` 原样通过
- 回执经既有 `GET /v1/context` 暴露（**不新增路由**，避免端点数漂移）

### 🪝 P0-1 `tool_hooks.py` — 工具钩子管线（横切关注点收口）

- 在 **`toolkit` 注册处**统一包装执行体：`execute_tool` 只是众多调用路径之一
  （HTTP invoke / 工作流 / 子智能体 / 测试直调都绕得过去），包装在注册处才关得住
- 内置 `trust_declare`/`trust_commit`（全局，按路径参数自动判定内核文件；结果追加
  "已登记"给模型看——透明性对所有 148 工具通用）+ `snapshot`（声明式
  `@tool(hooks=("snapshot",))`，一行声明即接入）
- 硬约束：钩子抛错一律吞掉 + degrade；工具异常**原样上抛**；`functools.wraps` 保证
  `__name__`/`inspect.signature` 对调用方不变
- 迁移：信任声明与快照从 `tool_files.py` 逐个手接改为钩子/声明，工具函数只剩业务逻辑

### 🐛 过程中被测试抓出的自身缺陷（均已加回归）

- **死锁**：`_ensure_builtins()` 持锁期间调用 `hook()`，同一把非重入锁 → 首次工具调用即挂住（改 `RLock`）
- **快照钩子漏判 `ctx.declared`**：会对所有带 `path` 参数的工具无差别快照
- `brain_api` thunk 漏调用 → 竟拿到函数而非模块，`test_quiet_mode` 立刻失败
- **`return` 在 `finally` 之前求值** → post 钩子改不动返回值（信任声明回执挂不上）
- `api_server.py` 实为 LF，替换脚本误插 75 行 CR → 已统一

### 🧪 测试与验证

新增 `tests/test_degrade.py`(9) + `tests/test_context_providers.py`(11) +
`tests/test_tool_hooks.py`(13)，全量 **465 passed / 0 failed**；`audit_tools --strict`
0 error、`validate_tools` 148 工具全链路、`island_check` 无孤岛、`check_docs` 数字一致、
ruff（CI 关键规则）通过；前端 typecheck/build/test 全通过；实机起 API 验证
`/v1/status`（trust/degrade 摘要）与 `/v1/context`（回执 + 降级明细）。

> `tests/test_search_engines_resolvable.py` 的 `__globals__` 自省改为
> `inspect.unwrap` 穿透装饰器——**运行时行为不受影响**（包装体内部调用的仍是原函数，
> 函数体内 `globals()` 依旧是 `tool_web` 命名空间），仅白盒检查方式需随装饰器更新。

## v3.11.0（未发版追加·自我完整性批次）—— 🛡 信任内核：自我修改可声明 · 可见 · 可回滚

**版本号不变**。一次「以智能体视角审视自身设计」的审查发现：决定「能做什么」的
代码（permissions / security / crypto / snapshot）与普通文件没有区别，而默认自由
权限下智能体可读写任意路径——**刹车片放在了油门旁边**，且改动无痕、不可复现。

### 🛡 新增 `trust_kernel.py`（信任内核）

- **不夺权是硬约束**：刻意**不**做写入拦截（`run_python` / `run_command` /
  `start_process` 都能绕开工具层，工具层设卡只挡君子）。改为在**效果层**核对：
  启动时逐字节比对可信基线，未声明的改动生成事件；对话时注入「自我完整性」提示，
  干净时返回空串（**零 token、不扰动前缀缓存**）
- **基线优先于索引**：`trust/baseline/` 是事实来源，`manifest.json` 只是索引——
  **删掉 manifest 也不能让改动「看不见」**；manifest 丢失本身记为 `manifest_lost`
  事件（不静默重建成"看起来一切正常"）
- **目录语义分离**：`history/` 装已声明改动的历史（可撤销合法改动），`incidents/`
  只装未声明改动的证据——避免异常淹没在正常流水里
- **两种模式**：`report`（默认，只报告不倒改，开发期友好）／`guard`（隔离改动 +
  恢复基线 + 保留原件待确认）。默认 report 的理由：本仓库活跃迭代，默认 guard 会
  与 IDE 正常编辑对撞，反而逼人关掉整个机制
- **配置只能追加保护**：`extra_protected` 只做并集，无法用来摘掉内核文件

### 🔌 三处接线

- **启动核对**：`api_server.start_server` 接入 `boot_check()`（可降级，不阻断启动）
- **工具层声明**：`write_file` / `edit_file` 命中内核文件时 `declare → commit`
  （基线推进 + 记账），**登记失败绝不阻断写入**；返回文案明示"已登记为信任内核
  声明改动（基线已推进，可回滚）"
- **可见性**：新增 `GET /v1/trust`（`?deep=1` 现场重算）+ `/v1/status` 的 `trust`
  摘要（mtime 为键 + 30s TTL，状态栏刷新零成本）+ `trust/STATUS.md`

### 🐛 过程中修掉的自身缺陷（均已加回归）

- **装饰器绑定漂移（P0，被门禁抓出）**：辅助函数初次插入到 `@tool()` 与
  `write_file` 之间 → schema 被误绑到辅助函数上（`TOOL_CALL_MAP['write_file']`
  指向了 `_trust_declare`）。`tools/audit_tools.py --strict` 的「实现名不一致」
  正是该信号。修复后绑定复原，门禁 **0 error / 0 warn**
- **告警每次启动重复触发**：`rebootstrap` 被写成 manifest 持久字段，读取方拿它当
  「刚刚发生」的信号 → 告警永不消失。改为模块级 `_last_bootstrap`
- **相对名解析落到 cwd**：`restore("permissions.py")` 在非项目目录执行时解析失败，
  现同时支持"内核相对名"与"绝对路径"两种输入形态

### 🧪 测试

新增 `tests/test_trust_kernel.py`（**26 用例**：检出/声明/回滚/确认/guard 隔离/
manifest 丢失告警只响一次/配置不可瘦身/配置笔误不误报/工具层集成/CLI 退出码/
非内核文件不受影响/**行尾差异标注与真实改动区分**），全量 **430 passed / 0 failed**；
`audit_tools.py --strict` 0 error、`validate_tools.py` 148 工具全链路通过、
`island_check.py` 无孤岛、`check_docs.py` 文档数字一致、前端 `npm test` 全通过。

### 🧵 与 git 的交互

仓库接通 git 后（`core.autocrlf=true`），`git checkout` / `pull` 会把工作区文件整体
改写成另一种行尾——字节全变、语义未改。`verify()` 现将此类差异标注为 `cosmetic`
（含 `cosmetic_only` 汇总与"多为 git 检出所致"的说明），**仍记事件、仍算未确认**，
只是避免把 git 的正常行为报成篡改。

> 设计立场、威胁模型与**明确的非目标**见 [docs/信任内核.md](docs/信任内核.md)。

## v3.11.0（未发版追加·搜索健壮性批次）—— 🔍 引擎软超时 · 翻页/站点诚实报错 · 额度预警

**版本号不变**。一次取证式压测（19 次真实调用 + 向 Bing/DDG/360 及实时源发原始请求）发现 3 个 P0 + 4 个 P1 缺陷，已修复。

### P0 级
- **慢引擎拖垮整次搜索（DDG 挂起）**：DDG 直连不稳定、挂起 20s+，此前所有引擎共享 8s 超时 + `ex.map` 等待最慢者 → 每次搜索 ~8s。现改为**引擎独立超时**（`SEARCH_ENGINE_TIMEOUT={bing:6, so360:6, duckduckgo:4}`）+ **聚合软超时**（`as_completed` + `SEARCH_SOFT_DEADLINE=5s`，慢引擎不等待、未返回者按超时记账）
- **翻页越界误报**：offset 超出可用结果时此前返回「搜索失败」（误导）。现如实报「翻页超出范围——共搜到 N 条，可用 offset ≤ M」
- **site 空结果误导**：site 过滤后无结果时此前让用户以为「该站无内容」。现明确区分「搜索引擎对 site: 语法支持有限」与真实无内容

### P1 级
- **360 加密跳转标注**：`/link?m=` 跳转链接现标注「360 跳转链接，真实域名未解析」，避免污染域名判断
- **num 差异提示**：期望条数 > 实返条数时输出注（含「num 上限 20」提示）
- **健康电路分档冷却**：`_search_report` 增加 `reason`——超时类失败（源不可达）冷却 30 分钟，普通失败 10 分钟；永久不可用的源不再每 10 分钟重试一次拖慢搜索
- **GitHub 额度预警**：修正限流文案（搜索 API 是 10 次/分钟，非 60/小时）；读 `x-ratelimit-remaining`，低额度（≤2）时结果附告急提示

### 测试
新增 `tests/test_search_hardening.py`（12 用例，mock 引擎、不联网），全量 **403 passed / 0 failed / 3 skipped**

## v3.11.0（未发版追加·数据安全与进程契约批次）—— 🗄 忽略=软删除 · 进程孤儿修复 · 契约别名

**版本号不变**。一次端到端压测暴露的两类「会伤真实数据/误导判断」的缺陷。

### 🗄 进化提案「忽略」改为软删除（G19 · P0 数据丢失）
- **事故**：`_evolution_ignore` 原用 `shutil.rmtree` 硬删，叠加 `evolutions/` 在 `.gitignore` 中 → 一次「忽略」即永久丢失，曾吃掉 4 份提案。已从会话记录（`create_evolution` 的调用入参含全文）**完整恢复** 4 份提案，并留 `evolutions/_RESTORED.md` 溯源
- **修复**：忽略改为 `os.replace` 到 `evolutions/_ignored/<name>__<ts>`（原子、可逆），失败回退 `copytree` 且**绝不静默丢数据**
- **可恢复**：`_evolutions()` 返回 `ignored` 列表；新增 `POST /v1/evolutions/restore`（原名恢复，冲突时 `__restored_` 后缀，绝不覆盖）；前端「自主」新增「已忽略的提案」卡片 + 一键恢复；忽略按钮加确认
- **归档箱自保**：`_valid_evo_name` 拒绝 `_` 前缀名，`_ignored` 不能被当成提案采纳/忽略/查看（否则会把自己吃掉）；列表过滤 `_`/`.` 前缀目录
- **救援脚本**：`tools/_restore_proposals.py` 从会话记录批量恢复误删提案（`--dry-run` 可预览）

### 🔧 进程契约与孤儿进程修复（G20）
- **孤儿进程（真 bug）**：`stop_process` / `cleanup_idle_processes` 曾「杀失败照样摘除条目」——`kill_tree` 吞异常无返回值，条目被无条件 `pop`，进程沦为孤儿：端口还占着，`stop`/`list` 却都看不见、再也停不掉（压测实测复现）。现 `proc_utils.kill_tree` **返回 bool**（已确认退出才 True），只有确认退出才摘条目，失败则保留条目 + 如实报错并给 `taskkill /F /T /PID` 下一步
- **契约别名（消高频错误）**：`stop_process` 现同时接受 `target`/`name`/`process_id`/`pid`（历史名 target 与 start_process 的 name 错位曾是模型最高频调用错误）；`start_process` 新增 `cwd`（在指定目录起服务）
- **API 诚实**：`_stop_process`/`_start_process` 的 `ok` 不再恒为 True，据结果判定并在失败时带 `error`；`stop_process` 的「未找到进程」改为「错误：未找到进程」（此前缺失败前缀，会被误判为成功）
- **测试**：新增 `test_evolution_soft_delete.py`(8) + `test_process_contract.py`(11)，全量 **391 passed / 0 failed**

## v3.11.0（未发版追加・认知质量收敛批次）—— 🧠 失败记忆生命周期 · 提案可见性 · 技能结晶 · 长任务打点

**版本号不变**。一次「AI 自我能力诊断」的结论：缺的不是能力宽度（148 工具 / 92 端点已够宽），而是**让已有能力收敛闭环的机制**。四处修复的共性是——原料/工具早就在，缺的是"自动触发那一环"。

### 🧠 失败记忆生命周期（G18 · 最紧迫）
- **问题**：`_record_failure` 只做「去重 + 上限 50」，全代码 `resolved` 出现 **0 次**——失败记录永不移除、永不标记已修复，却持续被注入上下文。**真实危害**：`list_dir(.../evolutions)` 曾因目录不存在而失败，目录补建后该条仍在注入，AI 带着过期假警报做判断并据此误判
- **指纹归并**：`failure_fingerprint`（归一化工具+错误 → SHA-1 前 16 位）+ `hits` 复现计数 + `first_ts/last_ts`；归一化抹掉路径/时间戳/行号/长 hex，**但不抹普通数字**（防 `HTTP 404` 与 `500` 被误并，回归用例锁死）
- **修复验证自动消解**：同工具**连续 2 次**成功 → 自动标记已修复（一次偶发成功不足以证明修好；期间任一次失败清零计数）
- **复现即复活** + **溢出归档**（优先归档已消解项 → `failures_archive.json`）
- **注入只含未消解**：已消解的失败不再进上下文，并显示复现次数与最近时间
- **入口**：工具 `failure_memory`（148 工具；list/stats/resolve/reopen/forget）+ `POST /v1/failures/resolve|reopen|forget` + 「自主」栏目失败库卡片（显示已消解、单条标记已修复）
- 历史数据（仅 tool/error/ts）自动补字段，向后兼容

### 📄 提案最后一公里（G17）
- **问题**：提案正文写在 `evolutions/<slug>/docs/evolutions/*.md`，入口页 `EVOLUTION.md` 常只剩「（鲸语补充：…）」占位符；列表与详情**只读分支根目录一层** → 正文完全不可见 → 人点进「自主」看到空壳，提案被静默丢弃
- `create_evolution` 缺失入口页时由**实际交付内容**生成结构化入口页（影响范围/方案要点/待人工确认/正文位置）；入口页仍是占位符则保留原文并追加自动摘要
- 列表带 `summary/status/has_body`，详情**递归**返回全部文件并标注 `nested`（嵌套文件采纳时不覆盖工程文件）
- 前端「进化管理」直接展示摘要与正文文件，新增「查看方案」全文弹层

### 🧩 技能结晶（G14 · 复利项）
- **问题**：`patterns.json` 记录成功调用、`tasklog.json` 记录工具链，但都只是流水账，没有工厂把**重复出现的链**变成可复用技能
- 新增 `skill_factory.py`（纯函数 · 仅标准库）：链签名（连续重复折叠，防重试抖动被判成两条链）→ 阈值（链长 ≥3 且重复 ≥2）→ 参数化模板（`{{TEXT}}` 注入目标、步骤带参考参数、**路径脱敏**）→ 写入指令库作为 `auto_skill` 草稿（`enabled=false`，前端徽章「自动结晶草稿」）
- 任务链落盘后**自动触发**；`POST /v1/skills/crystallize` 可手动触发
- 修复 `_prompt_normalize` 白名单重建丢弃来源标记的问题（否则保存即失去去重能力）

### ⏱ 长任务自动打点（G15）
- **问题**：`task_checkpoint_save` 早带 `auto` 参数、注释写着"每步工具后写入"，但 Web 版**从未自动调用**（`has_checkpoint` 恒 false）→ 长任务崩溃/断电即全丢
- 挂在 `_tool_bookkeeping`（工具记账唯一漏斗）：链长 ≥8 首次打点，之后每 5 步补一次，标题取本轮最后一条用户消息
- **完成即清理**：正常结束清除自动断点；**中断/异常保留**——正是"崩溃后还能续"的价值

### 🛡 run_python 资源护栏（防误伤，非沙箱）
- 策略仍是默认自由（不隔离、不静态拦截），新增 psutil 内存看门狗：进程树 RSS 超 `RUN_PY_MEMORY_MB=2048` 即杀树并**如实报错**，文案给出「改流式/分块」或「走 start_process」的下一步
- 工具描述同步声明三项上限（60s / 20000 字符 / 2048MB）

### ✅ 测试与门禁
- 新增 **56 用例**：`test_failure_lifecycle.py`(12) / `test_failure_lifecycle_api.py`(9) / `test_evolution_last_mile.py`(7) / `test_skill_factory.py`(12) / `test_auto_checkpoint.py`(7) / `test_run_memory_guard.py`(7)
- 全量 **372 passed / 0 failed / 3 skipped**（此前基线 315 passed / 1 failed）
- 四道门禁全绿（工具 148 · error 0 · 无孤岛 · 文档一致）；前端 typecheck + 3 套 node 测试 + 构建全绿
- 文档同步：MODULES / TECH_NOTES（新增 §21 与两条踩坑）/ README 数字

## v3.10.0（2026-09-10）—— 🤖 接入 DeepSeek V4.1 Flash 统一模型 · 原生多模态 · 新价表

DeepSeek 当日发布 **V4.1 Flash** 并将全部模型升级为**单一原生多模态模型**（原「快速模式 / 专家模式 / 识图模式」合并为统一的智能模式）。本版完成全面集成与适配。

### 🤖 统一模型集成
- **单一模型**：`MODEL_ID = "deepseek-flash"`（DeepSeek V4.1 Flash）——全新 Causal-Encoder-Decoder 非对称 MoE（552B 总参数 / 输入激活 8B / 输出激活 16B），原生多模态视觉，KV Cache 大幅压缩（HBM 需求降至上代 1/4）。`MODELS` 收敛为一项，`DEFAULT_MODEL` 与 `VISION_MODEL` 同时指向它
- **旧名别名归一**：新增 `LEGACY_MODEL_ALIASES` + `resolve_model()` + `is_legacy_model()`——`deepseek-v4-flash` / `deepseek-v4-flash-vision-exp`（官方已下线）/ `deepseek-v4.1-flash-expires-on-0910` / `deepseek-v4-pro`（2026-09-14 12:00 起官方路由）统一映射到 `deepseek-flash`；**只映射这四个官方旧名，绝不改写自定义网关模型名**
- **配置无感迁移**：`config_utils` 在 `base_url` 为官方端点时把历史配置中的旧模型名就地归一（自定义端点不动），存量用户升级后无需手工改配置

### 🖼 视觉能力归一（不再需要"切换视觉模型"）
- `is_vision_model()` 改为「先经 `resolve_model` 再读 `MODELS` 元数据」：统一模型恒为支持视觉，旧模型名同样为真
- 原先「会话带图 → 自动切到视觉模型」的路径降级为**自定义端点兜底**（VISION_MODEL 已与默认模型同名，官方端点下永不触发）
- `image_understand` / `screen_see` / `vision_loop` / `screen_find_click` 等视觉工具无需改动即随统一模型工作（它们取 `client.model`）

### 💰 定价同步下调（2026-09-10 12:00 起生效）
- 新价（元/百万 tokens，**高峰价**）：缓存命中输入 **0.04** · 未命中输入 **2.0** · 输出 **8.0**；空闲时段减半（**0.02 / 1.0 / 4.0**）
- **历史用量不被追溯改价**：新增 `stats.price_for(model, day)`，按「用量发生日」选价（分界 `PRICE_ERA_CURRENT = "2026-09-10"`）；`estimate_cost` 与 `usage_report` / 月度成本均已传入 day 逐日累加
- 未收录模型名回落到 `DEFAULT_PRICE`（=当前价），与官方「旧名路由到 V4.1 Flash 并按 V4.1 Flash 单价计费」口径一致

### 📝 提示词与前端适配
- 系统提示词新增第 6 条能力「原生多模态」：明确"可直接看用户发来的图片，无需调用工具、无需切换模式"，仅 OCR/细节/工具产出图才调图像工具
- 设置页一键预设（均衡/省钱/性能/创作）统一为 `deepseek-flash`，只差「思考档 / 输出上限 / 温度」；供应商预设 DeepSeek 项更新为统一模型；「输出上限」文案去掉硬编码的 "V4"
- 公众号写作模块（`wechat_writer`）默认模型同步为统一模型（保留字面量以维持"可独立运行"定位）
- API 错误提示、`tool_media` 文案中的"切换视觉模型"改为"改用统一多模态模型"

### 🛠 其它
- 版本统一 v3.9.0 → v3.10.0（README / TECH_NOTES / MODULES / SECURITY 同步）
- 新增回归测试 `tests/test_model_unified.py`（单一模型注册表 / 别名归一不动自定义模型 / 视觉判定 / 峰谷新价与历史回算）

### 🛡 评审整改（同日完成，一并并入 v3.10.0）
代码评审报告中的 P0/P1/P2 问题集中修复：

- **错误信息脱敏（P0）**：`api_server` 原有多处把 `str(e)` 原文回传前端（含绝对路径、文件名行号、模块名）。新增 `_sanitize_error_text()` + `_fail()/_fail_soft()` 统一错误出口，异常详情只落服务端日志；**14 处** 直传全部收敛，前端仍拿到可读文案
- **SSRF 硬底线（P0）**：`security._safe_url` 在默认模式下只查用户黑名单，出厂仅 1 条 `169.254.169.254` → 内网段与**整段**链路本地实际放行，且 DNS 重绑定校验压根不执行。新增 `_hard_floor_reason()`：私网 / 链路本地 / 保留段一律拦截并做域名解析（默认开，可 `network.block_private=false` 关闭）；回环默认放行以保留本地开发，可 `network.allow_loopback=false` 加严
- **并发竞态（P1）**：看门狗启动守卫改用已定义却未使用的 `_PROCESS_WATCHDOG_LOCK`（原裸布尔存在双起竞态）；`config_utils.load_config()` 返回**共享缓存对象**，6 处端点却直接原地改它（并发读会看到半更新配置）→ 新增 `config_utils.mutable_config()` 取副本，6 处「读—改—写」全部改用副本
- **模块级静默异常（P1）**：3 处 `except: pass` 改为 `logger.exception`——`config_utils`/`profiles`/`user_tools` 数据路径接线失败、`.api_token` 落盘失败，都属「数据读写错地方 / 别的组件连不上」级别，必须可观测
- **协议与输入校验（P2）**：SSE 响应补 `_cors_headers()`（此前漏发，与其余端点策略不一致）；4 个「按名字查注册表」的路径片段端点新增 `_valid_name()` 入口校验（拒绝穿越字符/控制字符/超长，保留中文名）；`db_utils.readonly_stmt` 的危险函数改为「名字 + 可选空白 + 左括号」正则匹配（防 `SLEEP (1)` 插空格绕过），并扩充 `pg_ls_dir`/`pg_stat_file`/`pg_terminate_backend`/`LOAD DATA` 等条目
- **前端长会话渲染（P1）**：`ChatPage` 流式热路径此前**原地修改已进入 state 的消息对象**（`msg.think += …`、`msg.tools.push(…)`、`card.status = "done"`）再靠复制数组触发重渲染——既违反 React 不可变约定（加 memo 后流式内容会静默停更），也是每帧全量重渲染的根因。抽出纯函数模块 `webui/src/msgUpdates.js`（`makePatchLast`/`findLastToolCard`）统一不可变更新，落盘改用实时镜像取终态；`Message` 随之可安全 `React.memo`（按 `msg` 引用比较），每帧只重渲染真正变化的最后一条
- **函数改名（清理语义漂移）**：`compact_tool_schema`/`compact_tools_list` 早已不压缩（改为无损规范化），更名 `normalize_tool_schema`/`normalize_tools_list`，保留旧名兼容别名

### ✅ 测试
- 新增 `tests/test_hardening.py`（52 用例：脱敏/SSRF 底线/名字校验/SQL 函数绕过/配置副本）
- 新增 `webui/tests/msgUpdates.test.mjs`（8 用例：不可变更新语义与工具卡片定位）
- 新增 `tests/test_tool_schema_lossless.py` 的旧名兼容别名用例
- 全套 **319 用例通过**（后端 + 前端），四门禁 + CI lint + 前端构建全绿

## v3.9.0（2026-09-08）—— 🚀 工具 135→147 · MCP 出口 · 素材空间 · 模型无关 · HTML 设计 · 创世化初始

本版本在文档能力（文件·表格·PPT·HTML）、开放生态、模型可迁移性与身份深度四个方向集中增强，并做版本统一与文档全面同步。

### 🎨 文档/PPT/HTML 能力（工具 135→147）
- **HTML/CSS 设计三角**：AI 用擅长的 HTML/CSS 排出专业版式，一套 CSS 三处用——
  - `html_render`：HTML → 高清 PNG（可作 PPT 页素材/演示图）
  - `html_to_ppt`：多段 HTML 逐页渲染成整份 PPT（无默认模板感）；改单浏览器上下文批量渲染，显著提速
  - `html_to_pdf`：HTML → 印刷级 PDF（@page 分页/页边距/横向），中文原生嵌入
- **文件产物自检闭环**：`pdf_visual_check`（PDF 每页渲染缩略图 + 空白页检测）· `ppt_layout_check`（版面几何自检：越界/重叠/贴边）
- **pptx_create 增强**：image 支持多图数组/自动网格、`cover_image` 封面全幅背景 + 压暗遮罩、md 内容清洗、图片占位转真实占位框
- **工具参数 JSON 健壮性**：AI function-call 参数偶发中文引号/单引号串/尾逗号/```json 围栏/裹文字 → 自动逐级降级解析，不再抛"工具参数解析失败"

### 🗂 AI 素材空间（不碰用户原文件）
- 理念：AI 从本地任意目录**复制**素材进固定素材库（`<workspace>/素材库`），库内自主按理解命名/分类后调用——只读原素材 + 写库内，blacklist 下天然安全免授权，绝不破坏用户原始文件
- 工具：`find_images`(扫原素材) → `asset_import`(复制入库+命名/分类) → `asset_list`(列库) → `asset_organize`(库内重命名/归类，realpath 越界防护)

### 🔌 MCP 出口（开放生态）
- `mcp_server.py`：最小合规 MCP server（JSON-RPC 2.0 over stdio），纯标准库零依赖——外部 MCP host（Claude Desktop / Cline 等）可把它当 MCP server，调用其全部 147 个工具；支持 env 白名单限制或只读模式

### 🔀 模型无关快速切换
- 设置页「模型与网关」新增供应商预设：DeepSeek / OpenAI / **Ollama 本地** / Kimi / 智谱 / 通义——一键切 base_url + 推荐 model，摆脱单一供应商绑定（复用既有 Profiles 整套保存/切换机制）

### ✨ 创世化初始（大脑）
- 大脑页新增「创世化初始」：AI **完全自主**设定自己的"前半生/诞生前史"（多存在原型 + 成因链，人不可干涉），从多版候选挑一版写入（或重 roll）；写入作为角色设定，不污染真实记忆库，化解与诚实原则张力

### 🛠 其它
- 依赖自动安装硬性要求（playwright 进 AUTO_INSTALL，chromium 走系统 Edge 免下载）；deps 口径统一
- 文档能力诊断与差距收敛（详见项目内报告）；版本统一 v3.8.5 → v3.9.0

## v3.8.5（未发版追加·语音修复）—— 🔊 自动朗读改"每条回复完成时整段恰好读一次"，根治重复

**版本号不变**。用户确证：屏幕文字只出现一次、但朗读念成两遍 → 纯**音频层重复**，非文本重复。
定位：sentence 自动朗读在**流式过程中增量逐块读**（feedAuto→createStreamSpeaker 缓冲累积读），
流式切分/缓冲竞态使同段开场内容被读入多次播放 → 首句被念两遍。
### 修复（ChatPage）
- **取消流式过程逐块朗读**（feedAuto 改为空操作）；改为「本条回复生成完成(ok)时，用最终稳定 acc
  整段恰好读一次」（sentence/full 均走 V4 整段合成）。每条消息=一次朗读，结构上杜绝重复。
- 配合 ttsUtil 的 speakSeq 严格独占（新朗读废旧朗读），多消息也不会叠读。

### 权衡
放弃"边生成边说"的即时性，换"绝无重复/绝无叠音"的确定性（用户当前第一优先级）。若要回边生成边说，须在真实浏览器验证增量读无误后重启该特性。

### 回归
前端 tsc typecheck + vite build + npm test 全绿。真机听感需浏览器强刷实测。

## v3.8.5（未发版追加·语音修复）—— 🔊 修"每一句重复播放"：播放严格独占

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.5）。用户反馈"每一句都会重复播放"。定位：V4 早期版本 `speakText`/`createStreamSpeaker` **不再互斥**——新朗读启动时未作废旧朗读，导致两条播放路径同时推进同段文本 → 音频重叠/回声，听感即"每句重复/叠读"。

### 修复（ttsUtil）
- 引入全局**朗读作废代 `speakSeq`**：任何一次新朗读（手动 speakText / 自动 createStreamSpeaker）启动时先 `stopSpeak()` 再 `++speakSeq`，**旧朗读一律作废并静音**。
- 唯一真正播音频的 `playPieces(seq,…)`：每合成/播放一步前检查 `seq===speakSeq`，一旦被新朗读作废立即停止——**同一时刻只有最新一次朗读在播**，结构上杜绝叠读/回声/重复。
- 自动朗读会话(createStreamSpeaker)内部多块在同代内串行播放，绝不重入 speakText（避免同文二次叠播）。

### 回归
前端 tsc typecheck + vite build + npm test 全绿。
**注**：音频真机听感需浏览器强刷实测确认（本环境无法 headless 听音）。

## v3.8.5（未发版追加·语音重构）—— 🔊 放弃"逐句读"，改为整段一次合成连续播放（V4）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.5）。用户明确反馈：逐句朗读"一句一读根本供应不起流畅朗读"，且手动朗读卡死——判定"按 ≤200 字逐句合成→逐句播"方案**根本错误**。

### 架构纠正（ttsUtil V4）
- 旧：分句(≤200字) → 每句单独合成 → 每句单独播。**句间永远有合成间隙 + 竞态** → 卡顿/重复/卡死。
- 新：**整段(≤3900 字)一次合成成一条长音频 → 一个 Audio 从头放到尾**（浏览器原生连续，绝无逐句间隙）；超过后端 4000 上限才按句末切少数几大块顺序续播。
- 手动朗读(Message 🔊)：cleanForSpeech(整段) → 整段合成播放，开始前 stopSpeak() 停掉自动朗读接管。
- 自动朗读：sentence 模式改为**缓冲累积**（不再逐句喂），积到可读整块(≥1句且≥40字 或超限)才整块连续读；full 模式整段一次读。
- 停止/作废统一 `stopSeq`：仅 stopSpeak 递增；speakText/流式会话据此判停，取消并发竞态。

### 回归
前端 tsc typecheck + vite build + npm test 全绿。
**注**：音频真机行为无法在本环境 headless 验证，需浏览器强刷后实测确认。

## v3.8.5（未发版追加·语音修复）—— 🔊 修"合成中但没声音/手动失败" + 误报"后端未连接"

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.5）。上一版引入流式朗读器后出现两个问题：

### ① 合成中但无声音、手动朗读感叹号（根因）
新 `playUrlRaw` 用 `new Audio(后端相对urlPath)` 直接播——但后端 `/v1/tts/audio/*` 需 **Bearer 鉴权**，`new Audio()` 带不上请求头 → 401 → 无声音；"试听"用 data: 提示音(不经后端)所以有声。
- **修复**：`playUrlRaw` 委托 `playUrl`（`fetchAudio` 带 Authorization → blob → 播放）；`speakText`/`createStreamSpeaker` 预合成路径一并走对

### ② AI 回复后误报"后端服务未连接"横幅
服务端 TTS 为同步合成，流式多句并行合成会占住本地 server 线程 → `/health` 单次超时 → 旧 `watchBackend` 单次失败即翻转成"已断" → 假警报。
- **修复**：`watchBackend` 加**连续失败防抖**——需连续 ≥2 次 /health 失败才判定"已断"；1 次成功立即恢复在线

### 回归
前端 tsc typecheck + vite build + npm test 全绿

## v3.8.5（未发版追加·语音修复）—— 🔊 修 sentence 自动朗读"句句停顿（停一下再播）"

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.5）。上一版基础自然化后，用户反馈 **sentence 自动朗读每句之间明显停顿**（"停顿生成一会再播放、每一句都停顿"）。根因：sentence 模式走 `feedAuto → enqueueSpeak` 逐句**串行"合成→等→播"**——每句都要等自己合成完才开播，句间必然卡一段合成时间（预合成只作用于手动/full 的 speakText，没作用到 sentence 自动朗读）。

### 修复：新增流式句子自动朗读器 `createStreamSpeaker`（ttsUtil）
- **边说边读 + 后台预合成**：句子随流式 `feed()` 进队 → 播放器**提前把后续句合成好**(url) → 轮到即 `playUrlRaw` 无缝续播，合成延迟被前一句播放时间掩盖，句间只剩自然呼吸间隙（`breathMs`）
- 播当前句时后台继续预合成下一句；合成失败跳过该句继续；句末呼吸停顿、末句不拖尾
- 集成分层打断：环境声 pauseSpeak → 停在句边界(注册进 `streamWakers`，resumeSpeak 唤醒续读)；新消息/手动 stopSpeak(++generation) → 作废本会话自清
- `feedAuto`(ChatPage sentence 模式) 从逐句 `enqueueSpeak` 改为喂给 `createStreamSpeaker`；收尾 `finish()` 补读未完尾段后自然结束

### 回归
- createStreamSpeaker 失败路径冒烟(不挂起、能 finish)；前端 npm test + tsc + vite build 全绿

## v3.8.5（未发版追加·语音）—— 🗣 语音"基础自然化"：边说边读 / 自然停顿 / 舒适停播 / 分层打断

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.5）。把语音从"事后朗读"朝"真人说话感"推进第一版（范围锁定、改动可控）：合成源在线/本地都适配。

### ttsUtil（自然朗读引擎）
- **边说边读 + 预合成**：`speakText` 重写——播当前句时**后台预合成下一句**，隐藏合成延迟（句间不再"读完停一下再开口"）；首句尽早开口
- **句间自然呼吸**：按上一句结尾标点给 90-320ms 停顿（句号 240 / 问号叹号 320 / 分号 180 / 逗号顿号 90 / 未完短句 160）——真人节奏，末句不拖尾（新增导出 `breathMs` 供测试）
- **分层打断**：环境声 → `pauseSpeak()`（暂停、停在句边界、可续、不重读本句）；新消息/手动明确 → `stopSpeak()`（永久停）
- **播放态机**：emit 状态新增 `phase: idle|synth|speak|breath|paused`，供 UI 呈现"正在合成/开口/句间呼吸/已暂停"

### ChatPage
- 新消息发送即 `stopSpeak()`（真人对话：我开口，AI 就不再念）
- 全局朗读浮标按 phase 显示：🔊正在朗读 / 句间呼吸 / ⏸已暂停（环境声）·点击继续（`resumeSpeak`）

### 回归
- `ttsSplit.test.mjs` 增补 breathMs 停顿断言；前端 npm test + tsc + vite build 全绿

## v3.8.5（未发版追加·修复）—— 🔊 语音自动朗读"首段反复、后段不播"修复

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.5）。修复用户报告的语音朗读 bug：AI 回复完自动朗读时，同一段话不断重复循环、且后面的内容不播放。

### 根因
`sentence` 自动朗读的 `splitSentences` 有跨句粘连缺陷：按句末标点切出的"已完成句"与后续内容被 `buf = cand; continue` 合并进同一缓冲，只在超限时才 flush。于是流式生成时，首句（其实含首句+后续所有内容）作为一个**不断增长的段**反复出现；配合 `feedAuto` 的"长尾 ≥80 字就播"规则，每增长一点就是新文本 → 被反复重播，且后续真句被吞在增长段里永远轮不到 → 表现为"第一段循环、后面不播"。

### 修复（webui）
- `ttsUtil.splitSentences`：重写为**逐段独立 emit**——每个按句末标点切出的段独立成句（软切仍按逗号/顿号切开），不再跨句粘连
- `ChatPage.feedAuto`：只入队**已用分隔符(。！？；!?，、\n)收尾的稳定片段**；唯一会持续增长的"末尾未完段"跳过，统一由 finish 补读一次——从根上杜绝任何"同段反复重播"

### 回归
- 新增 `webui/tests/ttsSplit.test.mjs`（已注册进 npm test）：完整句独立 / 流式首句稳定唯一（去重只播一次）/ 未完尾段识别 / 逗号软切收尾
- 前端 `npm test`（含新用例）+ tsc typecheck + vite build 全绿

## v3.8.5（未发版追加·复查修复）—— 🧐 独立代码审查发现的 P0/P1/P2 bug 批量修复

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.5）。对 v3.8.5 全批次做独立代码审查，批量修复 6 个确定问题：

### P0（数据损坏）
- **快照 prune/状态字典序排序误删最新版**（brainkit）：`sorted(glob("brain_v*.whale"))` 是字典序，v10 会排到 v2 前 → 版本≥10 时 `prune`/`status` 误判最新版，`doomed` 会删最新高版本。新增 `_archived_versions()` 按版本号数字序排序，替换全部 5 处调用点（prune/archive/status/list/doctor）

### P1（错误行为）
- **`_row_merge` text 冲突丢元数据**（brainkit）：text 分支原用 `merged = t/o` 整行覆盖 + `break` 提前退出 → set 迭代无序时，tags/entities/relations/ts 的字段级合并被跳过（不确定丢失）。改为只覆盖 `merged["text"]` 并 `continue` 处理完所有字段
- **`consolidate_with_llm` 摘要累积**（brain_api）：重复巩固会为同类型不断新增 importance=5 的 LLM 摘要。改为写新摘要前先归档同类型旧「巩固」摘要，只保留最新一份
- **memory_store 缓存只跟 memory.json 失效**（B2 缺陷）：大脑 memory.jsonl 追加新记忆不刷新缓存 → unified-memories/search 返回陈旧大脑记忆。改为失效签名同时跟踪 memory.json + 大脑 memory.jsonl 的 mtime

### P2（边界瑕疵）
- **实体图谱 count 恒 0 / 关系节点悬空**（brain_api `_graph_entities`）：count 从未累加；仅经关系 to 引用、未在 entities 列出的实体不成为节点。修复：count=出现记忆数、关系 to 自动补节点
- **BrainTimeline 静默空白**（前端）：两个请求各自 `.catch(()=>null)` 使 Promise.all 永不 reject → 双失败不置 err。改为全失败时显式报错

### 回归
- 新增 `tests/test_brain_regressions.py` **4 用例**（prune v10+ 保最新 / 数字序 / row_merge 保元数据 / graph count+关系节点）；pytest **183 passed**；四门禁全绿；前端 tsc + vite build 全绿；ruff 新增代码零错误

## v3.8.5（未发版追加·修复）—— 🐛 记忆写入风暴：harvest 低价值过滤 + consolidate 防递归拼接

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.5）。修复用户报告的"几乎每分钟产生一条重复且无信息量的『自动记忆 对话/新版本结论』记忆"。

### 根因
两条叠加：① `_chat_harvest`（每次对话后自动提炼）会把无信息量的标题/标签（如对话里冒出的"新版本结论"）当记忆写入；② `consolidate_memories` 对近重复记忆做 `X（并入:X…）（并入:X…）` 递归拼接——把本就相同的垃圾文本无限累加成新文本 → 每条都不同 → 去重失效 → 记忆库被重复条目淹没（实况 149 条中 130 条为 `新版本结论` 或其递归拼接垃圾）。

### 修复
- **harvest 低价值过滤**（api_server `_harvest_is_low_value`）：提炼出的行须是"含动作/事实谓词的一句话"；纯名词/版本标签（≤10 字且无谓词，如"新版本结论"）一律拦截；提示词同步强化"无实质就输出无"
- **consolidate 防递归拼接**（brainkit）：近重复记忆仅在对方文本与 keep **高度重合(Jaccard>0.85)** 时归档不拼接；仅互补信息才拼接并保留独有片段——杜绝 `X（并入:X…）` 链式累加

### 数据清理（仅本机 brain，实时）
- 清理 `brain/memories/memory.jsonl` 中 130 条 `新版本结论` 及其递归拼接垃圾（清理前已备份为 `memory.jsonl.bak-before-junk-clean-20260904`）；保留 19 条合法记忆

### 回归
- 新增 `tests/test_memory_harvest.py` **3 用例**（低价值过滤 / consolidate 无递归拼接 / 互补仍合并）；pytest **179 passed**；四门禁全绿

## v3.8.5（2026-09-04）—— 🏷 正式固化「大脑深度思考 + 增强」系列：版本号 3.8.4 → 3.8.5

**正式发版**：`config_defaults.VERSION` 3.8.4 → **3.8.5**。自 v3.8.4（2026-09-03）以来《大脑深度思考报告》修复批次 +《大脑增强建议路线图》实施的 **F/L/B/U 全系列增强**首次固化并打 tag（下方各「v3.8.5（未发版追加…）」段即为本版本内容明细）。核心主线：把鲸语大脑从"记忆档案馆"升级为**有反馈回路的自我**——记忆会随使用自修正、决策会被回执验证、健康被体检、快照可外置、检索跨源统一。

### 修复批次（大脑深度思考，2026-09-03）
- **P0**：记忆 jsonl 行级三路合并（永不整文件冲突）· prune 豁免血缘引用快照 · 记忆写路径原子化
- **P1**：自我认知(我知道/不确定/局限)+未决决策注入上下文 · 对话按话题语义检索 · `_ts_epoch` 混时区统一口径 · 记忆排序改重要度×时间衰减
- **P2**：心跳/快照并入单一调度源 · 服务停止自动断点 · merge 血缘续链 · 演化账本可用

### 增强批次（按《增强建议路线图》，除"不建议做"项）
- **F 系列**：F2 事实版本链(supersedes) · F3 重要度自学习(hit 回写+命中加分) · F4 间隔复习 · F5 决策到期/回执 · F6 大脑体检 doctor · F7 记忆图谱多跳 · F8 merge dry-run 预演 · F9 身份演化史 · F10 跨大脑记忆借贷
- **L 系列**：L1 上下文预算仲裁 · L2 高价值语义取舍留痕 · L3 检索增强(tags/entities) · L5 跨进程锁 · L6 操作审计 · L7 记忆不变量 · L8 敏感度分级
- **B 系列**：B1 记忆统一读取层(memory_store) · B2 缓存服务化 · B4 内容寻址清单 · B5 快照外置备份(mirror)
- **U 系列（前端大脑 UI）**：U1 认知时间轴 · U3 实体图谱 · U4 合并向导·预演 · U5 决策看板 · U6 注入预览(复用) · U7 健康盘
- 新后端端点/动作：`/v1/brain/unified-memories` · brain_action `doctor/doctor-fix/mirror/decisions-list/decision-resolve/graph-data/merge-preview`

### 关键修复
- **`_MEM_LOCK` Lock→RLock**（持锁嵌套落盘会自锁死——全量 pytest 卡死的根因）
- 新增路由连带：GET 路由表 46→47、/v1 端点 85→86（文档与测试同步）

### 回归
- pytest **176 passed**（131 → 176，新增 test_brain_fixes/enhance2/memory_store/archive_b5 等 45 例）；四门禁全绿（audit error 0·warn 0 / validate 135 / island 135×9 / check_docs 135 工具 · **86 路由** · **3.8.5**）；前端 `npm test` / `tsc typecheck` / `vite build`（54+ 模块）全绿

## v3.8.5（未发版追加·增强八批）—— 🧠 合并向导·预演（U4 收尾）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.4）。前端大脑 UI 收尾：落地 U4 合并向导的预演能力——合并前先 dry-run，看清分支结构（共同祖先 LCA）与将产生的冲突，再决定是否真合并。

### 前端（BrainBlock 融合向导）
- 「融合两段记忆」新增 **「⧩ 预演」** 按钮：先跑 dry-run（无副作用），面板显示 主干A / 分支B 与是否找到共同祖先（三路 vs 双路），并预览将产生的冲突文件清单
- 确认预演后再点「融合」真合并（保留原有逐条裁决 + 采纳流程）

### 后端
- `brain_action` 新增 `merge-preview`：调 `cmd_merge --dry-run`，返回 dry_run/lca_found/conflict_count/conflicts_preview（从输出解析，不产出合并目录）

### 回归
- 新增 merge-preview action 契约测试 1 例（cmd 级 dry-run 无副作用已由既有 F8 测试覆盖）；pytest **176 passed**；四门禁全绿；前端 `npm test` + tsc + `vite build` 全绿

## v3.8.5（未发版追加·增强七批）—— 🧠 决策看板（U5）+ 实体图谱（U3）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.4）。前端大脑 UI 增强第三批：落地 U5 决策看板（决策从"只写不读"变验证闭环）与 U3 实体图谱（记忆实体可视化）。

### 前端（U5 / U3）
- 新增 `BrainKanban.jsx`：**决策三列看板**（⏳待回执 / ✓已采纳 / ↺已反转），卡片含理由/预期/实际/时间；待回执卡片内嵌独立回执表单（记实际结果 + 采纳/反转），每卡互不干扰；懒加载点选展开
- 新增 `BrainGraph.jsx`：**SVG 实体图谱**——零依赖稳定圆形布局，节点尺寸随连接度、悬停提示(类型/关联数)；懒加载
- `BrainBlock.jsx` 新增「🧩 认知洞察」卡（决策看板 / 实体图谱 二选一展开）

### 后端（数据动作）
- `brain_action` 新增 `decision-resolve`（回执决策→kept/reversed）、`graph-data`（`_graph_entities` 跨记忆聚合实体节点 + 关系边）

### 回归
- 新增 decision-resolve / graph-data action 测试 2 例；pytest **175 passed**；四门禁全绿；前端 `npm test` + tsc + `vite build` 全绿；ruff 新代码零错误

## v3.8.5（未发版追加·增强六批）—— 🧠 认知时间轴（U1）+ 决策数据动作

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.4）。前端大脑 UI 增强第二批：落地 U1 认知时间轴——把记忆/决策/时光备份铺成一条可筛选、按时间回溯的叙事线；U2 记忆卡片就地编辑已由既有 记忆库(MemoryPage) 承担。

### 前端（U1 认知时间轴）
- 新增 `BrainTimeline.jsx`：合并三类节点（📝记忆 / 🎯决策 / 📦时光备份），按时间降序、类别勾选筛选、记忆按类型过滤；时间轴点按类别着色；懒加载折叠（默认收起，展开才拉数据）
- `BrainBlock.jsx` 新增「🗓 认知时间轴」卡（含展开/收起）

### 后端（数据源）
- `brain_action` 新增 `decisions-list`（U1/决策看板数据源）：返回全部决策含状态

### 回归
- 新增 decisions-list action 测试 1 例；pytest **173 passed**；四门禁全绿；前端 `npm test` + tsc + `vite build` 全绿

## v3.8.5（未发版追加·增强五批）—— 🧠 大脑健康盘（U7）+ doctor/mirror 结构化动作

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.4）。前端大脑 UI 增强第一批：落地 U7 健康盘 + B5 镜像入口，并把体检从"打印文本"升级为"结构化数据"供 UI 消费。

### 后端结构化动作（brain_api / brainkit）
- `cmd_doctor` 重构：体检逻辑提取为 `_brain_health_dict()` 返回结构化 dict（score/problems/memories/stale/dups/open_decisions/stale_decisions/open_conflicts/snapshots/snapshot_days/keyring）
- `brain_action` 新增 `doctor`（返回结构化健康数据，供健康盘）与 `doctor-fix`（自动归档陈旧低价值记忆）、`mirror`（外置镜像，B5）
- 修复 cmd_doctor `--fix` 逻辑（对 include_archived 全量改写，原对活跃副本改无效）

### 前端（U7 大脑健康盘）
- 新增 `BrainHealth.jsx`：SVG 健康分环 + 关键计数 + 问题清单 + 「复查 / 一键修复」；点按加载调 `brainAction(doctor)`（避免把 O(n²) 体检塞进每次 status 轮询）
- `BrainBlock.jsx` 顶部新增「🏥 健康盘」卡（U6「对话中的我/注入预览」已由 context_preview 面板承担，U6 复用不改）
- 生命延续 → 维护清理 内新增「异地备份目录（B5）→ 镜像到异地」入口

### 回归
- 新增 doctor/mirror action 测试 2 例（增强五批并入 test_brain_archive_b5）
- pytest **172 passed**；四门禁全绿；前端 `npm test` + tsc typecheck + `vite build`（54 模块）全绿；ruff 新增代码零错误

## v3.8.5（未发版追加·增强四批）—— 🧠 快照外置备份（B5）+ 内容寻址清单（B4）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.4）。落地快照可靠性的两端增量——B5 让快照脱离大脑目录独立留存（异地多一份、历史不断链）；B4 以内容寻址清单追踪每份快照成长，不牺牲"单份可独立恢复"的格式可靠性。

### B5 快照外置备份
- `archive --mirror <dir>`：归档后把新快照镜像到 `<dir>/<brain_id>/brain_v{n}.whale`，并刷新该大脑目录下的 `snapshot_manifest.json` 清单（脑 ID 下全部镜像快照的 version/size/归档时间）
- 支持持久化：manifest 顶层配 `archive_mirror` 后，归档自动镜像（无需每次传参）；未配置则不镜像（零侵入）
- 新命令 `mirror <dir>`：把 `brain/archive/` 已存在的快照一次性补录到外部目录
- 恢复端天然支持异地：`restore` 从任意路径读 `.whale`（含外部备份），不依赖本机 archive/

### B4 内容寻址清单（安全子集）
- 每次归档写 `snapshot_index.json`：记录每份快照的 **sha256 / 体积 / 记忆条目数 / 相对上一份增量字节 / 归档时间**，让 N 份快照的成长与去重潜质可见
- **有意不改 .whale 格式**：保持每份快照自包含、单份可独立恢复；真正的分块增量会引入"依赖基快照"而牺牲可靠性，故不在此处改（同 L2 取舍哲学）

### 回归
- 新增 `tests/test_brain_archive_b5.py` **4 用例**（归档镜像写外部+清单、mirror 补录、从外部镜像恢复且指纹自洽、snapshot_index 两版追踪）
- pytest **170 passed**；四门禁全绿（audit 0/0、validate 135、island 135×9、check_docs 135 工具 · 86 路由 · 3.8.4）；ruff 新增代码零错误

## v3.8.5（未发版追加·增强三批）—— 🧠 记忆统一读取层（B1/B2）+ 统一记忆检索端点

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.4）。落地 B1/B2 架构增强——不重写任一活存储落盘格式（零数据风险），新增只读统一层把三套记忆源归一为同一 canonical schema。

### B1 统一记忆读取层（新增 `memory_store.py`）
- **统一 canonical 条目 schema**：`{id,text,type,importance,tags,entities,relations,source,ts,sensitivity,…}`——把 `memory.json`（对话事实）、大脑 `memory.jsonl`、`knowledge_index.json`（文档库）三源归一；跨源去重
- **惰性适配**：经 api_server `_init_dc_paths` 注入真实路径；未配置时函数级兜底探测；对大脑目录的临时切换带恢复（不改变调用方大脑上下文）
- **统一检索**：`search`（memory.json + brain 语义检索，可 sources 过滤）/ `search_all`（三源）/ `knowledge_docs`（文档库子串）

### B2 缓存与检索服务化
- **mtime 失效内存缓存**：`unified_entries(use_cache=True)` 按 memory.json 的 mtime_ns 失效，避免每次全量读盘解析；`invalidate_cache()` 供写入后主动失效

### 接入
- **新端点 `GET /v1/brain/unified-memories`**：`?query=&limit=&sources=all|memory.json|brain`，前端 `api.js` 新增类型化导出 `searchUnifiedMemories`（通过 noBareApiCalls 门禁）
- GET 路由表 46 → **47**（qpath 2→3）；/v1 端点 85 → **86**；对应文档（MODULES/TECH_NOTES）与 `test_api_routes` 表大小/匹配用例同步更新

### 回归
- 新增 `tests/test_memory_store.py` **6 用例**（跨源归一/去重/canonical 字段/缓存失效/跨源检索/文档库/三源 search_all）
- pytest **166 passed**；四门禁全绿（audit 0/0、validate 135、island 135×9、check_docs 135 工具 · **86 路由** · 3.8.4）；前端 noBareApiCalls + tsc typecheck 通过

### 记忆生命周期闭环（brainkit / brain_api）
- **F2 事实版本链**：`version_replace_memory` 替换记忆时新建 supersedes=旧id 的新条目、旧条目标记归档不删、共享 version_id 溯源——`update_memory` 不再永久覆盖丢旧值
- **F3 重要度自学习**：`search_memories(record_hits=True)` 回写 hit_count/last_hit；注入打分 `_decay_with_hits` 给"近期仍被用的记忆"真实加分——记忆因被用而重要
- **F4 间隔复习**：`_spaced_review_due` 选出 ≥7 天高价值(imp≥4)、近 3 天未命中的记忆周期性带回上下文，抵消时间衰减埋葬
- **F6 大脑体检**：`doctor` 命令——重复率/陈旧率/未回执决策/冲突/快照新鲜度/密钥 → 健康度 0-100 + 问题清单；`--fix` 自动归档陈旧低价值记忆
- **F9 身份演化史**：`identity-history record|list` 把人格基线留痕到 `identity_history.json`
- **F7 记忆图谱多跳**：`query_graph_multi_hop`/`graph` 命令按实体 + 共享实体 2 跳扩散
- **F10 跨大脑记忆借贷**：`borrow <src> --keyword` 从另一大脑导入匹配记忆（secret 不外借、落 source=借贷）
- **F5 决策回执提示**：brain_context 对 open>3 天决策带"（请回执结果）"提示

### 检索 / 预算 / 一致性
- **L3 检索增强**：search 把 tags/entities 拼入语料 + 命中加分
- **L1 上下文预算**：`brain_context(budget_chars=N)` 段模型（身份/目标/自我认知/决策/复习/记忆 各带权重），超限按优先级截断（api_server 注入层逐步接入）
- **L8 敏感度分级**：记忆加 sensitivity(public/private/secret)，`share-export` 默认排除 secret（可 include_secret 显式包含）
- **L6 操作审计**：`audit_op` 写 `brain_ops.log`（doctor-fix/borrow 等埋点）
- **L5 跨进程锁**：`cross_process_lock`/`release_lock`；`cmd_archive` 重构为加锁包装 + `_archive_unlocked`（防多进程版本号竞态）
- **F8 merge 预演**：`merge --dry-run` 在临时目录完成冲突计算、无副作用产出，打印将产生的冲突清单
- **L2 高价值语义取舍留痕**：jsonl 合并中重要度≥4 的记忆 text 双方都改时，merge_log 记录 `jsonl_auto_hi` 并在合并输出提示——不静默丢弃高价值语义（仍行级 auto，不引入整文件冲突）

### 修复
- **重大**：`_MEM_LOCK` 由 `threading.Lock` 改 `threading.RLock`——save_memories/version_replace/_record_hits 等持锁后嵌套落盘会自锁死（全量 pytest 卡死的根因），RLock 允许同线程重入
- `cmd_doctor --fix` 归档逻辑改为对 include_archived 全量改写（原对副本改无效）

### 回归
- 新增 `tests/test_brain_enhance2.py` **13 用例**（版本链/命中/复习/doctor/graph 多跳/身份历史/借贷/脱敏导出/审计/dry-run 无副作用/跨进程锁/不变量）
- pytest **159 passed**（146 + 13）；四门禁全绿（audit 0/0、validate 135、island 135×9、check_docs 135·85·3.8.4）

## v3.8.5（未发版追加）—— 🧠 鲸语大脑深度思考修复批次：jsonl 行级合并 / prune 保血缘 / 认知回路接通

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.4）。依据《大脑功能深度思考报告》（2026-09-03）对大脑全链路（brainkit/brain_api/集成点）的审计结论实施修复：大脑从「记忆档案馆」向「AI 的自我」补齐读侧回路——P0 架构断裂三条 + P1 符号-行为断裂四条 + P2 一致性七项全部落地。

### P0 · 架构断裂修复
- **P0-1 记忆 jsonl 与三路合并引擎撕裂**（`brainkit.py`）：新增 `_merge_jsonl_text`/`_row_merge`——按记忆 id 主键三方比对，任一分支保留的键并入（记忆不丢）、单边改动取改动方、同 id 双方均改走字段级融合（text 冲突自动取 ts 更新者，merge_log 记录 `jsonl_auto` 计数）；`.jsonl` 经 `_merge_file` 正确分派，**不再整文件标量冲突**（旧版整文件冲突在 `merge-resolve` 中被拒绝，防截断样本毁库）
- **P0-2 prune 与血缘自相矛盾**：`_protected_snapshot_versions()` 从 lineage（last_archived/restored_from/ancestors）与 merge_log（a/b/lca）汇总血缘引用版本，`_prune_snapshots()` 滚动清理时一律豁免并打印——LCA 祖先不再被 7 日滚动删除，merge 不静默降级双路
- **P0-3 记忆写路径一致性加固**：`remember_structured` 改「读-查重-原子 append」（O(1)，不再整文件重写）；`save_memories` tmp + `os.replace` 原子写 + `_MEM_LOCK` 进程内互斥；`_brain_sync_update` 精确全文匹配优先、子串兜底（防宽泛关键词误更无关记忆）；`_brain_sync_delete` 保持与 memory.json 侧一致的子串全删语义

### P1 · 认知回路接通（写后无读 → 写后必读）
- **P1-1 自我模型 / 决策日志进入推理上下文**：`brain_context()` 新增注入「自我认知 · 我知道/我不确定/我的局限」（各 2 条，诚实声明防幻觉）与「未决决策」（open 状态 2 条）——自省结果首次塑造对话行为；`brain_status` 增 `open_decisions`/`self_model_source`
- **P1-2 对话按话题检索**：api_server chat 组装以最近一条用户消息尾部文本作 query 调 `brain_context(query=…)`——闲置的语义检索通道接通（兼容旧签名/外部桩的 TypeError 兜底）
- **P1-3 时间语义修复**：新增 `_ts_epoch`（任意偏移 → UTC epoch），search 空查询排序、consolidate 天数归档、brain_context 排序全部改 epoch 口径——历史混写 +08/+01 不再失真
- **记忆排序破陈旧固化**：`brain_context` 无 query 时改「重要度 × 时间衰减」打分（半衰期 30 天）取 Top-N，高重要度旧记忆不再永久霸占注入位

### P2 · 一致性打磨
- **调度收敛**：心跳（≥6h）/兜底快照（>28h）并入 `scheduler_loop`（`_brain_guard_tick`），删除独立守护线程 `_start_brain_guard`——单一调度源；每日 22:00 快照钩子共享时间轴防重复
- **会话生命周期对齐**：`stop_server()` 收尾自动 heartbeat（「服务停止，记忆已落盘」），下次启动断点续接
- **merge 血缘续链**：合并结果 `.lineage.json` 记录双亲/祖先并集（原为清空），合体后可继续分支演化、再次以双亲为 LCA
- **演化账本可用**：新增 `record_evolution`/`cmd_evolution`（add/list，adopted/proposed）+ brain_api `evolution-record` 动作；注释明确与主程序 self_evolve（能力自举）双轨关系；cmd_init 预置记录无 title 的列表显示兜底
- **self_model 模板如实化**：baseline.limits 补 jsonl 行级合并语义与 prune 血缘豁免语义；`cmd_status` 增自我模型源/待回执决策行

### 回归
- 新增 `tests/test_brain_fixes.py` **15 用例**（jsonl 三路并集/单边改/双边 ts 裁决/删除不传播、prune 血缘豁免、原子 append+去重、自我模型+决策注入、时间衰减排序、混时区 epoch、演化账本、merge-resolve 拒绝 jsonl）
- 修复 `test_quiet_mode.py` 收集期副作用：stub 归还 brain_context/_memory_full（此前 monkeypatch 在 pytest 收集阶段污染同进程后续测试）
- pytest **146 passed**（131 + 15）；四门禁全绿（audit error 0 · warn 0 / validate 135 / island 135×9 无孤岛 / check_docs 135 工具 · 85 路由 · 3.8.4）；quiet_mode 门控脚本通过

## v3.8.4（2026-09-03）—— 🏷 正式固化「未发版追加」系列：版本号 3.8.3 → 3.8.4

**正式发版**：`config_defaults.VERSION` 3.8.3 → **3.8.4**。v3.8.3（2026-08-31）以来代码审查驱动的全部「未发版追加」提交首次固化并打 tag（下方各「v3.8.3（未发版追加）」段 + 本节 P1/P2 收尾即为本版本内容明细）；「默认自由，法无禁止皆可为」安全模型随 README / SECURITY.md / CHANGELOG 最终对齐。**本版本不引入任何默认限制回退**——只让用户可控机制（黑名单/审批清单，均默认 off）真正生效。

### 新增收尾：审查报告风险清单 P1/P2 全量闭环（代码此前已随提交落地，此处留档）
- **P1-1**：禁命令黑名单激活——`run_command`/`start_process` 接入 `permissions.check_shell`（此前黑名单空转）；**P1-2**：出厂 `network.blocklist` 预置云元数据 `169.254.169.254` 单点底线（`blocklist_enabled=False` 一键全放行时整体跳过）；**P1-3**：49 个工具域阈值常量/锁下沉 `shared.py`，域包半循环静态导入面 174 → 123；**P1-4**：文档与安全现实统一（README/SECURITY/CONTRIBUTING/TECH_NOTES/MODULES 三层表述 + `check_docs` 12 条 STALE_TEXT 防回潮门禁）；**P1-5**：`/v1/config/reset` GET 副作用分支删除，恢复默认只经 POST
- **P2-1**：零调用返回契约 helper `fmt_err/fmt_ok/fmt_json` 移除；**P2-2**：`do_GET` 46 分支 if/elif 路由表化（`@_get_route` + qpath matcher，端点口径 79 → 85）；**P2-3**：前端 API 收编——`api.js` 全量 JSDoc 类型化命名导出、组件零裸路径（新门禁 `noBareApiCalls.test.mjs` 递归断言 `api.api(` 不存在）、`localStorage/location/history` 收敛 SSR 安全层；**P2-4**：`fetch_blocked` 工具名别名接线入迁移/审计门禁；**P2-6**：`run_python` 移除 `with_site` 死参数 + `PIP_ALLOWLIST_NOTICE` 幽灵文案清理；**P2-8**：`/v1/token` 端点加固——有 Origin 须匹配白名单、无 Origin 校验 Host 回环（防 DNS rebinding，判定矩阵 7 用例）；**P2-9**：工具系统审计 **warn 13 → 0**——8 工具 schema 描述去除「需安装/可选依赖/未安装时提示」门槛措辞（改为点名依赖库的陈述式，依赖缺失返回安装指引的真实行为不变），`KNOWN_ALIASES` 登记即豁免（未登记差异仍按 error 拦截）

### 固化内容（下方「v3.8.3（未发版追加）」各段，明细见各段不再重复）
P0-1 巨石拆分三批收官（117 工具迁入 `agent_tools/`，主文件 13,115 → 4,484 行）、D/L/C 三层优化 16 项、A1/A6 返回契约统一与执行链路测试固化、前端全量审查修复（2 P0 + 6 P1 + 12 P2）、audit_preactivate_hints 六层审计补全、恢复默认自由（任务模式无限权限 + 黑名单主导一键开关）、app_manage 跨平台包管理器自动探测、browser_navigate 多窗口/多页签句柄管理。

### 回归
- pytest **131 passed**；四门禁全绿（audit `--strict` error 0 · warn 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 85 路由 · 3.8.4）；前端 `npm test` / `typecheck` / `build` 全绿

## v3.8.3（未发版追加）—— 🧹 修复批次：权限默认值纠偏 + 工具域常量下沉 + 安全文档统一（P1-1 → P1-4）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。代码审查报告 P1 级四条与配套文档债务一次性收口；语义全部保持「默认自由，法无禁止皆可为」——本批次**不引入任何默认限制**，只让已有用户可控机制真正生效、让文档与代码现实一致。

### 代码修复（此前已随提交落地，此处留档）
- **P1-1 禁命令黑名单激活**：`run_command`/`start_process` 此前绕过 `permissions.check_shell`（黑名单空转）；接入后用户配置的 shell 黑名单真正生效
- **P1-2 默认网络底线**：出厂 `network.blocklist` 预置云元数据地址 `169.254.169.254`（唯一几乎所有合法场景都不会访问的内网地址）；`blocklist_enabled=False` 一键全放行时整体跳过——底线可被用户主动解除
- **P1-3 工具域常量下沉 `shared.py`**：49 个工具域阈值常量/锁从 `deepseek_client.py` 迁移归口（按 8 个语义组），dc 顶部 re-export 保旧路径（对象身份一致）；`agent_tools/*` 不再回指 dc 顶层常量，`tool_basic` 归零 dc 依赖，消除域包半循环依赖的静态导入面（174 → 123）

### P1-4 文档与安全现实统一（本提交）
- **README**：「安全与隐私」重写为「默认自由 + 黑名单 + 硬限额」三层表述；删除幽灵声明（sandbox Python 禁用危险模块 / zip 炸弹防护 / 可执行文件拒绝直接打开——均无对应代码）；架构图补 `agent_tools/`、`toolkit.py`、`shared.py` 层
- **SECURITY.md**：支持版本表 3.5.x → 3.8.x；「run_python 静态 AST + `-I -S` 沙箱」改为无沙箱直通语义；SSRF 表述改为双模式（blacklist 只拦用户黑名单 / 旧 whitelist 才严格判断）；删「新增工具接入审批流」旧要求
- **CONTRIBUTING.md**：审批语义改为「默认零审批，确需加严才登记 `approval_actions`」；修正 `permissions.py` 职责行（移除无来源的「双工作线程池」）；提交示例更新
- **TECH_NOTES.md / MODULES.md**：权限与安全章节、`security.py`/`permissions.py` 模块描述同步双模式语义
- **`tools/check_docs.py`**：`STALE_TEXT` 新增 12 条安全表述门禁——上述过时片段一旦回潮即被 CI 拦截（D6 元债务闭环）
- `security.py` 内部 docstring 版本错标（v3.9+ → v3.8.3+）修正

### 回归
- pytest **116 passed**；`check_docs` 实测 135 工具 · 79 路由 · 3.8.3 全绿（含新增 STALE_TEXT 门禁）

## v3.8.3（未发版追加）—— 📦 app_manage 跨平台包管理器自动探测（修复"无管理器不可用"）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。此前 app_manage 仅支持 winget/choco，本机无任一管理器时（managers 全 ❌）完全不可用；改造为按平台自动探测完整工具链，并支持一条命令引导安装 Scoop（免管理员）——"装软件"在任何机器上都能闭环。

### 变更（agent_tools/tool_system.py）
- **跨平台探测链**：Windows winget→scoop→choco、macOS brew、Linux apt/dnf/pacman/apk，按平台优先级自动选择；`source` 枚举同步扩展到 9 个管理器（auto/winget/scoop/choco/brew/apt/dnf/pacman/apk）
- **Scoop 专项**：scoop 是 PowerShell 函数 + shims（无独立 exe）——除 shutil.which 外补 SCOOP 环境变量 / `~/scoop/shims` 目录兜底；`.cmd` shim 经 `cmd /c`、`.ps1` 经 `powershell -File` 包装执行（避免 WinError 193）
- **action=bootstrap（新增）**：无任何包管理器时可直接引导安装 Scoop（免管理员）；managers 动作输出各管理器缺失时的精确安装指引
- **跨平台 list**：Windows 注册表枚举，q 过滤无命中且已装 Scoop 时自动补 `scoop list` 便携应用（不写注册表）；macOS/Linux 走 brew/apt/dnf/pacman/apk 的 list 命令过滤（截 80 条）
- **统一 argv 模板**：search/install/uninstall/upgrade 每管理器独立参数——winget `--id` + 失败按名称回退重试、choco `-y`、Linux 系统管理器非 root 自动补 `sudo` 前缀；upgrade 语义 = 列出可升级（winget upgrade / scoop status / choco outdated / brew outdated / apt list --upgradable…），dnf 退出码 100 视为正常

### 回归
- 新增 `tests/test_app_manage.py` 10 用例：平台优先级表、九包管理器 argv 模板、scoop `.cmd` shim 包装（cmd /c）、目录兜底探测（SCOOP 环境变量 / ~/scoop）、schema 枚举与 Python 签名一致性
- 真实冒烟（本机确无 winget/scoop/choco，即原"不可用"场景）：managers 输出全部缺失 + bootstrap 引导；list(q=python) 正常返回 11 项；source=brew 提示可执行路径

## v3.8.3（未发版追加）—— 🌐 browser_navigate 多窗口/多标签页签句柄管理

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。此前浏览器为"单共享页面"模型：跨页面任务只能不断 open 覆盖当前页，多窗口/多标签（对照页面、弹窗窗口）无法管理。改造为共享上下文多页签模型，页签/窗口可句柄级操作。

### 变更
- **基建（deepseek_client.py）**：非 persistent 模式由 `browser.new_page()`（每次独立上下文、登录态不共享）改为单一 BrowserContext 多页签模型（`ctx.new_page()`，弹窗/多标签共用 cookie/登录态）；persistent 模式页签枚举统一走 `ctx.pages`
- **页签辅助（新增）**：`_browser_pages`（枚举全部窗口/页签，含 window.open 弹窗）、`_browser_active_page`（激活页签，失效自动回退相邻）、`_browser_new_page`、`_browser_switch_to`（#编号/URL/标题关键字三路匹配）、`_browser_close_page`（默认关激活页，关闭后自动接管相邻页签）、`_browser_match_page`
- **工具层（agent_tools/tool_web.py）**：browser_navigate 新增 action——`tabs`（列出全部页签，▶ 标记当前激活）、`new_tab`、`switch_tab`、`close_tab`（`handle` 参数 = #编号/URL/标题）、`back`/`forward`/`reload`；open/click/type/fill/submit/select/get_text 改为作用于当前激活页签；schema 新增可选 `handle` 参数、url 不再必填
- 描述收紧至 130 字门禁内（validate_tools compact 校验通过）

### 回归
- 四门禁全绿：audit `--strict` error 0（warn 13，描述超长类清零）/ validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3
- pytest **116 passed**（106 + 新增 test_app_manage 10 用例）

## v3.8.3（未发版追加）—— 🚀 恢复默认自由：任务模式无限权限 + 黑名单主导（一键开关）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。回应用户对 P1-5「安全默认值」的纠偏：任务模式应回归「法无禁止皆可为」——默认 0 限制，限制只来自黑名单（带一键开关），不再由程序默认强加审批。

### 变更
- **默认任务模式（无限权限）**：`config_defaults.full_auto` 默认 `False → True`——全新安装/恢复默认即进入任务模式（全 135 工具、零审批、黑名单主导）；`App.jsx` 初始 `mode` 同步改回 `task`（启动后仍从后端读真实模式覆盖）
- **审批清单默认清空**：`permissions.DEFAULT_PERMISSIONS.approval_actions` 由 21 项高危动作 → `[]`（零审批，法无禁止皆可为）；迁移路径（v1→v2）同样不再强制写入。审批机制保留——需要时用户可在「权限」页自行添加工具名（可选限制，非默认）
- **黑名单一键总开关（新增）**：`blocklist_enabled`（默认 `True`，黑名单默认空 = 0 限制）——`check_shell` / `check_filesystem` / `check_network_host` 三处黑名单检查统一受开关控制；`False` = 一键全放行（连黑名单也不拦）。权限页新增「🔓 一键全放行 / 🛡 启用黑名单限制」按钮，`/v1/permissions` API 支持读写
- **首次启动向导**：说明文案由「🛡 安全默认已启用（对话模式+高危审批）」改为「🚀 默认任务模式（法无禁止皆可为）：黑名单为唯一限制来源，可在权限页添加黑名单/审批清单（均带一键开关），或随时切换对话模式」
- **`_config_reset`**：恢复默认 = 默认任务模式（full_auto=True），同步权限模块
- **杂项**：`SettingsPage`「工具库与权限」入口描述 115 → 135 工具（过时文案修正）

### 保留的安全底线（非"限制"，是"保护"）
> ⚠️ 本段原稿（SSRF 请求层硬拦内网/元数据、run_python 静态危险检查"按设计放行"）已被后续提交推翻，以下为对齐现实后的表述：
> - `222beec` 移除所有内置限制（run_python 去 `-S` 与静态拦截、网络放开内网/回环）；`29f063e` 清理 image_generate 残留的 `allow_loopback=False`。
> - 现网语义：默认 `blacklist` 模式下 `security._safe_url` **只拦用户 `network.blocklist`**（无独立请求层 SSRF 硬拦），出厂默认仅预置 `169.254.169.254` 一项（P1-2 迁移为初始网络黑名单），受 `blocklist_enabled` 总开关控制；旧 `whitelist` 模式才保留严格 SSRF 判断（内网/回环/链路本地阻止、云元数据不可豁免）。
> - `run_python` 现等同本机 `python -c` 直通（无静态危险检查、无 `-I -S`）——"无限制模式"即设计本身，由用户显式授权的无限权限承担风险。

### 回归
- 新增/重写 `tests/test_safety_defaults.py`（13 用例）：默认自由断言（full_auto=True / approval_actions=[] / blocklist_enabled=True）、审批机制保留（用户配置清单后仍走回调/拒绝拦截/FULL_AUTO 跳过）、**黑名单开关三域验证**（shell/filesystem/network 关闭即全放行）、`_config_reset` 回默认任务模式、前端初始 mode 与向导文案静态检查
- 后端冒烟：全新安装加载链确认默认 `full_auto=True / approval_actions=[] / blocklist_enabled=True`，`check_shell`/`check_filesystem`/`request_approval(delete_file)` 全部默认放行，网络黑名单出厂仅预置云元数据地址 `169.254.169.254`（blacklist 模式唯一默认底线，可增删/一键全放行整体跳过；旧 whitelist 模式才恢复严格 SSRF 判断）
- 全量 pytest **105 passed**；四门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）；前端 `npm run typecheck` + 三套件全绿

## v3.8.3（未发版追加）—— 🤖 AI 自我进化提案实现：audit_preactivate_hints（六层审计补全）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。采纳并实现鲸语 AI 自提的进化提案 `evolutions/audit_preactivate_hints_20260901`——为 `tools/audit_tools.py` 补上六层注册表审计中唯一缺失的第 6 层 `_PREACTIVATE_HINTS` 覆盖检查。

### 变更（仅 `tools/audit_tools.py`，纯只读审计逻辑，零业务风险）
- **六层解包取用第 6 层**：新增 `hints = layers["_PREACTIVATE_HINTS"]`（此前该层从未被取用/检查）
- **新增「预激活未覆盖」error 级检查**：建议参与预激活的每个工具必须至少声明一组 preactivate 关键词，防「工具加进系统但忘了挂预激活关键词」的静默漂移——与「不在任何分组」「短语表缺失」同等被 `--strict` 拦截
- **豁免名单**：`ask_user` / `request_permission`（交互回调工具，有意不参与关键词预激活）+ `activate_tools`（分组/短语已豁免，同步豁免）
- **新增 `_hint_membership` 辅助函数**：判断工具名是否命中任一组预激活关键词成员
- **报告完整性**：txt 头部统计行与 JSON 增加 `hint_count`（预激活组数）
- **顺带清理**：删除 `evolutions/` 下 6 个自检冒烟测试残留目录（`iso_test_*` ×5 + `t1_*` ×1），仅保留真实提案

### 验证
- 正向：`audit_tools.py --strict` → **error 0**（warn 15 与基线一致，零新增误报）
- 负向：AST 剥离 `get_date` 的 `preactivate` 声明重建六层 → 精确命中「预激活未覆盖」1 条，无额外误报；三个豁免工具确认不在 hints 中（豁免必要且正确）
- 回归：pytest **102 passed**；四门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）

## v3.8.3（未发版追加）—— 🖥 前端全量审查修复批次（2 P0 + 6 P1 + 12 P2）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。三路并行逐行审查全部 27 个组件 + 8 个模块（~1.17 万行）后的一次性修复批次。核心是聊天流式链路两处 P0 级缺陷与设置页两处 P1 级崩溃，其余为缺防御/死代码/竞态清理。

### 变更
- **P0-1 停止生成整条链路修复**（`ChatPage.jsx`）：`AbortController` 因 `if (stopSignalRef.current)` 恒 false 而永不创建——改为 `!stopSignalRef.current || signal.aborted` 才新建；`onStop` 同步把 streaming 消息置为完成态并同步 `msgsRef` 镜像（此前停止后光标永久闪烁、`code-open` 代码块永远渲染为占位、操作条永久隐藏）
- **P0-2 后端错误被当成功**（`ChatPage.jsx`）：`onError` 未置 `done` 终结标志，流关闭后 `finish(true)` 继续执行误弹"✅ 回复完成"并保存带错误文本的会话——改为错误即终结（`done = true` + 冲刷 rAF + 按失败路径回调）
- **P1-1 设置页白屏**（`SettingsPage.jsx`）：停止序列输入框 `onChange` 把字符串写进 `cfg.stop`，重渲染 `(cfg.stop || []).join(",")` 对字符串调 `.join` 抛 TypeError——改为 onChange 暂存字符串、onBlur 才解析为数组，value 处加 `Array.isArray` 防御
- **P1-2 浏览器可见开关失效**（`SettingsPage.jsx`）：`browser_headless` 未取反（`!!cfg` 写回原值）——改为 `!cfg.browser_headless`
- **P1-3 批量任务面板打开即崩**（`ChatPanels.jsx`）：`{file}` 引用未定义变量——改为字面量 `{'{file}'}`
- **P1-4 Composer 打断挂起死代码**（`Composer.jsx`）：`if (!v || busy) return` 前置短路使"busy 时发送即打断挂起"分支永不执行——删除 busy 短路，恢复设计行为
- **P1-5 参数对象渲染崩溃**（`ToolCard.jsx`）：参数值为对象时 `String(v)` 长度 ≤26 走原值分支，React 抛 "Objects are not valid as a React child"——无条件 `String(v)`
- **P1-6 插件页缺字段崩溃**（`PluginsPage.jsx`）：`p.permissions.tools.length` / `files.length` 与详情弹窗 `d.tools/skills/workflows/files` 均无空数组防御——统一 `|| []`
- **P1-7 停止被误报为失败**（`ChatPage.jsx`）：catch 未区分 `AbortError`（修复 P0-1 后用户停止将走进 catch 弹"⚠️ 发送失败"）——`AbortError`/code 20 直接 return
- **P1-8 localStorage 崩溃面**（`ChatPage.jsx`）：`whaletalk.webSearch` 读写无 try/catch，隐私模式下 `useState` 初始化器抛 SecurityError 首帧崩溃——套 try/catch 给默认值
- **P2 批量**：ChatPage rAF 清理（防卸载后 setState/多冒半帧）、webSearch 编辑重发 busy 一律拦截、key_hint 短密钥整体打码；Composer auto_send 清附件 + 加载 effect alive 守卫；ttsUtil 死代码收敛、`playTestTone` blob URL 泄漏、`primeAudio` 过早置位；exporters `esc` 补引号转义；ContextPanel 硬编码计数改动态 + 缺字段防御；Pages 域卡片 `d.tools` 防御；FirstRunPage batch_done 同步 `failedKeys`（重试失败项不再空跑）；PromptsPage 保存剔除 UI 私有 `tagsText` 字段；BrainBlock 快照版本号统一 `String()` 比较；SessionList 拖拽卸载兜底清理全局监听；App `toggleQuiet` 副作用移出 updater

### 回归
- 前端：`npm run typecheck`（tsc --noEmit）✅ · 三套件（longTextUtil / apiStreamChat / markdownRender）✅ · `npm run build`（vite）✅
- 后端：pytest **102 passed**；四门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）

## v3.8.3（未发版追加）—— 🧪 A6 执行链路测试固化（tests/test_run_capture.py）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。A6 抽 `_run_capture` 后，五个执行工具（run_python / run_command / run_lint / run_tests / pip_install）的执行路径此前仅靠临时冒烟脚本覆盖，本轮固化为正式 pytest 用例，防止后续改动回归。

### 变更
- 新增 `tests/test_run_capture.py` **22 用例**：`_run_capture` 六条路径（成功 / stderr 合并 / 非零退出 / 超时 kill 进程树 / 截断标记 / cwd 生效）+ 五工具参数校验与统一执行路径（成功/无输出/错误堆栈/超时文案/超长拦截/空参、退出码透传、blacklist 命中拒绝、pytest 单文件、ruff 优雅降级、pip 选项注入与非法字符拦截）
- 测试导入顺序备忘：必须**先 `import deepseek_client`**（顶层完整构建六层注册表并加载 agent_tools），直接 `from agent_tools.tool_code import ...` 会触发 `__init__` 循环导入报 `TOOLS 顺序表含未注册工具`

### 回归
- pytest **102 passed**（80 原有 + 22 新增）；四门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）

## v3.8.3（未发版追加）—— 🧹 收尾批次：返回契约统一（A1）+ 公共执行辅助抽取（A6）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。对 C 系列遗留项的收尾：工具返回契约全库核对归一 + `tool_code.py` 五处重复的「spool 输出 + 超时 kill + 截断」内联模式收敛为单一公共辅助。

### 变更
- **A1** 返回契约统一：`daily_brief` 失败返回补 `错误：` 前缀（`简报生成失败` → `错误：简报生成失败`，与其余工具失败前缀一致）；全库 AST 扫描确认其余疑似裸文案（~103 处）均为嵌套辅助函数内部返回 / `return None` 分支，非工具契约出口，无需改动
- **A6** 抽 `_run_capture` 公共执行辅助（`agent_tools/tool_code.py`）：统一「`SpooledTemporaryFile` 1MB 限流防 OOM + 超时 `_kill_tree` 进程树 + 抛 `TimeoutError(timeout)` + 头部截断 `[输出已截断]` + `CREATE_NO_WINDOW` + 可传 `cwd`」；`run_python` / `run_command` / `run_lint` / `run_tests` / `pip_install` 五工具全部改走该辅助，删除各函数内联副本（净 −80 行重复代码），超时/截断/无输出文案行为不变

### 回归
- pytest **80 passed**；四门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）；前端三套件（longTextUtil / apiStreamChat / markdownRender）+ `tsc --noEmit` 全过；A6 定向冒烟 **10/10**（五工具成功/失败/无输出/退出码路径 + `_run_capture` 超时 kill、截断标记、pip 选项注入拦截）

## v3.8.3（未发版追加）—— 🔧 设计/逻辑/能力三层优化批次（D1-D4 + L1-L8 + C1-C8 共 16 项）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。对全部 135 工具做三层审查后的一次性修复批次：设计缺陷（返回值格式统一/读操作留痕/进程间文件锁/参数校验收敛）+ 逻辑短板（输出相似度升级/记忆近重复合并/SQL 强制 LIMIT 与超时/写操作行数保护/进程内增量索引/批量替换/编码探测/权限分级）+ 能力缺口（HTML 正文提取/Excel 追加多表/图表多系列与字体探测/实时搜索多源/下载校验和/Webhook 签名/点击轮询等待/桌面通知静音时长）。

### 变更
- **D1** 工具返回值格式统一：成功/失败前缀规范化；**D2** 读操作调用留痕（audit）；**D3** 关键文件进程间文件锁；**D4** `shared.clamp_int` 参数钳制收敛
- **L1** `verify_output` 相似度升级（difflib）；**L2** `write_memory` 近重复合并（difflib ratio≥0.85 + 数字集合冲突 ×0.5 强惩罚 + 实体别名归并）；**L3** `database_query` 强制 LIMIT（`db_utils.force_limit` 剥尾注释）+ SQLite 15s 语句超时（`set_progress_handler`）；**L4** `database_execute` 写操作行数保护（`DB_EXECUTE_MAX_ROWS=10000`，预览超限拒绝，无 WHERE 的 UPDATE/DELETE 入口拒绝）；**L5** `search_local` 进程内增量索引（mtime/size 零 IO 命中，单次刷新预算 200 文件，>512KB 不索引，>64KB/400 行截断实时补扫）；**L6** `edit_file` 批量替换 `replacements` 参数（JSON 数组，单项不匹配跳过）；**L7** `read_file` 编码探测（BOM→UTF-8→GB18030→BIG5→latin-1，非 UTF-8 追加 `[编码：xxx]` 提示）；**L8** RPA 只读操作（rpa_screenshot/rpa_screen_size）降级不入审批，写类仍双清单
- **C1** `fetch_url` HTML 正文提取（纯标准库：剔除 script/nav/footer 等噪音块 + 块级标签换行 + 实体解码，JSON/纯文本原样，过短回退）；**C2** `write_excel` 追加模式 `mode=append` + 多表 `sheets` 参数（dict 行/数组行类型保留）；**C3** `chart_data` 多系列（`[{"name","data"}]`，调色板 + legend）+ 跨平台中文字体探测（Windows/macOS/Linux）；**C4** `search_realtime` 多源（hn/github/bilibili/stackoverflow，v2ex 因网络不可达换 B站热门，均实测连通）；**C5** `download_file` 可选 `expected_sha256` 下载后校验（不匹配删文件报错）；**C6** `send_webhook` HMAC-SHA256 签名（`X-Timestamp`+`X-Signature` 头，配置支持 `{"url","secret"}` 对象）；**C7** `rpa_click` 点击前等待（`wait_sec` 延迟 / `wait_pixel` 像素颜色轮询超时不点击）；**C8** `notify_desktop` 静音 `silent` + 时长 `duration`（Toast XML audio/duration 注入）

### 回归
- pytest **80 passed**；四门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）；前端三套件（longTextUtil / apiStreamChat / markdownRender）+ `tsc --noEmit` 全过；冒烟 29 项全过（本轮 8 个改动工具注册/签名/schema 逐项核对 + run_workflow 注入回归 + 路由/入口导入）

## v3.8.3（未发版追加）—— 🧩 P0-1 巨石拆分收官（第三~八批，117 工具全部迁入 agent_tools/）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。一次性规划 + 连续执行剩余全部批次，P0-1 拆分路线收官：`deepseek_client.py` 由 13,115 行瘦身至 **4,484 行**（−8,631），主文件仅剩「共享基建 + 六层注册表 + 薄 facade」。

### 变更
- **新增 8 个域模块（117 工具）**：
  - `tool_docs.py`（📊 数据与文档，19）：database_query_mysql / database_query_postgres / read_excel / epub_read / mobi_read / doc_read / msg_read / archive_list / write_excel / chart_data / database_query / database_execute / pdf_extract / pdf_create / docx_read / pptx_read / secret_store / kv_store / create_doc
  - `tool_web.py`（🌐 浏览器与网页，14）：fetch_url / download_file / search_web / search_github / search_realtime / browser_navigate / web_screenshot / net_diagnose / fetch_url_smart / rss_fetch / webdav / call_api / track_web / **fetch_blocked**（保留字冲突，实现名 `_run_fetch_blocked`，审计/迁移门禁内置别名映射）
  - `tool_code.py`（💻 编程与执行，15）：run_python / run_command / run_lint / run_tests / verify_project / project_scaffold / dev_plan / get_status / project_map / find_symbol / code_lookup / write_code_project / pip_install / subagent_run / verify_output
  - `tool_files.py`（📁 文件与进程，17）：read_file / write_file / edit_file / list_dir / search_local / clipboard_get / clipboard_set / delete_file / archive_files / extract_archive / list_snapshots / restore_snapshot / batch_rename / start_process / stop_process / list_processes / environment_info
  - `tool_brain.py`（🧠 记忆与定时任务，14）：write/read/delete/update_memory / self_profile / query_memory_graph / knowledge_index / knowledge_search / schedule_task / list_schedules / cancel_schedule / task_checkpoint_save / task_checkpoint_load / run_workflow
  - `tool_msg.py`（📧 邮件与消息，10）：send_email / publish_draft / send_webhook / im_send / telegram_poll_updates / read_email / email_summary / agent_mail / run_wechat_writer / daily_brief
  - `tool_system.py`（🔧 系统与项目，12）：watch_files / recall_session / project_info / read_project_file / create_evolution / self_evolve / verify_files / git_tool / notify_desktop / app_manage / usage_report / **create_plugin**
  - `tool_desktop.py`（🖱 桌面与视觉语音，18）：rpa_screen_size / rpa_click / rpa_type / rpa_hotkey / rpa_move / rpa_scroll / rpa_screenshot / screen_find_click / vision_loop / tts_save / tts_speak / tts_stop / speech_to_text / voice_chat_loop / image_generate / qrcode / media_ffmpeg / team_run
- **运行时注入配置动态化**：迁移后域模块不再对 `WORKING_DIR` / `KV_CACHE_DIR` / `SECRETS_FILE` / `MEMORY_FILE` / `MEMORY_ENABLED` / `EVOLUTIONS_DIR` / `PLUGIN_PATHS` / `EMAIL_CONFIG_FILE` 等 36 个可变配置做值绑定 import，一律 `import deepseek_client as _dc` 属性访问——main / api_server / 测试注入新值后**立即生效**（修复了值绑定导致注入失效的回归）
- **`agent_tools/__init__.py`**：聚合 11 个域模块 `import *`，`__all__` 覆盖全部 117 个拆分工具名（`dc.kv_store` / `dc.create_plugin` / `dc._run_fetch_blocked` 等旧访问路径不变）
- **主文件工具定义清零**：`@tool` / `register_tool` 装饰的工具函数全部迁出，主文件 AST 扫描 0 个残留

### 回归
- `tests/test_tool_split.py` 扩展 7 用例（共 17 用例）：全量 117 工具 re-export + 归属断言（逐工具 `__module__` 匹配域模块）+ 六层完整性（135 = TOOLS/ORDER/CALL_MAP）+ `fetch_blocked` 别名实现 + **主文件无工具定义 AST 断言** + 各域代表性工具参数校验分支（不联网/不依赖三方库）
- pytest **80 passed**（74 原有 + 6 新增）；四门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）；前端三套件（longTextUtil / apiStreamChat / markdownRender）全过；修复 `test_quiet_mode.py` 模块级 stub 未恢复的隔离瑕疵（末尾归还 `self_profile` 真实实现）

## v3.8.3（未发版追加）—— 🧩 P0-1 巨石拆分第二批（媒体/文档域）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。P0-1 路线第二批：把「🎨 媒体与图像」域的 10 个工具从 `deepseek_client.py` 迁入 `agent_tools/tool_media.py`，复用首批验证的「共享符号梳理 + 门禁护航」拆分模式。

### 变更
- **新增 `agent_tools/tool_media.py`**（🎨 媒体与图像，10 工具）：`image_process` / `ocr_image` / `image_understand` / `screen_capture` / `screen_see` / `chart_read` / `screenshot_to_html` / `debug_screenshot` / `scan_read` / `image_batch`——装饰器 + 函数体原样迁出；顶层 `from-import` 依赖符号：deepseek_client（`VISION_MODEL` / `IMAGE_EXTENSIONS` / `get_active_client` / `is_vision_model` / `_detect_image_mime` / `_safe_stream` / `_capture_screen_png`）+ security（`_safe_url`）+ shared（`OCR_IMAGE_PS`）+ permissions，均位于主文件导入点之前（加载顺序契约）
- **`deepseek_client.py` 薄化 −588 行**（13,703 → 13,115）：主文件保留视觉闭环辅助符号 `_capture_screen_png` / `_extract_image_path` / `_IMAGE_FILE_PATH_RE` / `_IMAGE_PATH_TRAIL` / `_IMAGE_PRODUCING_TOOLS`（vision_loop / RPA 自查 10829/10873/10929 与进化审核 12924/12927 仍直接调用），域模块经 re-import 复用
- **`agent_tools/__init__.py`**：聚合 `from .tool_media import *`，`__all__` 扩展至 14 工具名（`dc.image_understand` 等旧访问路径不变）

### 回归
- `tests/test_tool_split.py` 扩展 4 用例（共 10 用例）：媒体工具 re-export + 归属 `agent_tools.tool_media`、六层完整性、视觉辅助符号保留在主文件、参数校验分支行为回归（不依赖 PIL/网络）
- pytest **74 passed**（70 原有 + 4 新增）；四工具门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）；进程内冒烟确认 TOOLS 仍 135、媒体 10 工具六层同源、`image_generate`/`qrcode` 等仍归属主文件

## v3.8.3（未发版追加）—— 🧩 P0-1 巨石拆分首批（agent_tools/ 域模块）

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。P0-1 路线的第一批落地：把 `deepseek_client.py`（13,889 行巨石）的工具定义按域拆出，建立可复制、门禁护航的拆分模式。

### 变更
- **新增 `agent_tools/` 运行时工具域包**：`tool_basic.py`（🔧 系统与基础：`get_date`/`get_weather`）、`tool_data.py`（📊 数据与文档：`read_csv`/`write_csv`）——装饰器 + 函数体从主文件原样迁出，顶层 `@tool()` 注册；`__init__.py` 聚合并显式 `__all__` re-export 工具名，**`dc.get_date` 等旧访问路径不变**（外部仅经 `TOOL_CALL_MAP` 动态调用，无业务代码直接依赖）
- **`deepseek_client.py` 薄化 −187 行**：保留全部共享基建（常量/辅助/import 别名）+ `_TOOL_ORDER`/`_GROUP_ORDER`/`_HINT_ORDER` 顺序常量 + 六层构建；在共享基建定义完成后、六层构建前执行 `from agent_tools import *`（加载顺序契约：域模块顶层 `from deepseek_client import WEATHER_TIMEOUT` 可安全解析）
- **`toolkit.rebuild_layers` 支持多文件**：`rebuild_layers(source_text, *extra_sources)`——@tool/register_tool 跨文件收集，顺序常量只从主文件顶层读取（门禁的 AST 重建与实跑等价）
- **三门禁多文件适配**：`audit_tools.py`（函数签名收集 + 六层重建均扫主文件 + `agent_tools/`）、`island_check.py`（`defined` 函数集合同样多文件）、`validate_tools.py`（六层重建传多文件）
- **`WhaleTalk.spec`**：`hiddenimports` 增加 `collect_submodules('agent_tools')`——PyInstaller 无法静态发现 `import *` 的子模块，不收集则打包后工具注册缺失

### 回归
- 新增 `tests/test_tool_split.py`（6 用例）：re-export 可见性、六层完整性（TOOLS/GROUPS/PHRASES/PREACTIVATE + CALL_MAP 指向同一函数对象）、行为回归（get_date 日期格式 / get_weather 参数校验分支 / CSV 往返）、`rebuild_layers` 多文件重建与运行时六层**顺序级一致**
- pytest **70 passed**（64 原有 + 6 新增）；四工具门禁全绿（audit `--strict` error 0 / validate 135 全链路 / island 135×9 层无孤岛 / check_docs 135 工具 · 79 路由 · 3.8.3）；进程内冒烟确认 TOOLS 仍 135、`write_csv` 归属 `agent_tools.tool_data`、CALL_MAP 指向同一函数对象

## v3.8.3（未发版追加）—— 🛡 P1-5 安全默认值落地

**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3）。将「初始即完全智能（零审批）」反转为「安全默认（对话模式 + 高危审批）」。

### 变更
- **`config_defaults.full_auto` 默认 `True → False`**：新装用户初始为 💬 对话模式，不再零审批；老用户 config.json 显式值不受影响
- **`permissions.DEFAULT_PERMISSIONS.approval_actions` 预填 21 项高危动作**（run_command / run_python / pip_install / delete_file / batch_rename / extract_archive / restore_snapshot / send_email / database_execute / start_process / stop_process / write_code_project / publish_draft / create_plugin / rpa_* 六项）——blacklist 模式下清单内动作弹审批确认，**此前默认为空导致审批空转**；v1→v2 迁移路径同步获得该安全基线
- **`api_server._config_reset`**：不再强制保留 `full_auto=True`，恢复默认 = 回到安全默认，并同步权限模块 FULL_AUTO
- **前端**：`App.jsx` 初始 `mode` 由 `task` → `dialog`（启动后仍从后端读真实模式覆盖）；`FirstRunPage` 首次启动向导底部新增「🛡 安全默认已启用」确认说明（高危操作需确认、可随时切任务模式）

### 回归
- 新增 `tests/test_safety_defaults.py`（10 用例）：默认值断言、approval_actions 高危预填与低危不打扰、blacklist 清单内走审批/清单外放行、FULL_AUTO 跳过审批、审批拒绝拦截、`_config_reset` 回安全默认、前端初始 mode 与向导说明静态检查
- pytest **64 passed**（54 原有 + 10 新增）；前端 `npm test` / `npm run typecheck` / `npm run build` 全绿；四工具门禁（audit/validate/island/check_docs）全绿；进程内冒烟确认默认 `mode=dialog / full_auto=False`

## v3.8.3（未发版追加）—— 🧹 P2 打磨批次（P2-1 ~ P2-8 全部落地）

在 v3.8.3 基础上的低优先级打磨项全量收敛，**版本号不变**（`config_defaults.VERSION` 仍为 3.8.3），涉及后端重构 + 前端优化 + 文档/门禁配套。

### 后端
- **P2-8 `do_POST` 路由表化**：829 行 if/elif 链收敛为**轻量路由表 + 装饰器**。`@_post_route(matcher)` 在端点方法处就近注册（exact/set/pre 三种 matcher），`_POST_ROUTES` 顺序即优先级；`do_POST` 仅 14 行（鉴权 → 去前缀 → 查表 → `getattr` 分发 → 404 兜底）。51 条路由 / 51 个 `_p_*` 方法，经行为等价验证（169 路径 0 不一致、51 方法体逐行一致）后写回；`tools/check_docs.py` 端点统计兼容新装饰器写法；新增 `tests/test_api_routes.py`（8 用例）锁定路由表结构与查表行为，防止回退内联 if/elif
- **P2-3 大脑血缘图真 LCA**：`brain_api.py`/`brainkit.py` 由版本号集合交集启发式改为存完整血缘图求真 LCA
- **P2-4 `self_model` 双来源优先级标记**：静态模板与 LLM 校准不再互相覆盖

### 前端
- **P2-1 数学公式轻量排版**：自研零依赖渲染（`mdMath.js`）
- **P2-2 vite proxy 统一相对路径**：`vite.config.js` 配 `server.proxy`，dev/prod 拓扑一致
- **P2-6 `Inline` 组件加 `React.memo`**：长文重复解析消除
- **P2-7 前端 `catch` 静默吞错加告警**：各组件 `catch {}` 至少 `console.warn`

### 其他
- **P2-5 非 Windows 免密不可用补文档**（`SECURITY.md`）
- 全量回归：pytest **54 passed**（46 原有 + 8 新增路由用例）、前端 `npm test`/`npm run typecheck` 通过、四工具门禁（audit/validate/island/check_docs）全绿

## v3.8.3（2026-08-31）—— 🧘 纯净对话：一键关闭整套个性能力

新增「纯净对话」总开关——AI 随时挂着「大脑」（长期记忆 + 核心自我状态 + 鲸语大脑上下文三路注入），用户想安静执行一段不被打扰的对话时，记忆/大脑的存在可能干扰最终结果。现在一键即可让 AI 以全新姿态应答。

### 三路个性上下文（此前只有一路能关）
- **长期记忆**（`memory.json` 最近 6 条事实注入）——已有 `memory_enabled` 开关（设置 → 高级 → 🧠 长期记忆）
- **核心自我状态**（`self_profile` 跨会话连续自我注入）——**此前无条件注入、无开关**
- **鲸语大脑上下文**（`brain_context` 身份/断点/进行中目标/近期记忆 Top4 注入）——**此前无条件注入、无开关**

### 新能力
- **「纯净对话」总开关**（对话页 header 模式切换旁，随时一键切换；设置 → 通知与安全 → 🧘 纯净对话 双入口共享同一状态，localStorage + config.json 双持久化）
- 开启后**注入全停**：三路个性上下文（长期记忆/核心自我/大脑）全部不注入，AI 只带基础系统提示，以全新姿态应答
- 开启后**回写全停**：对话结束不再自动提炼写入长期记忆（`_chat_harvest` 跳过）
- 与既有开关正交：`memory_enabled` 只管记忆一路，`quiet_mode` 是总闸；任务模式同样生效

### 实现
- `config_defaults` 新增 `quiet_mode: False` 默认配置；`VERSION → 3.8.3`
- `api_server._chat_kwargs` 透传 `body.quiet_mode`（请求级覆盖，body 优先、cfg 兜底）
- `api_server._inject_system_messages` 增加 `quiet_mode` 参数：开启时跳过记忆/自我/大脑三路注入（关闭时保持原行为）
- `api_server._handle_chat`：`quiet_mode` 时跳过 `_chat_harvest` 对话回写（流式路径本就无回写，只需注入门控）
- 前端：`App.jsx` 挂全局 `quietMode` state（localStorage `whaletalk.quietMode`）双入口共享；`ChatPage.jsx` header 加「纯净对话」开关 + 发送 body 带 `quiet_mode`；`SettingsPage.jsx` 通知与安全页加「🧘 纯净对话」Toggle（联动保存 `quiet_mode` 配置）；`api.js` `streamChat` 解构 + 请求体补 `quiet_mode`（吸取 v3.8.2 静默丢字段教训，三处一致）

### 测试
- 新增 `tests/test_quiet_mode.py`（15 组断言）：开启后三路全停、关闭时正常注入、`memory_enabled` 与 `quiet_mode` 正交、`_chat_kwargs` body/cfg 优先级、任务模式同样生效
- `apiStreamChat.test.mjs` 新增 4 组 `quiet_mode` 透传断言（共 13 组全绿）
- vite build 通过；pytest 既有用例全绿

## v3.8.2（2026-08-31）—— 🐛 修复联网开关失效：web_search 字段在 api 层被静默丢弃

**症状**：对话模式打开「联网搜索」开关后，AI 仍回答「我的知识截止日期是 2024 年 7 月，无法获取实时信息」——开关看似生效（UI 点亮）但实际未起作用。

**根因**：`ChatPage.jsx` 已把 `web_search: chatMode === "dialog" && webSearch` 传入 `api.streamChat()`，但 `webui/src/api.js` 的 `streamChat` **解构参数列表与 `JSON.stringify` 请求体都遗漏了 `web_search` 字段** → 参数被静默丢弃，后端 `_chat_kwargs` 读不到开关状态（回退默认 `False`），`pure_chat` 分支不注入搜索工具，模型自然回答「没有联网能力」。v3.8.1 测试覆盖了后端注入逻辑，但前端字段透传层无测试，漏洞漏网。

**修复**：
- `webui/src/api.js`：`streamChat` 解构新增 `web_search` 参数，请求体 `JSON.stringify` 补上 `web_search`（保持与 `tools_enabled` 一致的 camelCase→snake_case 透传约定）
- 新增 `tests/apiStreamChat.test.mjs`（9 组断言，mock fetch + localStorage 直测 `streamChat`）：`web_search:true/false` 原样进请求体、未传时不带字段、`toolsEnabled→tools_enabled` 映射不回退、SSE 事件（reasoning/content/done）正常分发——**锁定请求体字段透传，杜绝同类静默丢字段**

### 验证
- 前端测试全绿：`apiStreamChat` 9 组 + `longTextUtil` 8 组 + `markdownRender` 36 组
- 端到端实测（对话模式 + `web_search:true`）：模型连续调用 `search_realtime`（Hacker News）与 `search_web`（中文新闻聚合），返回真实当日新闻（日本第 23 轮核污染水排海 / 上合组织比什凯克峰会 / 美军袭击伊朗拉腊克岛等），`vite build` 通过

## v3.8.1（2026-08-31）—— 🌐 对话模式联网搜索：实时信息一键开启

对话模式新增「联网搜索」开关——纯对话也能搜到最新信息（天气/新闻/行情/网页/文献），**大幅减弱幻觉、扩展能力边界**。

### 新能力
- **对话模式「联网搜索」开关**（header 模式切换旁，仅对话模式显示，绿色圆点指示状态，localStorage 持久化）：开启后，对话模式的请求注入 `search_web`（Bing+360+DuckDuckGo 聚合）+ `search_realtime`（Hacker News 实时热点）两个**纯搜索只读工具** + 联网使用提示（实时/事实类问题先搜再答、信息不足可换词翻页、搜索失败如实说明不编造）
- **克制注入**：仅注入联网搜索工具，**不引入其余 100+ 工具**——对话模式保持纯粹；工具卡片展示/流式安全全部复用既有能力（search_web 结果如标题/链接/摘要实时显示在对话流）
- **任务模式不受影响**：任务模式本就含全部工具，开关不向其注入任何额外工具

### 实现
- `deepseek_client.chat()` 新增 `web_search` 参数；`pure_chat` 分支开启时注入 `WEB_SEARCH_TOOLS` + `WEB_SEARCH_HINT`（不写回历史，仅本轮生效）
- `api_server._chat_kwargs` 透传 `body.web_search`（前端 → 后端全链路）
- `config_defaults` 新增 `web_search: False` 默认配置
- 前端 `ChatPage.jsx`：联网开关 state（持久化 `whaletalk.webSearch`）+ header UI + 发送 body 带 `web_search`（仅对话模式发送）；`app.css` 新增开关样式（绿色点亮动效）

### 测试
- 新增 `tests/test_web_search.py`（8 组断言，mock SDK 流式层真实调用 `chat()`）：只注入联网工具、注入提示、对话流正常、纯对话默认不传 tools、工具不可用优雅降级、任务模式不受影响/不额外注入
- pytest 28 用例回归全绿；前端 vite build 通过（vite 8.2.2）

## v3.8.0（2026-08-31）—— 🚀 世界级 Markdown 渲染器：所见即所得

手写渲染器全面升级为「解析器 + 渲染器」分离的世界级架构——AI 长回复里的一切格式（嵌套列表/表格对齐/代码高亮/任务框/折叠/脚注/公式/删除线/高亮）**完整还原、所见即所得**。

### 新架构：三层纯数据管线（零依赖 · 流式安全）
- **`webui/src/mdParser.js`（块级 AST）**：标题 1-6 / 段落 / **嵌套列表缩进树**（无限层级）/ **任务列表**（`- [x]`）/ **嵌套引用**（`>` 层次）/ **表格对齐**（`:---`/`:---:`/`---:` → 左/中/右）/ 代码围栏（```` ``` ```` 与 `~~~`，`lang="math"` 走数学块）/ **details 折叠**（`<details><summary>`）/ 脚注定义 / 分隔线；未闭合围栏产出 `code-open` 供流式延迟
- **`webui/src/mdInline.js`（行内 tokens）**：粗体/斜体/粗斜体/删除线 `~~…~~`/高亮 `==…==`/上标/下标/行内 code（单双反引号）/行内公式 `$…$`/图片/链接/自动链接（裸 URL/尖括号/邮箱）/脚注引用/转义，**任意嵌套组合**（深度上限 5，防栈溢出）；每层递归独立 RegExp 实例，杜绝共享 `lastIndex` 死循环（历史 OOM 根因）
- **`webui/src/mdHighlight.js`（零依赖语法高亮）**：js/ts/jsx/tsx/python/bash/shell/json/sql/html/xml/css/c/cpp/java/go/rust/yaml/toml 等 20+ 语言，规则顺序化（注释/字符串 > 数字 > 关键字 > 内建 > 类型 > 属性），**输出整体转义**后注入（SSR 验证零 HTML 泄漏）
- **`components/Markdown.jsx` 重写**：消费 AST 渲染 React DOM——嵌套 `<ul>/<ol>`、任务 checkbox、嵌套 `<blockquote>`、`<details>`、对齐感知表格（表头/单元格均走行内渲染）、代码块带语言标签 + 一键复制 + 语法高亮、脚注锚点互链、数学块；全部文本先解析为纯数据再渲染，杜绝 HTML/`javascript:` 注入

### 修复与加固
- **历史缺陷修复**：表格单元格、表头、列表项、引用内、折叠区内全部接入行内渲染（`code`/`bold`/链接在任意位置生效）
- **流式安全保持**：`deferCode=true` 时未闭合代码围栏跳过渲染，流结束后由父组件补齐；未闭合标记原样输出不吞内容
- **安全边界**：`<script>` 注入转义可见、`javascript:` 链接白名单拒绝（SSR 断言锁定）

### 测试（node 直跑全绿）
- `tests/markdownRender.test.mjs` 重写为 **36 组断言**：多表格共享引用回归（2 表格/7 行/内容完整性）+ 全类型渲染（标题/行内全家族/表格对齐/嵌套列表/任务框/引用/折叠/高亮/数学/脚注/分隔线）+ 流式安全 + 空输入 + 注入防护 + `javascript:` 拒绝
- **测试基建升级（vite 8 兼容）**：`tests/ssrRender.mjs` 用 vite ssr build 把组件打包为 ESM（react 保持 external）再原生 import 渲染——绕开 vite 8 `ssrLoadModule` 内联求值 CJS 导致的双实例问题（`Invalid hook call`）
- `longTextUtil` 8 用例回归全绿；仓库 pytest 回归不涉及（纯前端）

### 三主题适配
- `theme.css` 每主题新增 8 个 `--hl-*` 高亮变量（关键字/字符串/注释/数字/函数/类型/属性/标签），代码块恒为深底、亮色系保证对比度
- `app.css` 新增：嵌套列表、任务框、details 折叠箭头动效、脚注、数学块、mark 高亮、图片圆角等样式

## v3.7.3（2026-08-31）—— 🛠 表格渲染修复：多表格共享引用致整段消失

### 修复（P0 · 聊天消息渲染排版）
- **多表格内容整段消失**：Markdown 渲染器把多组表格的 `<Table rows={rows}>` 全部绑定到同一个 `rows` 数组引用，flush 时 `rows.length = 0` 清空共享数组，React 实际渲染时所有表格读到空数组 → 长回复里**所有表格渲染为空 `<table>`，内容完全不可见**（v3.0.0 起的历史缺陷；v3.7.2 解除模型长文本包装后，长回复中的表格集中暴露此问题）
- **修复**：`webui/src/components/Markdown.jsx` 每个 Table 渲染前对 `rows` 做 `rows.slice()` 快照复制，各表格互不串扰
- **顺带**：表格单元格 `<td>` 接入行内渲染（反引号 code/加粗/链接生效），与正文样式一致，不再显示字面反引号

### 测试
- 新增 `webui/tests/markdownRender.test.mjs`（SSR 真实渲染回归：多表格数量/表格行数/行内容完整性/列表/标题 5 组断言），node 直跑全绿
- `longTextUtil` 8 用例、仓库 pytest 28 用例回归全绿；vite 构建产物更新为 `index-CFMw110d.js`

## v3.7.2（2026-08-31）—— 📜 长文本渲染修复：模型包装格式解除

### 修复（P0 · 聊天消息渲染排版）
- **模型长文本包装导致排版崩溃**：部分大模型（DeepSeek 长文本生成路径）对超长回复会回带 `@long-text:"..."` 元信息前缀 + `<long_text_quote>...</long_text_quote>` 包裹的 JSON 消息链。前端原先将其当普通文本渲染，JSON 内转义符 `\n` 无法还原为真实换行，导致**表格整段消失、列表退化为裸点、加粗失效**——长回复"部分内容渲染不出来"
- **新增 `webui/src/longTextUtil.js`（`unwrapLongText`）**：渲染前解除包装——优先提取包裹内 JSON 消息链「最后一条 assistant」的 `content`（支持数组/单对象/`{messages:[...]}`/非规范 JSON 对象裸拼，含 `\n` `\"` `\\` `\u` 转义还原）；无法解析时剥标签与前缀保留正文；干净文本原样返回零副作用
- **接线四层**：`Markdown.jsx` 渲染前统一解除（实时流式/历史会话/文件预览全覆盖）；`ChatPage.buildMessageChain` 存档与请求历史解除（不再把包装垃圾写进会话/回传模型）；`Message.jsx` 复制与朗读解除（复制得到可用正文、朗读不读 JSON 壳）
- 修复后与真实落盘内容**逐字节一致**（端到端验证：5392 字符原样还原，12 标题/157 表格行/10 列表项/13 加粗全可渲染）

### 测试
- 新增 `webui/tests/longTextUtil.test.mjs`（8 用例：单行 JSON 包装/美化数组/裸 JSON/非 JSON 剥壳/流式半截/空值透传/单对象），node 直跑全绿
- 仓库 pytest 28 用例回归全绿；vite 构建产物 `index-Cp3GQMPt.js` 已上线（服务端实测返回新哈希）

## v3.7.1（2026-08-31）—— 🛡 进化防瞎闸：四层验证链 + 代码结构定位

### P0 · 自我进化验证链升级（防「瞎进化」核心）
- **四层验证闸**：`self_evolve` 验证从「lint + 测试」升级为「py_compile 语法编译 → ruff lint → import 冒烟 → pytest」串行闸，任何一级失败立即回滚，杜绝「改完就以为成功」
- **import 冒烟**：改动涉及的可导入模块必须能被独立子进程导入（抓未定义引用/循环导入/初始化错误）
- **pytest 全量回退**：改动无测试文件时自动跑仓库 `tests/` 全量——进化从此不得破坏既有回归（防「改了 A 炸了 B」）

### P1 · 自举回归套件（tests/）
- **tests/ 目录建立**：`test_registry.py`（工具注册表六层一致性核心断言：TOOLS/TOOL_CALL_MAP/TOOL_GROUPS/BUILTIN/ACTION_TOOLS/schema/可调用性）+ `test_evolve_guard.py`（进化闸函数与回滚语义：编译/冒烟/测试跳过逻辑、create_evolution 分支隔离、self_evolve 坏补丁回滚与好补丁保留分支）+ `test_code_lookup.py`
- 套件 28 用例全绿（venv pytest 9.1.1）；`_evolve_tests` 从「空转」变「有效」

### P2 · 编程能力增强
- **新增 `code_lookup` 工具**：AST 级代码结构定位（def 定义/class 类/call 调用点/import 导入来源，返回「文件:行号 摘要」），改代码前先查定义与调用点，避免改 A 炸 B；已入默认启用集（BUILTIN_TOOL_NAMES）
- 新增工具全链路注册：TOOLS(135)/TOOL_CALL_MAP/TOOL_GROUPS/_TOOL_ACTION_PHRASES/_PREACTIVATE_HINTS/_TOOL_DOMAIN，三大门禁全过（audit/validate/island 零孤岛）

### 修复
- `code_lookup` import 分支误遍历 `ast.Global/Nonlocal` 的字符串 names（AttributeError 崩溃）→ 限定仅处理 Import/ImportFrom

## v3.7.0（2026-08-30）—— 🧠 大脑进化：从容器到会学习的灵魂

### P0 · 记忆系统重构
- **记忆结构化**：`memories/memory.jsonl`（id/ts/type/importance/tags/entities/relations/source/archived），旧 md 自动兼容读取；`remember_structured` 同文本去重
- **对话记忆自动入脑**（核心闭环）：deepseek_client `write_memory/update/delete` 与大脑记忆**双向同步**——对话中写的记忆自动进大脑，删改同步
- **语义检索**：本地 IDF 加权余弦 + 中文按字/双字 bigram 分词；`brain_context` 无查询按「重要度×最新」注入，有查询按相关性 Top-N（带 `[类型·重要度]` 标记）
- **前端记忆库可编辑**：新增/编辑/删除/★标记重要/搜索（`GET /v1/brain/memories` + `POST /v1/brain/memory`）

### P1 · 思考与自我
- **睡眠巩固**：`consolidate` 命令——低重要度旧记忆归档 + 同类型相似合并（本地版）；brain_api `consolidate_with_llm` LLM 提炼增强；前端一键巩固按钮
- **目标系统**：`goals.json`（add/list/update/delete/进度），**对话自动注入进行中目标**；前端目标管理区
- **动态自我模型**：`self-refresh` 用 LLM 基于真实工具能力+记忆+目标重写 knows/unknowns/limits（无 key 优雅跳过）
- **决策日志**：`decisions.jsonl`（决策/理由/预期/结果回执），`decision add/list/resolve` 命令

### P2 · 自动化闭环
- **对话回写**：chat 完成后台提炼「用户偏好/决定/事实」自动写记忆入脑（`auto_memory` 配置开关）
- **自动心跳 + 定时快照**：大脑守护线程（每 6h 心跳、每 24h 自动归档，密钥就绪才归档）
- **快照签名**：RSA 私钥签名 `.whale`（签名块追加文件尾），恢复/合并验签，篡改拒绝（`--force` 可强过）
- **快照 diff + 前端**：`diff` 命令（文件级 + 记忆/日志行级 + JSON 字段级）；指挥舱快照「对比」按钮；融合冲突裁决 UI（已有）

### P3 · 生态
- **大脑分享**：脱敏导出（身份+记忆精华，不含密钥）`whale_share.json`；导入并入记忆
- **多大脑**：`.brain_active` 持久化切换 + `brain-dirs/brain-switch`，指挥舱切换 UI（含分支/备份大脑）

### 修复
- `_read_snapshot_to_dir` 同名快照解包互相覆盖（路径哈希隔离）；`_query_get` 不存在改用 parse_qs；brain_api 缺 `import json`；`MEMORY_SOURCE_DIR` 未定义（import-memory 潜伏 NameError）

## v3.6.5（2026-08-30）—— 🐛 移除大脑初始化硬编码的示例记忆

- **问题**：`brainkit.py` 的 `cmd_init`（大脑初始化）硬编码写入一条「用户正在推进『博视』报价目录整理」的示例记忆——**任何新用户初始化大脑都会被自动导入**，且违反大脑自身「诚实：不假装记得没记过的事」原则。
- **修复**：初始化不再预置任何具体记忆，改为中性文案「大脑初始化完成，近期记忆为空，等待首次记录」；同时清理帮助文本中的业务示例（报价/博视 → 通用示例）。
- 已同步清理本机 `brain/memories/` 中已写入的示例记忆。

## v3.6.4（2026-08-30）—— 🐛 修复：桌面快捷方式无图标 / 指向旧路径

- **根因 1（无图标）**：`_create_shortcuts` 的 `$s.IconLocation = "path",0` —— 逗号在引号**外**，PowerShell 视为数组赋值被静默忽略 → 快捷方式永远用默认图标。修复为 `"path,0"`（逗号在引号内）。
- **根因 2（指向旧路径/未重建）**：`_shortcuts_exist` 只检查文件名存在，旧项目（DeepSeek_Assistant 时代）残留的同名快捷方式被误判"已就绪"→ 跳过重建，桌面图标指向旧目录。修复：校验 lnk 二进制**必须包含当前项目路径**（UTF-16LE/ANSI），不符即自动重建。
- 已验证：重建后桌面+开始菜单 lnk 均含 app.ico 与当前项目路径，`_shortcuts_exist` 判定正确。

## v3.6.3（2026-08-30）—— 📦 核心依赖全量盘点与对齐

- **AST 全量扫描**项目代码 import：实际使用 36 个第三方模块（+win32com 同包），**31 个核心已 100% 覆盖于 AUTO_INSTALL_DEPS，5 个大型可选（playwright/faster-whisper/piper/pyzbar/rarfile）在 HEAVY_DEPS，零遗漏**（动态 import 仅标准库）。
- **requirements.txt 重写对齐核心清单**：补入缺失的 9 个核心包（ebooklib/edge-tts/extract-msg/mobi/numpy/py7zr/pyautogui/PyMySQL/sounddevice），移除误入必装清单的大型可选（playwright/faster-whisper/pyzbar）——现在 `start.bat` / `pip install -r` 一次装齐全部核心，大小写归一后与 AUTO 31 项完全一致。
- README 更新依赖策略说明（核心全自动 + 大型可选按需装）。

## v3.6.2（2026-08-30）—— ⚡ 核心依赖启动全自动安装

- **核心组件零操作全自动**：首次启动向导加载后**立即自动安装全部核心依赖**（无需选择/点击）——纯进度展示（进度条 + 当前包 + 实时日志），装完**自动进入主界面**。
- 核心安装**有失败项时不自动进入**：列出失败清单，提供「↻ 重试失败项」（按 key 精确重试）与「仍要进入」；确保"装完才进程序"。
- 可选能力在向导页**只读展示**状态（✓ 已启用 / 未安装），进入后到「设置 → 可选能力」按需安装（不再参与首启自动流程）。
- `install_many` 的 `item_done` 事件新增 `key` 字段（失败项精确重试用）。
- 验证：item_done 带 key、batch_done 收尾、first_run 状态、构建通过。

## v3.6.1（2026-08-30）—— 🐛 修复：安装完成后自动进入 + 501 竞态

- **安装完自动进入**：批量安装结束（含部分失败）自动调用 complete + 进入主界面，无需再点「进入鲸语」；complete 失败时明确提示并可就地重试（不再静默吞错）。
- **修复 501 `Unsupported method ('{}GET')`**：根源为流式 NDJSON 响应无 `Connection: close`，连接收尾不明确，reload 的 GET 请求与残留字节粘连。修复：所有 NDJSON 流式端点（deps/install、deps/install_many、tts/setup_piper）显式 `Connection: close`；前端「进入」改为状态切换（去掉 reload 环节）。
- 验证：install_many 流式正常收尾（28 事件行）、complete ok、first_run 翻转全链路通过；构建通过。

## v3.6.0（2026-08-30）—— 🚀 首次启动依赖安装向导

- **新用户首次启动**：程序弹出**全屏依赖安装向导**（不再是"后台静默装、终端一行字"）——核心组件默认全部勾选、可选能力按需勾选，一键安装（NDJSON 流式进度：逐包进度条 + 实时日志），**安装完成才进入主界面**。
- **后端**：
  - 首次启动标志 `DATA_DIR/first_run_done`；`GET /v1/first_run`（是否首次 + 依赖全量清单）、`POST /v1/first_run/complete`（装完/跳过写标志）、`POST /v1/deps/install_many`（批量安装，NDJSON 流式，含 Piper 装后自动下模型）
  - `web_app.py`：首次启动软核心**不再后台静默装**（交由向导），二次启动缺失时仍后台补装
- **前端**：新增 `FirstRunPage.jsx` 全屏向导；App 启动检测首次状态，后端未就绪时轮询等待（硬依赖安装期间自动进入向导）；跳过/完成后刷新进主界面。
- 验证：三端点全流程实测（install_many batch_done ok / complete / first_run 翻转）；前端构建通过。

## v3.5.6（2026-08-30）—— 🐛 修复：Piper 可选能力安装失败

- **根因**：「可选能力 → Piper 本地语音」的 `pip` 字段是多包（`piper-tts[zh] g2pW sentence_stream unicode_rbnf` 空格分隔），
  但 `deps.py::pip_install` 把整串作为一个参数传给 `pip install` → pip 解析到空格后的包名即报
  `(after name with no version specifier) or end`，安装中断。
- **修复**：`pip_install` 将包名按空白拆分为**独立参数**一次安装（`pip install A B C D`），单包调用完全兼容；
  另加空包名防护。
- 验证：多包拆分/单包兼容/空包名单元测试通过；真实 pip 调用 4 包全部正确解析；`/v1/deps/install`（key=piper）
  全流程 NDJSON 验证 `done ok=True`（装依赖 → 自动下模型 → 就绪）。

## v3.5.5（2026-08-30）—— 🧩 Piper 语音并入「可选能力」

- Piper 本地语音从语音设置独立部署区**并入「🔌 可选能力」面板**（与浏览器自动化/语音转写等同级卡片）：
  - `HEAVY_DEPS` 新增「Piper 本地语音」项：pip 一次装齐 `piper-tts[zh] g2pW sentence_stream unicode_rbnf`
  - 安装完成后**自动下载中文语音模型 + g2pW 音素模型**（官方源超时自动回退镜像），全程 NDJSON 进度可见
- 语音设置页精简：移除「一键部署/仅下模型」大按钮与日志区，只保留语音相关配置（引擎选择、Piper 音色、模型下载小按钮）；未装 Piper 时提示引导至「可选能力」
- 验证：前端构建通过；HEAVY_DEPS 含 Piper 项；编译通过。

## v3.5.4（2026-08-30）—— 🛠 修复：首启依赖全自动安装中断

**问题**：首次启动自动安装（清华源）只装了几个包就停止，导致程序部分功能不可用。
**根因**（deps.py 安装链路三个缺陷）：
- `run_verbose` 无超时 + 阻塞读 stdout：某包 pip 下载卡住（pip 默认超时 15s×5 次重试，网络波动更久）→ 线程永久阻塞 → 后续几十个包全部不装
- `pip_install` 无 subprocess timeout：可无限挂起
- `install_many` 循环内无异常隔离：单包异常（如 TimeoutExpired）中断整个循环

**修复**：
- `pip_install`：显式 `--timeout 20 --retries 2`（pip 自身网络超时可控）+ 外层 subprocess 超时（300s/包）+ 失败自动重试 1 次
- `run_verbose`：独立 reader 线程逐行读 stdout（阻塞读不影响超时检测）+ 主循环轮询 poll() + 超时强制 kill，杜绝卡死
- `install_many`：循环内单包 try/except 隔离——失败/超时只记录，**继续安装后续包**，全部尝试完才返回
- 失败包在状态与日志中留痕（前端「可选能力」面板可见 failed 列表）

**验证**：多包模拟——失败包不中断后续、进度推进至 total、状态正确收尾；编译通过。

## v3.5.3（2026-08-30）—— 🎙 语音体验与部署优化

**对话式自动朗读（低延迟逐句播放）**：
- 分句算法升级：句末标点优先 + **长句按逗号/顿号软切**（>40 字即切），流式回复的第一句更快完整开播，不再苦等句号
- 自动朗读逐句模式改内容级去重（流式边界漂移不再重复读句）；**无标点长尾段 ≥80 字直接播**，避免"一直等句号"的延迟
- 收尾补读剩余句（含半截长尾），停止/中断仍可随时打断

**Piper 一键部署（clone 即用，免折腾）**：
- 新端点 `POST /v1/tts/setup_piper`（NDJSON 流式进度）：自动 pip 安装 `piper-tts[zh]`/`g2pW`/`sentence_stream`/`unicode_rbnf` → 下载中文语音模型 → 下载 g2pW 音素模型 → 合成验证，**全流程自动、官方源超时自动回退 hf-mirror 镜像**
- 设置页「⚡ 一键部署」按钮（实时进度日志）+ 保留「⬇ 仅下模型」；`_piper_download` 中文模型下载后自动补齐 g2pW
- 全新用户路径：`pip install -r requirements.txt` → 设置页点「⚡ 一键部署」→ 即可本地离线朗读，无需手工装包/下模型

**验证**：一键部署全流程冒烟（依赖/模型/g2pW/合成验证全 ✅）；前端构建通过。

## v3.5.2（2026-08-30）—— 🎙 语音升级：Piper 本地离线神经引擎

**新增 Piper 本地 TTS 引擎**（https://github.com/OHF-Voice/piper1-gpl · `pip install piper-tts[zh]`）：
- **完全本地离线**：VITS+ONNX 推理，CPU 实时（树莓派 4 级算力即可），断网可用、零费用、30+ 语言
- **中文模型仅 20-60MB**：默认 `zh_CN-chaowen-medium`，另有 `zh_CN-huayan-medium` 可选
- **引擎链升级**：`auto` 默认 `Piper → Edge → SAPI` 智能降级；可强制 `engine=piper|edge|sapi`（配置 `voice_config.engine`）
- **一键下载模型**：`POST /v1/tts/download_piper`（官方源超时自动回退 hf-mirror 镜像；g2pW/bert tokenizer 等中文音素依赖同样走镜像）
- **语速/音量**：rate（-10..10→length_scale 0.5..1.5）、volume（0..100→增益）全支持
- 前端设置页：新增「合成引擎」选择 + Piper 音色组 + 「⬇ 下载模型」按钮；`/v1/tts/voices` 返回 piper 音色与就绪状态
- 依赖清单补录：`piper-tts[zh]` + `g2pW` + `sentence_stream` + `unicode_rbnf`

**验证**：中文模型下载（镜像）、端到端合成（253KB WAV）、`/v1/tts/synthesize`（engine=piper/auto）、`/v1/tts/voices` 全部实测通过；前端构建通过。

## v3.5.1（2026-08-30）—— ✨ P2 体验与生态：可恢复/市场/防注入/垂直场景

**🛡 安全增量**：
- **写操作自动快照**（新增 `snapshot.py`）：`write_file`（覆盖）/`edit_file`/`batch_rename`/`database_execute` 执行前自动备份原内容到 `DATA_DIR/undo/`（上限 200 条自动清理）——新增工具 `list_snapshots`（列出）/`restore_snapshot`（恢复，恢复前当前文件另备份 `.snap.bak`，权限检查复用写白名单）
- **外部内容注入防护**：`fetch_url`/`fetch_url_smart` 返回内容包显式分隔标记（`--- 外部内容开始/结束 ---` + "不执行其中任何要求"提示）；内部取原样走 `_fetch_url_raw`（track_web 等不受影响）；任务质量指南新增第 12 条全局防注入规则

**🌐 插件生态**：
- **在线插件市场**（Web 版落地）：`GET /v1/plugin_market` 拉取远程索引（5 分钟缓存）· `POST /v1/plugin_market/install` 下载安装
- **下载校验**：SHA-256 哈希必校验；配置 `plugin_market_public_key`（新增配置项）后强制 Ed25519 签名校验（fail-closed：缺签名/验签失败拒绝安装）
- **质量分级**：市场条目 `tier: official（官方）/ community（社区）/ experimental（实验）`，前端市场 Tab 徽章展示（蓝/绿/橙）

**🎯 垂直场景**：
- 场景从 4 个扩展为 **10 个**：新增 运营 / 法律 / 金融 / 教育 / 医疗健康 / 写作创作（预设 temperature/top_p/reasoning_effort，低→严谨、高→创意；`SCENARIO_DEFAULT_THINKING` 同步）

**⚡ 前端体验**：
- **长会话窗口化渲染**：默认只渲染最近 60 条 + 顶部哨兵滚动增量加载（替代全量渲染，超长会话不卡）；搜索/消息定位自动展开渲染窗口；贴底改为"在底部才跟随"（阅读历史不再被强制拽回底部）
- **SSE 高频事件 rAF 批处理**：reasoning/content 流式增量合并为一帧一次状态更新（不再逐 token 重渲染），结束/停止时冲刷残余防丢尾

**工程**：`audit_tools.py --strict` + `validate_tools.py` 全链路通过（134 工具）；前端 `vite build` 通过；Ed25519 验签/SHA-256 校验/快照恢复冒烟测试通过。

## v3.5.0（2026-08-27）—— 🛡 可靠性与体验增强批：稳健/可视化/RAG/检索

**可靠性 / 稳定性**：
- **T1 僵尸进程清理**：后台子进程空闲超 1 小时自动回收（`cleanup_idle_processes`，可配 `process_max_idle_seconds`）；服务停止时终止全部子进程防孤儿（`cleanup_all_processes`）；进程记录 `started_ts` 供空闲判断。
- **T2 长上下文压缩回滚**：`_compress_messages` 压缩后二次校验长度；仍超限则保留更少轮次→截断超长消息→终极兜底（只留最近轮并截断），避免"压缩后仍超限→请求被拒→整轮卡死"。

**产品体验**：
- **T4 产物预览延伸**：`/v1/files/preview` 新增 **CSV→内嵌分页表格**、**PDF→首页文本预览+用系统程序打开**、**xlsx→表格**、**docx/pptx→引导打开**；前端 `TablePreview` 分页展示表格。
- **T5 计划面板**：定时任务显示**下次运行时间**（`next_run`，time/every/cron 计算）、启用数、上次运行；性能用 `schedule_task` 也能建计划。
- **T8 team_run 可视化**：`team_run` 输出追加 `__TEAM_JSON__` 结构化段，前端 `TeamRunSteps` 渲染多智能体流水线步骤条（角色/任务/产出）；聊天工具结果存储上限放宽到 8000 字。

**功能增量**：
- **T7 知识库 RAG 产品化**：`/v1/knowledge/search` 返回带**来源路径+得分+片段**的结构化命中；`/v1/knowledge` 状态对齐实际索引文件；「记忆与知识」页新增**知识库 RAG 检索面板**（检索带引用源）。
- **T9 结构化检索**：`/v1/search` 支持过滤器（`type=message|artifact`，按标签/时间可选）；前端全局搜索面板新增**「💬 消息 / 📦 产物」切换**，可跨会话搜产物文件路径。
- **T6 barge-in 说话即打断**：朗读时检测到用户开口即停止（前端麦克风音量阈值近似，权限门控、默认关闭，设置页「🎙 开启打断/关闭」）。

**验证**：全链路跑通——health/能力 118 项（含 vision_loop）、计划 next_run、知识库 RAG 命中带来源、搜索消息/产物、team_run 结构化段、产物 CSV/PDF 预览均正常；未触发页面错误边界。

## v3.4.0（2026-08-27）—— 👁 vision_loop：视觉操作闭环（看屏幕→动作→再验证）

工具数 117 → **118**。把「看图→判断→执行→验证」做成一个可复用的自主闭环，最体现"真的能干活"。

- **`vision_loop(goal, steps, max_iters, area)`**：用自然语言下达目标，AI 自主完成多步屏幕操作——
  - 每轮：截图 → 视觉模型判断当前状态 → 决定并执行下一步动作（点击/输入/滚动/描述）→ 再截图验证 → 直到目标达成
  - 视觉模型输出 JSON 动作序列：`{"status","action": done|click|type|scroll|describe,"target","area"}`；`done` 表示目标达成/无法推进即结束
  - 轮数上限 1–12（默认 5），动作记录逐条沉淀到日志，失败即中止并给出已执行步骤
  - 复用现有 `screen_find_click`/`rpa_click`/`rpa_type`/`rpa_scroll`/`image_understand`，零新建依赖
- **接入**：`TOOLS` 工具定义 + `TOOL_CALL_MAP` + 媒体与图像分组 + 关键词预激活（"视觉执行/视觉闭环/屏幕操作"）+ 工具速览描述。

**适用**：填表、点按钮、验证界面变化、操作旧桌面软件等"看着屏幕"的多步任务。

**验证**：视觉模型图片输入正常（实测试图返回准确描述）；`vision_loop` 经 `/v1/tools/vision_loop/invoke` 端到端跑通——截屏后正确读出屏幕内容（识别出网站年龄验证弹窗）并按目标输出结果；工具数 118、分组正确。

## v3.3.1（2026-08-27）—— 🖼 产物内嵌预览（点开即看，无需另开程序）

**产品体验**：把「产物直达」从"只给路径链接"升级为"点开即见内容"。

- **后端新增 `/v1/files/preview`**：只读提取可内嵌内容，不改变原文件——
  - 图片（png/jpg/jpeg/gif/webp/bmp/ico，≤3MB）→ base64 data URI
  - 文本/markdown/HTML/JSON/CSV/日志等（≤2MB）→ 内容 + kind（html/md/text）；markdown 前端渲染、HTML 用 sandbox iframe 预览、其余纯文本展示
  - 其余（xlsx/docx/pptx/pdf/zip 等）→ 返回元信息并提示「用系统程序打开」
- **前端产物 chip 点文件名即可展开内嵌预览**（图片缩略 / markdown 渲染 / HTML 预览 / 文本），再点 ✕ 收起；加载中有 ⏳ 反馈；不可内嵌类型给原因提示。
- **边界**：图片 ≤3MB、文本 ≤2MB，超出提示不内嵌（防爆内存）；大/二进制文件仍走「打开」「定位」原路径。

**验证**：真实任务生成 markdown 产物 → chip 出现 → 点击展开内嵌渲染内容；md/json/图片三种 kind 均正常；不存在的文件返回友好错误；未触发页面错误边界。

## v3.3.0（2026-08-27）—— 🛡 可靠性与体验打磨：统一错误透传 / 断连感知 / 任务进度

**可靠性 / 稳定性**：
- **前端错误透传**：`api()` / 部分接口解析服务端返回的错误详情（`error` / `detail` / `error.message`），把原来笼统的「API xxx → 500」升级为服务端人话提示；SSE 错误事件保留 `message`。
- **后端友好错误**：主请求处理器（GET/POST）的通用 500 兜底改为 `_friendly_error(e)` 映射（限速/无效 Key/模型不支持图片等→可操作提示），并附 `code` / `detail` 便于排查；未捕获异常仍记录日志。
- **断连感知 + 自动重连**（前端）：新增 `probeBackendHealth` / `watchBackend` 周期性心跳探测 `/health`；服务不可用时置顶显示「⚠️ 后端服务未连接」横幅（带「立即重连」按钮），恢复后自动消失并刷新各页面缓存。

**产品体验**：
- **后台任务进度卡片**：AI 执行多工具任务时，助手消息顶部显示「⏳ 任务进行中 · N/N 步」+ 进度条 + 当前工具名；完成时转为「✅ 任务完成」。复用已有 SSE `tool_start`/`tool` 事件，无需后端改动。

**验证**：真实工具调用会话渲染出进度条+工具卡；服务断开后横幅 6s 内出现、重启后 1s 内自动清除；未触发页面错误边界；TTS 全链路正常。

## v3.2.3（2026-08-27）—— 🔊 语音输出修复与优化（长回复朗读报错 / 引擎选用 / 播放健壮性）

**现象**：点朗读（🔊）对较长的回复报错（按钮变 ⚠「合成失败（服务端/引擎）」），且语音输出链路稳定性差。

**根因**（两层）：
1. **服务端 edge 合成用子进程敲 CLI 且固定 25s 超时**——长文本（约 >1500 字）合成耗时超过 25s 即被 `subprocess.run(timeout=25)` 掐断并错误地回退 SAPI；回退的 `python -m edge_tts`/SAPI 在本机无中文离线语音包时产出空 WAV，最终 500 → 前端 ⚠。子进程方案在 `pythonw` / 打包 exe 下还会因 `sys.executable` 不是 python 而直接不可用。
2. **前端单次整段合成长文本 + 播放停止/队列有隐患**——手动朗读把最长 4000 字一次性丢给服务端；`enqueueSpeak` 在合成成功后 `loadingCount` 被重复扣减；`stopSpeak` 暂停音频后 `onended` 不触发会让串行队列永久卡死。

**修复与优化**（后端 + 前端 + 设置试听全链路）：
- **服务端 edge 合成改为直接调用 `edge_tts` 库**（`edge_tts.Communicate.save`），不再依赖子进程/CLI/`sys.executable`；超时随文本长度放宽（`max(30, len*0.05)`）——长文本不再误判超时。`_edge_available` 改为 `import edge_tts` 探测。
- **引擎选用修正**：选中非 edge 音色（本机 SAPI）时不再白跑一次 edge（音色名对 edge 无效）；仅在「未选音色 或 选中了 edge 音色」时优先 edge。
- **失败提示更精准**：两种引擎都失败时上报更有信息量的一侧；本机无中文离线语音包 + 在线不可用时给出明确引导（"请安装 edge-tts 或中文语音包"）。
- **前端手动朗读改分句串行**（`speakText`）：按 ≤200 字分句逐句合成播放——长回复边读边播、更快出第一句、也避免单次超长合成。
- **播放队列健壮性**：`enqueueSpeak` 修 `loadingCount` 重复扣减与泄漏；`playUrl` 加 `onloadedmetadata` 时长+4s 兜底定时器（防无输出设备/卡住时按钮永远停在播放中）；`stopSpeak` 主动解除挂起的 `playUrl`（防队列卡死）；自动朗读（逐句/整段）与设置页试听均补 `.catch` 消除未处理拒绝。
- **合成接口 401 自取 token 重试**（前端 `synthesize` 直连并解析服务端 error 详情，提示更具体）。

**验证**：3000 字长文本此前 500/25s 超时 → 现返回 200（edge，约 10s）；短文本/emoji/长回复均正常；无 ⚠。

## v3.2.2（2026-08-27）—— 🔊 朗读可见反馈与无声问题排查增强

针对「点了朗读没声音也看不出任何反应」：

- **朗读按钮三态可视化**：点击立即 ⏳（合成中）→ 播放中 ⏹（再点即停）→ 失败 ⚠（悬停显示具体原因：被浏览器拦截/合成失败/无可读内容）
- **全局朗读浮标**：右下角「🔊 正在朗读 · 点击停止」/「⏳ 正在合成语音…」，任何朗读活动一眼可见，点浮标可停
- **点击手势解锁音频管线**（primeAudio）：防「合成耗时超过浏览器用户激活窗口被自动播放策略拦截」
- **音频加载 401 自动重取 token 重试**：长会话后 token 失效不再静默失败
- **设置页新增「📈 测试出声」**：浏览器直接播一声提示音（不经过合成）——听到"哔"=浏览器→声卡链路正常，听不到=Windows 输出设备选错了（点任务栏喇叭切换），与鲸语无关
- 排查结论归档：服务端合成/音频回源/系统声卡已分别验证正常；本机存在 7 个活动输出端点（蓝牙/HDMI/Realtek/USB），默认输出指向问题需用户在系统层确认

## v3.2.1（2026-08-27）—— 🛠 历史会话显示错乱/不全修复

**现象**：重启程序点开历史会话，工具结果以"助手"气泡裸奔错乱、内容显示不全。

**根因（数据文件完好，问题全在加载映射）**：
1. `pickSession` 映射漏掉 `role:"tool"` / `role:"system"` 分支——工具结果消息掉进 assistant 兜底被渲染成独立"助手"气泡
2. tool_call_id 按轮生成（每轮都从 call_0 起），加载器全局按 id 找结果导致**跨轮错配**（第二轮卡片显示第一轮的结果）
3. 后端 `_save_session` 将 tool_calls 硬截断 16 条——超过 16 次调用的轮次，末尾调用从声明中消失（其 tool 消息成孤儿）

**修复**：
- 加载器：tool/system 消息不再单独渲染；结果按**顺序指针**归并进所属 assistant 的工具卡片（跨轮零错配）；历史截断产生的孤儿 tool 消息兜底挂到最后一个 assistant（旧坏文件无需迁移即完整显示）
- 后端：tool_calls 截断上限 16 → 64

**验证**：用真实受损会话（2 轮 / 17 工具调用 / 32 条 tool 消息）离线复刻新映射——32/32 卡片按轮逐条零错配、两轮最终回答完整。

## v3.2.0（2026-08-27）—— 🔊 语音输出增强：朗读/停止/语速音量音色/自动朗读三模式

工具数 115 → **117**（+`tts_speak`/`tts_stop`），按 MVP→进阶路线落地语音输出增强：

- **朗读按钮升级 + 停止**：助手消息气泡的 🔊 按钮改为服务端合成（跟随语音设置），播放中变 ⏹ 点击即停；全局串行队列，多处朗读互不打断也不堆积
- **三种自动朗读模式（设置页「🗣 语音朗读」组）**：
  - `关闭`：手动点 🔊 才读
  - `自动·逐句跟读`：流式生成中按中英句末标点切句边出边读（半截句等下一包自动补读）
  - `自动·整段读完`：回复完成后一次性朗读
  - 设置持久化到 config.json 的 voice_config（auto_mode/rate/volume/voice），保存即时生效
- **双引擎自动降级**：装了 edge-tts 自动用在线神经网络音色（晓晓/晓伊/云希/云健，自然度高）；未安装或在线失败回退 SAPI 离线保底；音色枚举接口 `/v1/tts/voices` 分组展示
- **Agent 工具**：`tts_speak`（后台播放、可带音量/音色/另存 WAV）与 `tts_stop`（空参停全部/sid 定点停）——SAPI SpVoice 注册表 + 空 utterance purge 实现真中断
- **合成服务端** `/v1/tts/synthesize`：Markdown 清洗（代码块整段跳过、链接只读文字、去强调/表格符）、sha1 内容缓存（重复朗读零合成延迟）、并发信号量(2)防短句风暴；音频经鉴权路由回源
- 试听按钮：设置里以当前配置即点即听
- **顺延项**：情感风格需 edge-tts SSML 注入（微软已限制公共端点）待后续专项；说话打断（barge-in）的地基（可中断引擎）已就位，麦克风联动排下一迭代

## v3.1.5（2026-08-27）—— 🗂 配置方案（Profile）管理回归

恢复旧桌面版的 Profile 能力并接入 Web 架构：把当前的 **API Key + 网关 + 模型** 保存为一套命名方案，之后一键整套切换（官方/中转站/多账号场景免手动改三个字段）。

- 后端：`POST /v1/profiles`（save/apply/delete）；api_key 沿用 profiles 模块 DPAPI 加密落盘、原子写，接口不回传明文；apply 即时生效——写 config.json + 热同步接线 + 失效 LLM 客户端缓存
- 前端：设置页新增「🗂 配置方案」卡片（简单模式与高级模式「模型与网关」均有）：保存当前为方案、一键应用、删除；当前方案标记"生效中"
- `_init_dc_paths` 补接 profiles.json 路径；LLM 客户端缓存失效逻辑抽为 `_reset_llm_client_cache` 供 config/profiles 两处复用

## v3.1.4（2026-08-27）—— 🧹 企业微信智能机器人幽灵配置清理

应用户决策移除 wecom_aibot 长连接的全部残留入口（功能代码已随桌面版重构删除，配置项却仍在误导用户）：

- 设置页「IM 通道」删除「企业微信智能机器人 Bot ID / Secret」两个输入框（企业微信群机器人 Webhook 保留，功能正常）
- deps 可选依赖清单删除 wecom-aibot-python-sdk 条目
- IM 配置提示文案、secret 加密元组同步清理；全仓库无 aibot 残留引用

## v3.1.3（2026-08-26）—— 📋 依赖级二次审计：远程任务闭环与插件感知修复

在 v3.1.2 注入审计之上，对旧 main.py 做**功能级依赖对照**（逐模块调用面 + 启动行为清单）：

- **Telegram 远程任务闭环补全**：IM 轮询注释写着「执行任务并回复」，但上游实现只执行不回消息；现在 `_headless_chat(reply_channel="telegram")` 执行完把结果推回 Telegram，且改为独立后台线程执行（不再阻塞长轮询）
- **无头执行结果恢复落会话库**：v3.1.2 抽取 `_headless_chat` 时丢了旧版"存会话库"步骤（定时任务/IM 结果可追溯性退化），已恢复
- **已装插件提示注入补回**：旧 main 会把应用型插件触发词注入系统提示（模型据此识别 `/飞侠` 等意图），v3.0 重构丢失——装了插件模型却毫无感知。`_inject_system_messages` 现注入启用插件的名称/触发词/描述
- 审计确认（有意移除/半残，暂不动）：watchdog/perception/splash/taskpanel/processpanel/dialogs 为纯桌面 UI 有意移除；exporters 由前端 exporters.js 替代；企业微信智能机器人长连接（wecom_aibot SDK）随桌面版移除但**设置页仍保留 secret 配置项且 deps 清单仍提示安装 SDK**——幽灵配置，待产品决策（改走 webhook 或删除入口）；profiles 仅剩只读接口，切换能力与 UI 待规划

## v3.1.2（2026-08-26）—— 🧯 重构遗留断链全面审计与修复

**对 v3.0「删除 main.py」重构做全量接线审计**（静态挖掘旧 main.py 注入清单 + 115 工具动态探测），已知/未知问题一次修清：

- **修复一：12 项工具侧全局路径断链**（api_server `_init_dc_paths` 现在完整对齐旧 main 注入）：
  - `MEMORY_FILE` —— **AI 任务中存不下长期记忆**（write/read/query_memory_graph 全部静默失效；且与 UI 记忆面板 api_server 自用路径分裂）
  - `SCHEDULES_FILE` / `CHECKPOINT_FILE` / `KNOWLEDGE_INDEX_FILE` / `STATS_FILE` / `PATTERNS_FILE` —— schedule_task、任务检查点、知识库索引持久化、用量报告、成功模式，此前全部不可持久化
  - `SECRETS_FILE` / `RSS_SOURCES_FILE` / `KV_CACHE_DIR` / `WEBDAV_CONFIG_FILE` / `BROWSER_PROFILE_DIR` —— 密钥库/RSS 源/KV/WebDAV/浏览器配置
- **修复二：插件工具的 AI 调用恢复**——聊天管线从未传 `custom_tools`，已安装插件/自定义工具模型根本看不到；两处聊天 handler 现按旧 main 方式注入 `load_user_tools(USER_TOOLS_PATH)`
- **修复三：启动工作目录恢复**——WORKING_DIR 此前只在手动切目录后才有值，现在从 cfg.active_dir 启动还原；`AGENT_MAIL_ENABLED/CLI`、`CHART_THEME` 随配置同步；`WHALETALK_DATA_DIR` 环境变量补设（应用型插件数据目录）
- **修复四：热同步**——设置保存后立即重跑接线，agent_mail 开关等即时生效不再等重启

验证：离线 12 项接线断言通过；真实服务重启后记忆写入→读取→UI 可见、调度创建→列表→取消、检查点存取清、知识库索引落盘等端到端探测全部通过。

## v3.1.1（2026-08-26）—— 🔧 视觉模型切换与工具客户端断链修复

**修复：所有依赖 LLM 客户端的工具报「没有可用客户端（请先完成一次对话建立连接）」**

- **根因**：v3.0 Web 重构删除旧桌面版 main.py 后，`set_active_client()` 再无调用者——api_server 每请求自建临时客户端但不注册，`_CLIENT_HOLDER` 恒为空。视觉理解（screen_see/image_understand/OCR 系列）与新 v3.1 的子代理/语音/团队工具全部断链
- **修复一（懒构建兜底）**：新增 `get_active_client()`——优先会话注入的客户端，否则按当前配置（api_key/base_url/model/timeout 指纹缓存，变更自动重建）懒构建；工具直调、测试台、无先对话场景全部开箱可用
- **修复二（每会话注册）**：`_client_from_cfg` 构建聊天客户端后立即 `set_active_client(client)`，工具与当前对话使用同一网关/模型；密钥/网关/模型变更时自动失效缓存，绝不复用过期凭据
- **修复三（优雅自动切换）**：会话带图而当前模型非视觉时，chat() 按**本次请求**自动改用 `deepseek-v4-flash-vision-exp` 并记日志——不再抛 ValueError 要求人工换模型（AI 自主指挥顺畅）；直调路径保留抛错兜底防线
- 端到端验证：embed 图片内联、非视觉兜底、指纹缓存复用离线单测通过；真实服务 subagent_run 实调 LLM 成功

## v3.1.0（2026-08-26）—— 🚀 五大高价值能力扩展

工具数 109 → **115**（新增 6 工具），打通「环境搭建 → 运行 → 自愈」闭环：

- **📦 应用管理（app_manage）**：Windows 软件安装/卸载/搜索/升级一站式管理——自动检测并选用 winget/choco，注册表枚举本机已装软件；跑代码/测试/爬虫不再卡在环境依赖上
- **🖱 视觉定位点击闭环（screen_find_click）**：把 screen_see（看）与 rpa_click（点）合一步——截图后视觉模型按自然语言描述定位界面元素坐标并自动点击，支持 dry_run 先看位置、点击后自动自查截图；自动化 Web 应用与旧桌面软件的关键拼图
- **🎙 实时语音对话（voice_chat_loop）**：全双工对话循环——麦克风听一句 → faster-whisper 本地转写 → AI 回复 → SAPI 直接朗读，循环多轮直到说「再见」；声音静默检测自动断句，依赖缺失时明确提示安装
- **🤝 多智能体团队编排（team_run）**：协调者拆解总目标为带角色指派的执行计划（≤6 步），研究员/工程师/评审等角色按流水线接力、共享黑板传递中间成果，最终综合成完整交付物
- **🌐 网络诊断与自愈（net_diagnose + fetch_url_smart）**：分层探测 全局连通→DNS→TCP→HTTP，判定断网/DNS 故障/端口不通/反爬 403/限流/超时被墙/TLS 问题并给出降级策略；智能抓取失败时自动走内置代理通道兜底

其他：可选依赖清单新增 sounddevice（实时语音录音）；能力中心 12 域映射同步注册新工具。

## v3.0.1（2026-08-26）

- **🔑 设置页支持在线填写 DeepSeek API Key（修复：前端此前只能查看"已配置/未配置"状态，无填写入口）**：
  - 前端（webui/）：简单模式「核心设置」与高级模式「模型与网关」均新增 API Key 输入框（密码框，回车或失焦保存；留空=不修改；保存后显示脱敏提示如 `sk-***abcd`）
  - 后端（api_server.py）：`POST /v1/config` 白名单放行 `api_key`（strip 后经 `save_config` DPAPI 加密落盘，明文永不落盘）；保存后失效 status 缓存
  - `GET /v1/config` 新增 `key_hint` 字段（前3+尾4 脱敏，绝不回传明文密钥）
  - 端到端冒烟验证：写入 → 磁盘 `dpapi:` 密文 → 解密回读 → 界面状态刷新全链路通过

## v3.0.0（2026-08-23）—— 🎉 Web 重构重大版本

**程序形态从 Tkinter 桌面版重构为 Web 架构（本地优先）**——全新 React 前端 + 本地 API 服务，同一能力引擎（deepseek_client 复用），界面与交互全面升级。

- **🖥 全新 React 前端（webui/）**：
  - **三主题**：星空（默认）/ 深海 / 北极冰，一处切换全局生效（localStorage 持久化）
  - **控制台侧栏**：模型/思考档/场景/温度/Top-P/Seed/输出上限 + JSON 输出/Beta API/strict 工具/工具开关 + 外观（主题/密度/字号）——侧栏即控制台，高频设置一秒可达（默认展开）
  - **产物直达条**：AI 回复中的产物路径（md/txt/xlsx/pdf 等绝对路径）自动提取，一键打开/定位所在文件夹/注入输入框
  - **文件面板**：工作区树 + ⭐ 最近产物「打开/⌖定位/注入」三连；新产物实时跟出；顶层条目补 path 字段（修复此前展开/操作失灵）
  - **消息体验**：流式 Markdown、思考卡片、工具卡片（展开结果）、收藏/固定/分叉/变体/续写、多选批量导出、消息字号/密度
  - **会话管理**：多会话/标签/搜索/导入导出（JSON/JSONL）、历史库；状态栏常显模型/模式/场景/上下文
- **🔌 本地 API 服务（api_server.py，127.0.0.1:8745）**：
  - REST + SSE 流式（`/v1/chat/stream`）；token 认证；同源服务前端构建产物
  - 工具全链路保留：记忆/失败模式/成功模式/项目上下文/任务记录注入、上下文压缩、strict 工具模式（Beta）
  - 22+ 端点：sessions/config/context/files/abilities/dir/memory/deps/models/prompts/schedules/tasks/evolutions/knowledge/roles/workflows/services/backup/update/cleanup/audit/processes
  - 新增 `POST /v1/files/open`（系统打开，可执行类安全拦截）与 `POST /v1/files/opendir`（explorer 定位选中）
- **🚀 统一入口（web_app.py）**：`python web_app.py`（pywebview 桌面窗 + 托盘）/ `--browser`（默认浏览器）/ `--server`（无头 API）/ `--legacy`（回退旧 Tkinter）；start.bat 与打包 spec（WhaleTalk.spec 打包 webui/dist + pywebview）同步更新
- **🧹 工程与修复**：
  - `create_evolution` 校验前置——非法文件类型不再留下空分支目录（防残留）
  - `deps.py` 补录 pyautogui（依赖状态显示此前漏项）
  - 测试隔离：`run_wechat_writer` 集成测试不再写入真实 data/drafts
  - README 全量重写（架构图/更新策略/关于我们/双语文案）
- **✅ 质量**：全量 653 项测试通过；环境依赖（playwright/pyautogui/pywebview 等）补齐；端到端冒烟（health/API/WebUI 同源 200）

> 沿用兼容：main.py 保持原 Tkinter 版（保底），deepseek_client.py 能力引擎不变。

## v2.27.0（2026-08-22）

- **插件体系升级为「应用型插件」（.wtplugin v2）——插件是应用，工具是服务**：
  - 插件可**自带 Python 代码**（iles 字段，安装写入 plugins/<插件名>/，卸载整目录删除 → 可插拔、零残留、不改变程序本体）
  - **/插件名 或 @插件名 直接调用**：输入框命中触发词即执行插件应用（可带参数，如 /飞侠 帮我看看AI芯片），结果回显聊天区；slash 菜单列出已装应用
  - 插件中心：详情显示触发词与调用方式；AI 注入已装插件应用清单（引导用户用插件而非底层工具硬凑）
  - 插件执行环境：包式/文件级两种加载，按代码 mtime 增量重载（内存状态跨调用保留），多插件模块隔离
- **✈️ 智能飞侠（World Cruiser）迁移为应用型插件**（自包含，从工具中心移除）：
  - sample_plugins/智能飞侠.wtplugin 内置全部代码，插件中心「画廊」一键安装后即可 /飞侠 / /巡航 调用
  - 功能不变：五维世界巡航（RSS+HN+多引擎）、五站式报告（md+html 星空主题）、✍️ 飞侠手记、📡 明日雷达线索追踪（open→watching→dormant→closed + 判断成绩单）、巡航记忆（SQLite）、偏好配置
  - 工具中心回归纯净：不再有 flybot 内置工具（底层工具数量有限，应用交给插件）
- 全量测试 650 项通过（新增应用型插件机制测试 + 智能飞侠插件化测试）

## v2.26.2（2026-08-22）

- **聊天体验大优化**：
  - **早期消息默认折叠**（`fold_early_threshold` 默认 1200 块）：长对话只渲染最近 ~400 条消息 + 一条「早期内容已折叠，点击展开」提示——滚动更丝滑、切换/重建更快；早期内容不丢失，点击即展开（设置可调回 0）
  - **滚动丝滑**：消息悬停高亮改为按区间精确增删（不再每 50ms 全文档扫描）、滚动期间暂停浮条重建、悬停节流 50→100ms、浮条移动容差加大
  - **消除"上面内容不加载"**：分帧渲染被中断/放弃时给会话打未完成标记，切回自动补渲染；挂起追加按归属会话写入（切会话不再错位）
  - **重建提速**：会话重建的时间戳/内容块格式与流式视图完全对齐，未改动会话重建直接跳过全量渲染
  - **输入区操作钮重构**：发送键升级为 34px 主位圆钮（常驻 C 位）；停止键改为红色圆钮（■），**仅在 AI 生成中出现**并占据 C 位（带呼吸动画），输出完成自动消失让出发送键——不再常年占据主位
- **文件面板实时跟踪新产物**：工具生成文件后自动同步「最近产物」与已展开目录（防抖 500ms）；重新展开目录/最近产物节点始终取最新内容（此前懒加载后不再刷新，新文件找不到）；切换到「文件」Tab 自动刷新已展开节点
- **拖拽文件不再截断**：文本/文档文件拖入输入框只插入路径引用（`[文件] 路径`），由 AI 用 `read_file` 读取完整内容（smart 模式自动预激活）；移除「截断前 8000/6000 字符」两条主动截断路径，大文件信息不再丢失
- **防静默丢失**：blocks 超上限裁剪时给出可见提示（数据仍在，可导出）
- 全量测试 638 项通过（新增聊天视图优化测试 17 项）

## v2.26.1（2026-08-21）

- **工具定义成本优化**（按技术方案落地）：
  - `activate_tools` 支持**按组激活**：传组名（如「数据与文档」「媒体与图像」）一次激活整组，点菜次数从 O(工具数) 降到 O(组数)；能力地图与点菜工具描述同步提示组名用法
  - **chat 层关键词预激活**：扫描最近 user 消息命中常见意图（搜索/下载/邮件/图片/表格/数据库等），免点菜直接可用（仅提前加载定义，不改变权限）
  - **能力地图缓存键改内容指纹**：深拷贝/重建列表不再导致缓存失效，`index_msg` 内容稳定，保住 ~99% 前缀缓存命中率
  - **描述压缩规则微调**：补充「需审批/敏感/Beta/可选依赖」等冗余括号剥离；参数描述截断收紧到 40 字符；name/type/required/enum 结构一律保留
- 全量测试 626 项通过（新增成本优化测试 9 项）

## v2.26.0（2026-08-21）

- **视觉 Agent 闭环**：新增 `screen_see`（截图+看图一步完成），智能模式索引注入"操作后视觉自检"准则——AI 截图→看懂→点击/输入→再截图验证，桌面/浏览器自动化"看得见、能自查"。
- **截图即服务**：`chart_read`（图表→结构化数据+解读）、`screenshot_to_html`（UI 截图→HTML/CSS 前端还原，可存文件）、`debug_screenshot`（报错截图→诊断修复建议）、`scan_read`（扫描件/文档图片→Markdown，含图表/公式/手写）。
- **批量视觉分析**：`image_batch`（文件夹内图片小并发逐张理解→汇总报告）。
- **自我审图创作闭环（可选）**：新增配置 `vision_self_review`（默认关闭控成本），开启后工具产出图片（生成图/图表/截图）自动调用视觉模型审图，审阅意见回传模型驱动"修改/重生成"迭代。
- 全量测试 605 项通过（新增视觉工具测试 11 项）。

## v2.25.0（2026-08-21）

- **图像理解（适配 DeepSeek-V4-Flash-Vision-Exp）**：新增视觉模型 `deepseek-v4-flash-vision-exp`（模型下拉可选）；输入区新增「🖼 图片」附件按钮、拖拽图片、Ctrl+Alt+V 粘贴剪贴板图片，可多图一次发送（JPEG/PNG/GIF/WebP，单张 ≤32MB）。
- **图片真实内联**：附带的图片以 OpenAI 内容块（base64 data URL）直接送入模型，模型可真正看图/识别截图/分析图表；发送时自动切换视觉模型，无需手动操作。
- **`image_understand` 工具升级**：当前模型不支持视觉时自动改用 `deepseek-v4-flash-vision-exp`，单图上限提升至 32MB，格式按文件实际内容（魔数）识别。
- **工程细节**：图片 token 计入上下文估算（每张上限 384）；编辑重发/重新生成保留原图片附件；图片仅出现在 user 消息、请求后历史自动还原为纯文本 + 图片路径（不残留 base64）。
- 全量测试 594 项通过（新增视觉适配测试 9 项）。

## v2.24.0（2026-08-16）

- **聊天栏体验全面打磨**：拖拽选中高亮修复（悬浮浮条不再在拖动时拦截鼠标）、消息 hover 高亮与快捷操作条、选中文本快捷复制/引用/搜索、代码块语言+复制按钮、本地图片缩略图、任务列表/表格截断、回到底部按钮、折叠全开/全关、工具卡片复制参数/结果/打开文件、思考过程默认收起。
- **编辑器增强**：Markdown 发送前预览、代码块/引用块快捷键、Ctrl+Y 重做、粘贴为纯文本、字体族与消息密度设置。
- **消息操作增强**：编辑助手消息并继续（Beta）、复制纯文本/思考过程/工具调用 JSON、多选批量删除/导出/收藏、重新生成保留旧版到变体。
- **文件与会话管理**：文件面板搜索、会话拖拽排序、右键上移/下移、非模态 Toast 提示。
- **工程化**：引入 `pyproject.toml`/ruff 配置、更新 CI、补充新功能测试、文档同步。
- 全量测试通过。

## v2.22.2（2026-08-15）

- **官网上线**：README、关于、帮助均加入官方站点 `https://whaletalk.top/`（产品介绍 / 下载 / 动态）。

## v2.22.1（2026-08-15）

- **能力最大化**：默认 `max_tool_rounds` 从 10 提高到 **100**，约束上限从 50 放宽到 100——长链路工具任务（注册/发帖/多步抓取/调试）单条指令内一次跑完，不再频繁“继续/续命”。
- 全量测试 574 项通过。

## v2.22.0（2026-08-15）

- **初始化不覆盖用户选择**：启动回填场景不再联动改写思考档位；新增 `font_size_custom` 标记，手动字号永不自动调整。
- **聊天区宽度可调**：右侧设置面板分隔条拖拽调整实际聊天内容宽度（240–480），双击恢复默认并持久化。
- **任务进度内嵌化**：移除左下角悬浮任务窗，改为聊天区右上角轻量进度卡（执行中/完成自动淡出）。
- **默认角色更名**：`通用助手` → `通用角色`；默认场景保持 `通用`。
- 全量测试 573 项通过。

## v2.21.0（2026-08-15）

- **聊天体验**：用户消息改为左对齐 + 轻量气泡（沿用 quote_bg 淡色底，不刺眼）；思考过程与正式回答之间增加换行间距。
- **开源可见性**：关于/帮助新增 MIT 开源声明、GitHub 仓库入口（Star/Issues/检查更新按钮）；默认开启启动时检查更新（GitHub Releases）。
- 全量测试 570 项通过。

## v2.20.0（2026-08-15）

- **初始即最干净、最强大**：全新默认——完全智能模式、思考关闭、浏览器可见、工具开启、完成通知/开机自启/最小化托盘默认开启；权限黑名单制默认零限制。
- **欢迎页重写**：简明说明完全智能 vs 纯对话的适用场景，列出可选增强配置（IM / Agent Mail / 密钥保险箱），并给出仅作推荐的安全黑名单（可全部留空）。
- 全量测试 570 项通过。

## v2.19.0（2026-08-15）

- **默认完全放开**：`DEFAULT_PERMISSIONS` 的所有黑名单/审批动作全部为空（blocked_dirs / command_blocklist / network_blocklist / approval_actions = []），用户自行增删，出厂即零限制。
- **全局对话框加大**：`_dialog_shell` 所有对话框初始尺寸至少中档（宽/高都抬升），且 minsize 不低于初始尺寸，底部保存按钮不再被裁切；插件中心/工具中心 minsize 提升到 640×480。
- 本地开发生成物清理：删除 build/dist/backups/evolutions/data/.pytest_cache/__pycache__/config.json 及运行时旧数据，恢复“刚 clone”体验。
- 全量测试 570 项通过。

## v2.18.1（2026-08-15）

- **修复 Agent Mail CLI 可调用性**：新增 `_resolve_agent_mail_cli`（shutil.which + Windows .CMD/.BAT 显式解析，shell=False 安全执行）；修复 `agent_mail` 与 `_agent_mail_run` 重复前置 CLI 导致的 `unknown command "agently-cli"` 参数错误。
- **授权失效处理**：agent_mail 返回 exit 3 / unauthorized / invalid_grant 时，提示用户运行 `agently-cli auth login` 重新授权，不自动重试。
- 全量测试 570 项通过。

## v2.18.0（2026-08-15）

- **Agent Mail 集成（可选）**：新增 `agent_mail` 工具封装 agently-cli——me/list/search/read/send/reply/forward/trash/delete/download 附件；写操作遵循两阶段确认（返回 confirmation-token，AI 必须等用户确认）。
- **配置 UI**：外部服务配置新增「Agent Mail」页签——启用开关 + CLI 路径 + 安装状态提示；默认关闭，未配置时工具返回友好提示、不报错。
- 全量测试 568 项通过。

## v2.17.0（2026-08-15）

- **桌面 RPA（P0）**：新增 `rpa_screen_size / rpa_click / rpa_type / rpa_hotkey / rpa_move / rpa_scroll / rpa_screenshot`（pyautogui），可模拟鼠标键盘操作任意桌面软件；加入默认启用集，默认需审批（高风险）。
- **密钥保险箱（P2）**：新增 `secret_store` 工具，DPAPI 加密托管 API key/令牌，set/get/delete/list，明文不落日志。
- **行动审计可视化（P2）**：系统菜单新增「📋 行动审计…」，查看最近 200 条 actions.log（只记录不拦截）。
- **高风险动作默认审批（P2）**：`approval_actions` 默认包含删文件/数据库/邮件/命令/进程/插件/RPA 等高风险动作，用户可在权限页清空。
- **记忆扩容（P1）**：长期记忆上限 500 → 2000 条。
- **常驻值守（P0）**：新增 `watchdog.py` 崩溃自动拉起（3s~60s 退避）；源码运行开机自启改为 watchdog 守护。
- **新邮件汇总（P1）**：新增 `email_summary` 工具（复用 IMAP 配置，返回可摘要清单）。
- 全量测试 563 项通过。

## v2.16.2（2026-08-15）

- **IM 通道配置 UI**：外部服务配置新增「IM 通道」页签（企业微信群机器人 Webhook、智能机器人 Bot ID/Secret、Telegram Token/Chat ID），敏感字段 DPAPI 加密保存；系统菜单新增「📱 IM 通道配置…」快捷入口。
- **未配置不报错**：无 IM 配置时启动/工具调用静默跳过，返回友好提示「如不需要推送可忽略；系统菜单 → IM 通道配置」。
- **首次使用提示**：欢迎页增加可选提示（不配置不影响使用，不强制）。
- 全量测试 559 项通过。

## v2.16.1（2026-08-15）

- **修复企业微信回复失败（errcode=40008）**：`wecom_aibot.reply_text` 消息体从 `msgtype=text` 改为官方支持的 `msgtype=stream`（finish=True + 唯一 stream id）；`send_text` 主动发送改为 `msgtype=markdown`。新增消息体类型回归测试。

## v2.16.0（2026-08-15）

- **企业微信智能机器人长连接**：新增 `wecom_aibot.py` 通道（基于官方 `wecom-aibot-python-sdk`）。配置 `im_config.json` 的 `wecom_aibot_bot_id` / `wecom_aibot_secret` 后，鲸语启动时自动连接 `wss://openws.work.weixin.qq.com`；收到单聊/群聊@消息后自动交给 AI 处理，并把最后回复发回企业微信会话。支持断线重连、心跳保活、IM 消息状态提示。
- **IM 配置增强**：`_load_im_config` 提示补充 aibot 字段；`deps.py` 新增 aibot/ebooklib/mobi/extract_msg/py7zr/rarfile 可选依赖项。
- **测试**：新增 aibot 帧解析用例；全量 557 项通过。

## v2.15.0（2026-08-15）

- **IM 主动触达**：新增 `im_send`（Telegram Bot / 企业微信群机器人，im_config.json 配置，敏感字段 DPAPI 加密）与 `telegram_poll_updates`（长轮询接收用户消息，游标自动去重）——AI 可主动汇报、用户可随时召唤。
- **浏览器自动化补全**：playwright + Chromium 已安装就绪；`browser_navigate` 保留 open/click/type/fill/submit/select/get_text 多步共享页面。
- **二进制下载**：新增 `download_file` 工具，任意格式流式下载到工作区 downloads/ 或指定目录，200MB 上限、超限自动清理。
- **文件格式扩展**：新增 `epub_read` / `mobi_read` / `doc_read`（antiword/catdoc）/ `msg_read`（extract_msg）；`archive_list` 支持 zip/tar/gz/7z/rar 列目录；`extract_archive` 扩展支持 tar/gz/7z/rar。
- **默认启用**：上述新工具加入 `BUILTIN_TOOL_NAMES`，旧配置升级自动补入。
- **测试**：新增 tests/test_p1p2_tools.py；全量 555 项通过。

## v2.14.0（2026-08-15）

- **权限哲学反转：默认放行 + 黑名单（自由优先，用户掌权）**：`permissions.py` 升级 v2——默认 `security_mode="blacklist"`，AI 拥有全部文件/命令/网络/敏感操作能力，只按用户维护的黑名单拦截；黑名单默认为空，可一键清空/增删。旧 `whitelist` 模式保留可回退。
- **完全智能 = 无限权利**：`full_auto` 下零审批、零开关；`request_permission` 工具在 blacklist 模式下直接提示无需授权，不再弹窗。
- **SSRF 按黑名单拦截**：`_safe_url`/fetch_url/call_api/搜索过滤/自定义工具/fetch_blocked 统一改为 blacklist 模式默认放行，仅命中 `network.blocklist` 拒绝；旧 SSRF 严格判断仅在 whitelist 模式生效。
- **权限 UI 重写**：工具中心「权限」页签改为安全模式切换 + 黑名单管理（禁止目录/命令/网络/审批动作）+ 旧白名单配置折叠保留；概览卡显示黑名单统计。
- **旧配置迁移**：v1 权限文件自动迁移到 v2——过去的 blocked_dirs/shell.blocklist/云元数据 SSRF 保留为初始黑名单，其余全部放行。
- **测试**：SSRF/权限测试适配新模式并新增黑名单放行/黑名单拦截/迁移/旧模式回退用例；全量 543 项通过。

## v2.13.0（2026-08-15）

- **新一轮修复与增强**：①修复 Ctrl+Backspace 多行删除范围错误（字符偏移不再误当行号）；②`call_api` 响应改为流式读取（超 500KB 即断，防大响应内存峰值），WebDAV 上传改为流式发送（不再整文件读入内存）；③`fetch_blocked` 增加 DNS 重绑定 SSRF 校验（域名解析落内网/元数据即拦截）；④`permissions.save` 改为原子写；⑤`_http_client` 增加关闭标记，退出竞态不再重建新客户端；⑥长耗时工具（公众号写作/数据库/WebDAV/下载等）与普通工具线程池隔离，避免慢任务占满快速池；⑦`read_excel` 确认只读模式（read_only=True）；⑧插件中心新增「市场」页签（远程索引浏览/下载/SHA-256 校验安装）；⑨新增自定义主题（颜色 token 可视化配置并即时应用）；⑩新增快捷键自定义（根窗口快捷键可改、立即生效、可恢复默认）；⑪更新包下载后支持 SHA-256/签名校验（防篡改）；⑫`dialogs.py` 按主题拆为 `dialogs/` 包（about_help / data_stats / workspace / session / productivity）。全量测试 537 项通过。
- **隐私安全**：修复隐私模式仍写快照/会话/成功模式/任务记录/最近产物的问题；敏感配置（inbound_token / image_api_key / 邮件 / 数据库 / Webhook）改为 DPAPI 加密存储。
- **SSRF**：新增逐跳重定向 SSRF 校验；`call_api` 默认禁止回环；`rss_fetch` 增加 SSRF/本地文件校验；`image_generate` 下载地址校验。
- **沙箱**：`run_python` AST 检查阻断别名导入、`from os import *`、`from importlib import import_module`、`globals/vars/getattr` 反射等更多绕过。
- **可靠性**：`_pending_send` 改为队列，连续发送不再丢消息；退出保存会话改为同步落盘；`ensure_client` 加锁；多处消息快照加锁。
- **工具正确性**：strict 模式不再破坏自由对象/强制可选参数必填；`call_api`/自定义工具响应限流；解压/打包增加 zip 炸弹与总量限制；CSV/PDF 改为惰性读取；MySQL 增加慢查询超时；`run_tests` pytest 支持指定路径；子代理增加重试；`_SEARCH_HEALTH` 加锁。
- **测试**：修复无效断言、环境依赖跳过、CI 增加 Python 3.9；新增 run_python 绕过与 SSRF 重定向回归用例。全量 525 项通过。
- **后续加固**：WebDAV 下载改为流式写盘；`_drain_ui_queue` 重构为逐消息容错；侧栏宽度常量统一走 `LAYOUT`；移除自证式布局测试。全量 524 项通过。
- **模块拆分**：新增 `uiutils.py`（CappedList/MAX_BLOCKS/index_num）、`security.py`（SSRF 校验函数）、`db_utils.py`（只读 SQL 校验 / 变更预览 / 表格格式化）、`persistence.py`（原子 JSON 写入）、`pdf_utils.py`（页码范围 / 中文字体 / Markdown 转 PDF 片段）、`proc_utils.py`（进程树终止）、`net_utils.py`（共享 HTTP 客户端 / 重定向校验）、`search_utils.py`（搜索解析 / 去重 / 安全过滤）、`layout.py`（布局常量）、`themes.py`（主题 token）、`deps.py`（可选依赖清单）、`config_defaults.py`（默认配置 / 系统提示词 / 内建工具 / 行为指令 / 更新源 / 场景思考默认值）、`roles.py`（内置角色）、`templates.py`（任务模板 / 试玩任务）、`app_utils.py`（布尔转换 / 空壳目录 / 清理 / 干净退出 / 隐私日志）、`render_utils.py`（流式 Markdown 切分 / 代码块切分）、`ui_utils.py`（菜单销毁）、`migration.py`（旧数据迁移）、`user_tools.py`（自定义工具加载缓存）、`profiles.py`（Profile 配置读写）、`config_utils.py`（配置加载 / 规范化 / 保存）、`stores.py`（最近产物 / 模式 / 失败 / 任务日志 / 记忆 / 调度等 JSON 存取）、`session_utils.py`（会话 ID 工具）与 `dialogs.py`（关于/帮助/余额/用量统计/依赖状态/失败模式/任务记录/检查点/最近产物/工作目录/数据清理/工作区文件树/历史会话库/命令面板/上下文详情/会话轨迹/批量任务/FIM/回复变体/收藏消息/自我进化提案/功能建议/自我审查/插件安装引导/欢迎页对话框）；`shared.py` 新增 `defer_until` / `budget_thinking`；`exporters.py` 新增 `build_markdown`；新增 `MODULES.md` 记录模块拆分清单。`main.py` / `deepseek_client.py` 改为导入复用，为后续继续拆分打下基础。

## v2.12.11（2026-08-15）

v2.12.10 之后的 13 个提交汇总（源码包与本地代码对齐）：

- **搜索能力**：search_web 增强（num/offset/since/until/site 参数 + 多引擎聚合去重）、搜索引擎池化（新增 360 搜索 + 健康度管理）、search_realtime 实时通道（Hacker News 热点/搜索）、search_github 垂直源、rss_fetch 精选预置源
- **能力扩展**：call_api 万能接口（SSRF 防护 + 内网白名单）、自动经验复盘、system_status 系统自检
- **修复**：fetch_blocked 分发签名、search_web site/offset 参数保证生效、流式 usage 统计恒为 0、设置面板布局、滚轮速度、启动窗口几何
- **品牌**：GitHub 仓库更名为 WhaleTalk，更新机制接入新仓库
- **文档**：README 重写为正式产品介绍，CHANGELOG 独立归档

## 开源后新增（2026-08）

| 提交 | 说明 |
|------|------|
| 47fe961 | call_api 限制放宽：超时 180s / 响应 500KB / 请求头 16 个；新增 call_api_allowed_hosts 内网白名单（SSRF 防护保持） |
| cbe05e6 | 能力增强：call_api 通用 API 工具（SSRF 防护）、自动经验复盘、system_status 系统自检 |
| 02af26f | P1/P2：search_realtime 实时通道（Hacker News）、rss_fetch 精选预置源 |
| 7bddefe | P0 修复：fetch_blocked 分发签名错误、search_web site/offset 参数保证生效 |
| b66ea80 | 搜索引擎池化：新增 360 搜索、引擎健康度管理、search_github 垂直源 |
| ad909ad | search_web 增强：num/offset/since/until/site 参数 + 双引擎并行聚合去重 |
| dc22647 | 启动默认最大化显示（铺满工作区天然居中） |
| aab1157 | 修复启动窗口几何超屏（偏右下方/底部在屏外） |
| 1c85778 | 修复设置面板收起再展开后输入框变宽、挤压右侧栏 |
| 3c72fb0 | 滚轮滚动速度修复（每格 1 行 → 3 行） |
| 2809032 | 修复流式对话累计输入/输出恒为 0（openai SDK 2.x usage 捕获） |
| 1bf500f | 同步本地主版本 v2.12.10 完整功能至开源仓库 |

## v2.x
| 版本 | 说明 |
|------|------|
| 2.12.10 | **修复公众号写作在思考模型下的 LLM 调用失败**：`run_wechat_writer(topic=...)` 报「LLM 调用失败：模型返回空内容」——切换 `deepseek-v4-pro` 等**思考模型**后，响应 `content` 为空、推理在 `reasoning_content`，wechat_writer 内部 LLM 封装（llm.py）只读 `content` → 空内容。修复：①请求显式 `thinking: disabled`（写作/选题场景内容直出），旧端点 400 时自动降级重试；②响应解析回退 `reasoning_content` 兜底；③**用户显式指定主题（topic_override）跳过历史查重**——去重只约束自动选题，用户决策优先（此前 LLM 精判误伤"DeepSeek Harness"指定主题）；全量测试 475 通过；实测 dry-run 完成（2585 字、质检 100 分） |
| 2.12.9 | **信源深度扩展 + 按需加载的「飞机包」能力**：①**信源扩充 4 组**——国内论坛组（v2ex / 虎扑 / 吾爱破解）、国际论坛组（reddit / lobste.rs / slashdot / phoronix）、被墙论坛组（linux.do / hostloc / 龙空）、微博贴吧组（RSSHub 公共实例），`enabled_groups` 机制控制启用（**默认仅启用国内可达组**，被墙组需显式加入并配合 use_blocked）；②**fetch_blocked 工具**（按方案文档落地 + 增强）：自动发现 mihomo/clash 订阅缓存 HTTP 节点（并发测速选最快 + **节点池 10 分钟 TTL 缓存**）→ curl_cffi Chrome 指纹过 Cloudflare → 无 curl_cffi 自动降级标准库 TLS-in-TLS；**SSRF 防护内建**（回环放行、内网/元数据阻止）；③**合规设计**——fetch_blocked.py 独立模块，**不进默认启用集**（工具中心勾选才启用），分享/开源剔除该文件即无此能力，规避传播翻墙软件风险；④**公众号写作集成**——`run_wechat_writer` 新增 `use_blocked` 参数；sources.py 被墙源直连超时/失败后**自动经代理升级重试**（linux.do/v2ex 等素材实测进入素材池）；全量测试 470 通过 |
| 2.12.8 | **修复公众号写作能力降级**：核心工具 `run_wechat_writer`（采集→选题→LLM 写作→质检→存草稿箱）与 `publish_draft` **不在默认启用集 BUILTIN_TOOL_NAMES**（同类 `daily_brief` 却在），v2.12.5 移除场景包后（创作包原含 publish_draft）标准模式失去公众号能力——模型不再调用工具，退化为普通对话写作（无采集/选题/质检链路），即"能力变差"。修复：两工具加入默认启用集（安全属性：只产草稿不发布，发布权在用户；permissions 白名单已含 publish_draft），normalize 升级合并自动为所有旧配置补入；用户 config 已即时修复；dry-run 文案修正（明确"未写入草稿箱"）；回归测试（默认集/升级合并/schema 完整）；dry-run 实测链路完好（2489 字、质检 100 分）；全量测试 451 通过 |
| 2.12.7 | **修复工具 schema 400（missing field 'items'）**：4 个内置工具（write_csv.rows / write_excel.data / chart_data.data / subagent_run.tasks）的 array 参数缺 `items` 字段，DeepSeek API 直接 400 拒绝整轮请求（`阅读程序` 等场景复现）。已补齐 items（结构化类型或宽松 `{}`）；并新增**递归兜底 `_patch_array_items`**——每次请求前扫描所有工具（含用户自定义工具/插件工具）schema，`type: array` 缺 `items` 自动补齐，防御第三方 schema 遗漏导致的同类 400；深层嵌套（object 属性里的 array）同步覆盖；strict 模式 `_strictify_schema` 本就保留 items 无影响；全量测试 448 通过 |
| 2.12.6 | **SSRF 防护分层（消除本地开发阻挡）**：修复 `已阻止访问内网/回环地址` 阻挡 `http://localhost:3000` 等本地开发验证——**回环（localhost/127.0.0.0/8/::1）默认放行**（本地服务器验证是最高频正当场景）；**内网/链路本地/保留网段仍阻止**，但工具中心 → 权限页签新增「SSRF 信任主机」白名单（IP/主机名/CIDR 网段，如 192.168.1.0/24、NAS），保存即时生效（写 config.json + 运行时同步）；**云元数据 169.254.169.254 永远硬阻止（白名单不可豁免）**；DNS 重绑定防护保留（域名解析落内网仍拦截，解析到回环按本地验证放行）；**搜索链接过滤保持严格**（结果来自外部，是 SSRF 注入源，回环不放行）；自定义工具 endpoint 回环放行（用户注册的本地服务）；修复工具中心底部「保存更改」回调被误清空的隐藏 bug（上轮保存按钮虽显示但回调丢失，本次彻底生效）；全量测试 445 通过 |
| 2.12.5 | **自主模式 = 任务能力 + 工具中心保存修复**：①**删除场景包（办公/开发/创作）**——"任务能力"与自主模式语义重叠，完全多余：**完全智能 = 全部工具**（运行时自动启用内置+自定义全部工具，为开发/创作而生）、**纯对话 = 无工具**（不传工具 schema）、**标准 = 按工具中心勾选**；运行时语义不污染 enabled_tools 配置（切换模式不再覆盖手动工具配置）；②**配套提示词设计**——新增内置「智能体」角色（目标先行 / 规划执行 / 产物落地 / 验证闭环 / 结果汇报，思考档 max），完全智能模式切换时状态栏提示建议应用；③**修复工具中心无保存按钮**——工具设置/权限页签面板化后保存回调被丢弃（勾选改动关窗即丢），新增底部「💾 保存更改」统一保存栏（收集两个面板保存回调，面板内提示未保存即不生效的语义）；工具设置页签在完全智能/纯对话模式下显示"勾选仅作为标准模式默认集"；④工具中心概览新增「任务能力」卡片（当前模式语义常显）；⑤代码输出建议从"启用开发场景包"改为"切换完全智能模式"；⑥`_apply_plugin_scenario` 注释/文案同步（与自主模式分层一致）；全量测试通过 |
| 2.12.4 | **UI 提示校正 + Bug 修复 + 状态可视化**：①**状态栏角色常显**——右段新增「🎭 角色名」（模型 · 角色 · 场景 · 思考），当前人格全程可见；角色识别加缓存（状态栏高频调用防读盘，用户角色保存时失效）；②**场景包确认弹窗**——应用前列影响清单（工具数/思考档/写文件/命令/审批 + 人格保持不变），取消回退下拉；③**修复场景包空值误导**——选空仅清除标记，提示改为「已退出场景包（当前工具/权限保持不变）」而非虚假的"已恢复手动配置"；④**修复插件场景覆盖人格**——与三层分层一致：插件场景只应用任务能力（工具/思考），建议人格提示词**单独弹窗询问**（拒绝保持当前人格）；⑤**修复 OCR 结果丢失**——OCR worker 曾走已删除的语音队列（"speech"）导致识别结果无人消费，改为独立 "ocr" 队列 + 输入框插入；⑥**过时路径文案校正**——菜单重构后所有"工具 → 权限/插件/流程/进化"提示更新为新路径（🛠 工具中心 → 权限、🧩 插件中心、自动化 → 流程管理）；权限拒绝提示（permissions.py）同步更新；⑦欢迎/关于 "90+" → "100+" Agent 工具；⑧错峰图标 ⛰ → 🌙；strict 菜单 label 修正（自动启用 Beta API）；⑨删除使用中的角色时提示"显示为自定义"；⑩工具中心概览新增「人格」卡片；全量测试 433 通过 |
| 2.12.3 | **角色管理完整化 + 三层职责分离**：①**角色 CRUD**——用户自定义角色（user_roles.json）新增/编辑/删除/分类，内置角色只读（可复制内容到新增）；「角色与提示词」对话框左侧按「内置/我的角色」分组展示（分类二级），当前角色 ✅ 高亮，右侧预览（描述/思考档/提示词全文）+「✍ 自定义」编辑；②**三层职责分离消除冲突**——**场景包不再写 system_prompt**（此前办公/开发/创作直接覆盖人格提示词，与角色冲突）：场景包=任务能力（工具/权限/思考档）、角色=人格（system_prompt）、场景=模型参数（温度/采样）；设置面板各分组加职责说明（"场景=模型采样参数"、"场景包=任务能力（不影响人格）"、"人格=系统提示词"）；③`apply_role` 支持用户角色；`_current_role_name` 在合并集（内置+用户）匹配；④测试——用户角色 CRUD 持久化、识别、应用、场景包不覆盖人格；全量测试 426 通过 |
| 2.12.2 | **角色与提示词统一（消除重复入口）**：①概念模型明确——**角色 = 系统提示词预设**，两者操作同一字段；②**统一对话框**「角色与提示词」——左侧列表（7 预设 + ✍ 自定义，当前角色 ✅ 高亮）、右侧详情（描述/思考档/提示词全文预览；自定义可直接编辑）；③**当前角色自动识别** `_current_role_name`（提示词与预设完全一致 → 角色名，否则"自定义"）；④**应用点可视化**——设置面板新增「AI 人格」组常显「🎭 当前角色：X」，角色应用/自定义保存/启动均联动；⑤**入口收敛**——删除独立「系统提示词」对话框（edit_system_prompt -52 行）与能力扩展菜单的「角色库」重复入口，设置菜单「AI 行为」唯一入口 + 设置面板直达；⑥`apply_role`/`_apply_custom_prompt` 统一走缓存警示 + 状态联动；⑦测试——角色识别（预设/自定义）、对话框结构（预设+自定义项）、应用状态联动；全量测试 424 通过 |
| 2.12.1 | **功能减法（方向明确后的收敛）**：移除 4 项被替代/无下游的功能入口——①**语音输入**（System.Speech 质量差，speech_to_text 工具更好）：删除输入框 🎤 按钮、_start_speech/_insert_speech/队列分支（朗读保留）；②**反馈收集**（无下游消费的死功能）：删除右键 👍/👎、反馈记录对话框/菜单/命令面板项（-99 行）；③**示例任务（一键体验）**：从工具菜单移除级联（教学任务完成使命，欢迎页入口保留，_run_playground 保留）；④**配方管理对话框**：被流程体系替代（workflows recipe 步骤已引用 patterns.json 成功模式），删除 show_recipes 与菜单/命令面板入口（底层记录保留）；⑤README 功能清单同步删减；全量测试 420 通过 |
| 2.12.0 | **菜单 = 导航按钮（精确分类重构）**：①**顶级菜单 7 个**——新增「自动化(A)」独立菜单（定时任务/流程管理/知识库/任务检查点/项目任务记录/每日简报），Alt 快捷键覆盖 F/E/V/T/A/S/H；②**工具菜单精确级联**——中心入口（工具中心/插件中心）置顶直达 + 六个分组级联：账户与用量（查余额/用量/预算/上下文/模型对比）、任务与模板（任务模板▸/示例任务▸/批量/简报/纪要/轨迹）、文件与产物（工作目录/文件树/最近产物/进程终端）、能力扩展（自定义工具/Profile/提示词库/角色库/配方/FIM/依赖状态）、🧬 自我进化、系统（失败模式/推送配置/OCR/数据清理/命令面板）；③**设置菜单分组**——AI 行为（系统提示词/角色库/strict 工具模式）/ 应用行为（完成通知/项目上下文/隐私/自启/托盘）+ 保存配置；④**编辑菜单分组**——消息（重发/重生成/变体/续写）/ 剪贴板与复制 / 查找与轨迹 / 数据与分享（收藏/记忆/反馈/分享/朗读）；⑤视图菜单新增 ⛶ 全屏模式（F11）；⑥**工具中心概览导航网格**——快捷操作行（余额/用量/预算/对比/上下文）+ 导航行（定时/流程/知识库/检查点/任务记录/产物/目录/失败模式/插件中心）9 个聚合按钮；⑦新增 `_menu_by_title` 顶级菜单映射（测试/主题定位）；全量测试 420 通过（新增 test_ui_menu 8 项） |
| 2.11.3 | **应用级尺寸自适应（窗口跟随主窗口，非屏幕比例）**：①`_hub_size` 改为**以主窗口为参照**——非全屏 = 主窗口 90-95% 宽×高（插件中心 90%×93%、工具中心 92%×94%，浏览器新标签页式接近充满）、F11 全屏 = 屏幕 85%×85%（四周留边视觉舒适）；②`_screen_scale` 基准从屏幕高度改为**主窗口宽度**（1000≈1.0、1474≈1.47、封顶 1.9）——对话框档位/预览窗随主窗口呼吸，大屏窄屏统一比例（1474 主窗下对话框档位 619/766/943）；③实测：主窗口 1474x921 → 插件中心 90%×93%、工具中心 92%×94%、全屏下 1740x979；④测试——hub 跟随主窗口比例、全屏留边、scale 宽度基准值域；全量测试 412 通过 |
| 2.11.2 | **浏览器式可见性优先（居中/全屏/防截断）**：①**全局居中体系** `_center_geometry`——所有对话框（_dialog_shell）/工具中心/插件中心/文本图片预览窗**打开即居中于主窗口**（视觉重心略高，屏幕内校验，记忆位置仍优先）；②**F11 无边框全屏**——全屏=上下左右铺满无边框（浏览器式），退出恢复原几何；③**防截断**——插件中心两页列表+详情补滚动条（此前无滚动是"元素显示不全"主因）、权限面板补滚动容器（内容多时底部不再被截断）；④主窗口启动居中校验（1474x921+287+105 @1152p）；⑤测试——居中几何屏幕内校验、对话框居中、F11 切换、插件中心滚动条 ≥4；全量测试 410 通过 |
| 2.11.1 | **屏幕自适应（大屏 PC 适配）**：①`_screen_scale` 自适应系数——基准 900 逻辑高（≈720p），1080p→1.2、2K/4K→1.6 封顶；②**对话框档位按系数放大**（_dialog_shell 内吸附到放大后档位，420/520/640 → 537/665/819 @1.28），消除大屏局促；③**主窗口默认几何**——屏幕 72% 宽 × 80% 高（上限 1680x1050，下限布局最小尺寸），1280x820 → 1474x921 @1152p；④**中心窗口** `_hub_size`——工具中心/插件中心按屏幕 ~54-56%×60-62%（上下限 680-1440 × 520-900）；⑤**预览窗**——文本/图片预览随系数放大（图片适配上限 900x650）；⑥**默认字号提升** `_apply_screen_font_default`——仅当用户未自定义字号时按屏幕高提升（1080p→11、≥1300→13）；⑦测试适配——对话框吸附测试改为通用断言（档位递增/比例/吸附成员），新增系数值域与基准测试；全量测试 406 通过 |
| 2.11.0 | **UI 设计语言升级：菜单 → 正式页面**：①**工具中心**（Ctrl+Shift+T）——正式窗口三页签：概览（模型/今日用量/依赖就绪度/工作目录/安全状态卡片 + 查余额/用量/预算/知识库/定时/流程快捷入口）/ 工具设置（全部工具启停，`edit_tools` 重构为可嵌入 panel）/ 权限（行动能力闸门，`edit_permissions` 重构为 panel）；②**插件中心**（Ctrl+Shift+P）——三页签：我的插件（图标列表+详情 + 导入/导出/场景重应用/启停/卸载 + **拖拽 .wtplugin 直接导入**）/ 画廊（示例插件+详情+一键安装）/ 工坊（需求输入+AI 生成）；③**菜单瘦身**——工具菜单顶部为两大中心入口 + 高频直连，工具设置/权限/插件三件套移入中心，删除 350+ 行旧对话框重复代码；旧入口（show_plugins 等）自动转发到中心（向后兼容）；④快捷键 Ctrl+Shift+T/P；⑤工具设置/权限面板重构为返回保存回调的 panel 组件（中心与对话框共用）；全量测试 404 通过 |
| 2.10.0 | **插件体验全面升级**：①**安装后引导卡片**——装完自动弹出引导（使用方式 + 一键试用：技能=直接插入输入框 / 流程=立即运行 / 场景=应用配置），让用户 30 秒感知插件价值；②**共用安装流程** `_install_plugin_file`——解析 → **重复安装检测（同名已装提示覆盖更新：先精确卸载旧条目再装新版）** → 依赖自检确认 → 安装 → 场景询问 → 引导卡片，filedialog 与拖拽导入共用；③**详情渲染** `_plugin_detail_text`——图标 + 名称/版本/作者 + 能力明细（逐个工具/技能/流程步骤数/场景）+ 缺失依赖 + 使用方式；④**画廊升级**——emoji 图标（示例插件 📕📊📋）+ 左列表右详情双栏 + 已安装版本判断 + 安装走引导；⑤**管理升级**——图标列表 + 详情双栏 + **卸载影响清单**（将移除 N 工具/N 技能/N 流程）+ 拖拽 .wtplugin 直接导入（DND）；⑥修复 `_refresh_user_tools_cache` 提升为实例方法（共用安装流程调用）；全量测试 401 通过 |
| 2.9.1 | **插件调用闭环 + 菜单重组**：①**流程手动运行**——「流程管理」新增「运行选中」按钮（确认后立即 run_workflow，补上用户手动触发流程的缺口）；②**场景重应用**——插件管理新增「应用场景配置」按钮（scenario 随时重应用，不再限于安装时一次）；③**技能注入 AI**——已安装插件技能清单注入动态上下文（`_plugin_skills_hint`），AI 在对话中知晓用户可用模板并在相关任务中直接完成或建议；修复 prompts.load_prompts 丢弃 `_source` 标记导致技能来源不可识别；④**工具菜单重组**——新增「🧩 插件」独立分组（插件管理/画廊/工坊/依赖状态），依赖状态与失败模式库归位（依赖→插件组、失败模式→系统组），消除布局混乱；⑤对话框使用方式提示（工具=AI 自动调用 · 技能=⚡指令 · 流程=AI/手动运行）；全量测试 398 通过 |
| 2.9.0 | **插件画廊 + 会话轨迹**：①**内置示例插件**——sample_plugins/ 随程序分发 3 个高质量示例（小红书文案助手/周报生成器/会议纪要助手），演示插件能力并为 AI 造插件提供范例；②**插件画廊 UI**——工具菜单「🛍 插件画廊」：示例插件列表（可安装/已安装状态）+ 一键安装（复用 apply_plugin 链路），双击即装；③**会话轨迹视图**——show_session_timeline 从消息级升级为 blocks 级混合时间线（`_timeline_items` 纯函数可测）：用户/助手回复/思考/工具调用（✅❌+参数+结果摘要）/系统事件（压缩、任务完成、中断等 note/error），双击可跳转原文，不可跳转条目（工具/事件/思考）明确提示；④README 插件体系章节补充画廊与 AI 生成说明；全量测试 396 通过 |
| 2.8.0 | **🧩 插件工坊（AI 造插件，差异化之路核心）**：①`create_plugin` 工具——AI 根据需求生成并安装 .wtplugin 插件：简化工具描述自动转换完整 schema（name/endpoint/method/params），支持工具/技能/流程/场景任意组合，生成后立即生效；②权限整合——create_plugin 加入 ACTION_TOOLS 审批闸门（confirm 模式弹窗确认，auto/full_auto 直接放行）；③插件工坊 UI——工具菜单「插件工坊」：示例需求引导 + 需求输入框 → 发送给 AI（引导 AI 用 create_plugin）；④安装报告含缺失依赖提示，数据文件变更经 mtime 缓存自动失效（无需重启）；⑤默认工具列表加入 create_plugin；全量测试 392 通过（新增 6 项） |
| 2.7.0 | **🧩 插件体系（零代码能力扩展，差异化之路起点）**：①`.wtplugin` 插件格式——工具/技能（提示词模板）/流程/一键场景的组合包，单文件 JSON 可分享安装；②`plugins.py` 模块——校验/解析/列表/应用/卸载/启停：安装合并进 user_tools.json、prompts.json、workflows.json（条目带 `_source: plugin:<slug>` 来源标记），**卸载/停用精确移除本插件条目，用户手动添加的同名能力不受影响**；③插件管理 UI——工具菜单「🧩 插件管理」：列表（✅/⏸ 状态）+ 详情 + 内容预览 + 依赖自检（requires 缺失提示）+ 导入（filedialog+确认）/导出分享/停用启用/卸载；④插件场景配置一键应用（思考档/系统提示词/推荐工具，联动现有场景机制）；⑤README 新增插件体系章节（格式/安装/卸载/分发说明）；全量测试 386 通过（新增 test_plugins 12 项） |
| 2.6.0 | **依赖自检 + 压缩事实提炼**：①**依赖状态**——17 项可选能力清单（Pillow/pystray/playwright/faster-whisper/PyMuPDF/reportlab/python-docx/pptx/feedparser/qrcode/pyzbar/diskcache/imageio-ffmpeg/markdown/pywin32/tkinterdnd2/tiktoken）统一检测：已装 ✅ / 缺失 ⚠ + 安装命令，工具菜单「🔌 依赖状态」查看，打包 exe 排查利器；②**压缩事实提炼**——上下文压缩摘要器同时输出「关键事实」清单（事实/决策/待办，每条 - 前缀），随摘要注入后续对话，摘要消息显式标注可长期引用要点；③**启动性能观测**——初始化按阶段计时（配置/UI 构建）写日志，主程序记录启动与运行总时长，为后续优化提供基线；全量测试 374 通过 |
| 2.5.0 | **主动助手（每日简报）+ 对比参数化**：①**每日简报**——新增 `daily_brief` 工具：复用 WeChat Writer 采集引擎（RSS+搜索+关键词过滤）→ 复用当前对话客户端（模型一致）LLM 提炼要点与点评 +「今日趋势」→ 保存工作区 briefs/brief_YYYYMMDD.md；支持 topic 关键词过滤与 max_items；工具菜单「📰 生成今日简报」一键入口（AI 走工具链，产物入最近产物），可配合 schedule_task 定时生成晨报；②**模型对比参数化**——「模型对比」改为弹窗：两个可输入 Combobox（候选 = 内置模型 + 各 Profile 模型名），支持任意模型名自由输入，相同模型校验；③默认工具列表加入 daily_brief；全量测试 370 通过 |
| 2.4.0 | **产物应用内预览 + 更新下载**：①**应用内预览**——`_open_path` 统一入口：md/txt/代码/JSON/CSV 等在应用内预览（Markdown 走 mdparse 渲染，粗体/代码/链接/标题样式可点击，链接仅放行 http(s)），图片（PIL）等比缩放适配 800x600，右上角「用系统程序打开」回退；可执行文件等保持系统打开；②**更新包应用内下载**——update_url 配置的 latest.json 中 url 指向直链安装包（.exe/.zip/.7z/.msi）时，应用内下载到「下载/WhaleTalk 更新」目录（后台线程 + 2GB 限流），完成弹窗提示打开所在文件夹，无需跳转浏览器；③预览分类/渲染/图片 4 项 UI 测试；全量测试 364 通过 |
| 2.3.0 | **任务可靠性（断点续跑 + 省钱）**：①**自动断点**——工具链每完成一步自动持久化检查点（auto 标记 + 任务名/工具链摘要，隐私模式跳过），无需 AI 主动保存；②**一键续跑**——任务中断/停止/崩溃/重启后，聊天区出现可点击「▶ 从断点继续」（一键发送恢复指令，AI 先 task_checkpoint_load 再续跑），正常完成自动清除自动断点（手动检查点保留，task_checkpoint_clear 仅清 auto）；③**预算感知思考降档**——接近月度预算 80% 时 auto/max 思考档自动降 high 并提示（手动选择的 low/medium/high 不干预），纯函数化可测；④**更新通道落地**——检查更新源改为 config.json 的 update_url（支持 latest.json：version+url），未配置时提示明确，启动自动检查联动；全量测试 360 通过 |
| 2.2.0 | **高峰错峰 + strict 工具模式**：①**高峰错峰执行**——定时任务「错峰」选项：触发时刻处于高峰时段（9-12 / 14-18）时自动顺延到最近空闲时段（12:00 / 18:00，已过则次日 0:00）执行，官方峰谷定价空闲价仅为高峰一半；面板勾选/AI 用 schedule_task(off_peak=True) 皆可，调度器用 defer_until 字段持久化顺延状态（time/cron 当天一次语义保持，every 型自然错峰）；②**strict 工具模式（Beta）**——设置菜单一键开启（自动启用 Beta API）：所有工具 schema 自动规范化为 strict 格式（全部属性 required + additionalProperties=false，递归处理嵌套 object / items / anyOf），模型输出 Function 调用严格遵循 JSON Schema，减少参数格式错误；③错峰顺延时刻纯函数化（_defer_until）可测；全量测试 353 通过 |
| 2.1.0 | **思考模式深度优化（超越官方开箱体验）**：①思考档位对齐官方完整映射表——恢复 medium/xhigh 档（官方映射 medium→high · high→high · xhigh→high · max→max，修正此前 xhigh→max 的错误假设），UI 提供 none/low/medium/high/xhigh/max 六档 + auto 智能路由；②**思考成本优化**——无工具调用的历史轮次发送时自动剥离 reasoning_content（官方规则：该内容在后续轮次会被 API 忽略，不传即省每轮数千 token 输入费），带工具调用的轮次完整回传（官方要求）；③**缓存友好消息布局**——恒定的 json_hint 保持最前、可变的记忆注入追加在末尾（system 消息位置任意），记忆/项目上下文刷新不再破坏稳定前缀，最大化官方硬盘缓存命中（前缀完整匹配规则）；④**动态注入分离**——长期记忆+工作目录+行为指令走稳定 system 注入，项目上下文/检查点/成功模式/任务记录/失败模式/相关文件走 trailing_text 追加到本轮 user 消息尾部（不污染会话历史）；⑤**JSON 输出自校验重试**——输出自动 json.loads 校验，解析失败自动追加修正提示重试一次（官方明示 JSON 输出有概率非法，应用层救回）；⑥auto 智能路由增强——多步骤指令（编号/步骤式 ≥3 条）自动升级思考深度；全量测试 347 通过 |
| 2.0.0 | **V4 正式版适配（鲸语正式版 GA）**：①模型适配——DeepSeek-V4-Flash-0731 / DeepSeek-V4-Pro-0813 正式版（MODELS 记录版本号与 1M 上下文 / 384K 输出上限）；②**新峰谷定价体系**（2026-08-17 生效）——PRICING 更新为官方高峰价（flash 3.0/9.0/缓存命中 0.10，pro 9.0/27.0/0.30 元每百万 tokens），estimate_cost 按「空闲时段=高峰一半」自动打折（统计/预算/省钱报告即时准确），峰谷判断下沉 shared.py 与客户端共享；③思考档位对齐官方——移除 xhigh，正式档位 none/low/high/max + auto 智能路由（low/high/max 直接透传 reasoning_effort）；修复 auto 判简单任务时误传 reasoning_effort="none" 的隐患（改走禁用思考+采样参数路径）；④输出上限放宽——max_tokens 上限 65536→393216（V4 最大输出 384K）；⑤缓存警示文案动态化——按当前模型高峰价显示命中/未命中差价（不再写死 0.02/1）；⑥高峰提示文案更新为「按高峰价计费（空闲为一半）」；全量测试 340 通过（新增 V4 GA 适配 10 项） |
| 1.12.0 | **自动化与常驻体系**：①定时任务补跑——程序未运行时错过的任务启动时自动补执行（time 型补当天一次、cron 型补最近一次匹配，不积压）；②三层自动化打通——流程步骤支持引用配方（`{"recipe": "配方名", "text": "目标"}` 自动注入已验证工具链），定时任务新增 workflow 动作（到点自动运行流程，UI 校验流程存在性）；③系统托盘常驻——pystray 托盘图标（显示/隐藏/退出，回调走 UI 队列线程安全，线程崩溃检测防窗口锁死），设置菜单「关闭时最小化到托盘」开关（不可用/启动失败时提示并回滚）；④开机自启——HKCU Run 键注册（自动探测 venv pythonw / 打包 exe），设置菜单一键开关；⑤失败模式库——AI 工具执行失败自动积累（工具/参数/错误/时间，同错去重上限 50 条），注入「已知失败模式」上下文引导 AI 规避已知坑，工具菜单查看/清空；⑥任务中断检测——**修复"回复到一半误报任务完成"**：`_consume_stream` 捕获 finish_reason，输出达 max_tokens 上限被截断 / 流式连接中途断线 / 工具调用流截断 / 工具轮数耗尽均通过 on_truncated 通知 UI，任务报告区分「任务完成 ✅」与「任务中断 ⚠」（附继续路径指引），纯对话截断显示「回复中断」，桌面通知/任务面板同步区分；⑦代码去重——cron 引擎/PATH_RE/OCR 脚本抽入 shared.py（消除 main 与 deepseek_client 双份实现漂移）；⑧修复 edit_file 正则替换串反向引用被解释（`\1`/`\\` 静默改写，改 lambda 原样替换）、wechat_writer 缺失 markdown 依赖声明、测试死代码断言；全量测试 330 通过 |
| 1.11.0 | **UI 布局定版（Layout Specification v1.0）**：统一 LAYOUT 尺寸常量系统（窗口 1280x820/minsize 880x620、侧栏 260(200-420)、面板 280(240-480)/文件视图 460、菜单 34/状态栏 30、内容列 560-860）；**核心修复输入区与聊天内容列同宽对齐**（1280 窗口错位 96px→0，四档窗口全部对齐）；窗口几何记忆（config window_geometry 恢复+屏幕内校验）；紧凑模式重校准（≤1120 收侧栏、≤1000 收面板，窄窗优先保聊天，内容列物理容器让步防越界）；对话框三档规范化（420/520/640 + 高 300/420/460/540/620 自动吸附，26 个既有对话框全部归一）；状态栏右段收窄（context 条 120px）；全量测试 312 通过（新增 test_ui_layout 13 项） |
| 1.11.0 | **UI 定版大版本**（完整清单）：①品牌一致性——导出 MD 头/窗口标题/splash 启动界面统一鲸语品牌（清除 DeepSeek Assistant/DeepSeek 引擎残留），关于/帮助/余额查询/用量统计/导出成功 5 类弹窗从系统 messagebox 升级为品牌对话框，欢迎页更新；②菜单栏——新增「视图」菜单（主题/字号/Markdown/面板显隐/建议开关），工具菜单 6 组功能分区，试玩→示例任务，新增 Alt+F/E/V/T/S/H 菜单快捷键；③状态栏三段式信息分级（左=模式/目录/统计/预算，右=模型/场景/思考）；④主题 token 定版——新增 hover/note/mention/quote_bg/input_placeholder 五色（菜单悬停、时间戳、引用块、占位符全部接入）；⑤字号规范——fsz=8 与 8pt label 全量统一 9pt（main 73 处 + 面板 4 处）；⑥侧栏「会话」→「对话」+ 按钮文案统一；⑦设置面板外观组补字号标签；全量测试 299 通过 |
| 1.11.0 | **UI 定版大版本**：品牌一致性（导出 MD 头/窗口标题统一鲸语品牌、关于/帮助升级为品牌对话框、欢迎页更新）；菜单栏重构（新增「视图」菜单：主题/字号/Markdown/面板显隐/建议开关；工具菜单按 6 组功能分区：账户与用量/任务与模板/能力管理/数据与文件/自我进化/系统；「试玩任务」更名为「示例任务」）；状态栏三段式信息分级（左=模式/目录/统计/预算，右=模型/场景/思考）；侧栏命名与字号规范（「会话」→「对话」、8pt 小字统一 9pt、新增 toggle_sidebar 左侧栏显隐）；全量测试 299 通过 |
| 1.10.17 | 产物可见性全面升级：①📦 产物条——输入框上方常驻显示最近产物（打开/所在文件夹/复制路径/关闭），工具结果出现即更新；②📂 文件面板——右侧设置面板改双 Tab，文件视图树形浏览（工作区/草稿箱/最近产物/数据目录，懒加载、双击打开、右键菜单含注入输入框），自动加宽 430px；③公众号草稿统一写入工作区 drafts/（与 publish_draft 同目录，产物面板直达）；全量测试 297 通过 |
| 1.10.15 | 公众号自动写作工具（按《wechat_writer_公众号自动写作工具方案.md》PRD）：新增独立包 wechat_writer/（config/sources/topic/writer/quality/history/output/llm/main，9 模块零 GUI 依赖）+ 注册为 run_wechat_writer 工具（文档创作组）；真实核验通过：真实 RSS 采集→LLM 选题（两次运行主题自动去重）→三阶段写作（初稿缺来源标注自动重写）→质检 100 分→草稿箱/存档/HTML 落盘；修复 knowledge_index 增量复用秒级 mtime 误判（改纳秒）；全量测试 278 通过 |
| 1.10.14 | 新增 9 个工具（按 PRD 需求文档）：pdf_extract（PyMuPDF 文本/表格/元数据/页码范围/扫描件提示/加密提示）/ pdf_create（reportlab + Markdown 渲染 + 中文字体自动嵌入 + 与 pdf_extract 闭环）/ docx_read（标题层级/列表/表格→Markdown，保持文档顺序）/ pptx_read（标题/要点/备注/图片占位）/ rss_fetch（订阅管理 + 抓取去重 + 时间过滤）/ qrcode（生成 PNG + 识别多码，pyzbar 缺失降级）/ kv_store（diskcache 持久化 + TTL + 模糊检索）/ media_ffmpeg（info/截图/转码/提音频，参数白名单 + 2GB/300s 限制）/ webdav（httpx 原生 PROPFIND/GET/PUT/DELETE，凭据 DPAPI 加密）；全部遵循可选依赖模式（缺库返回可操作提示）、权限白名单、写入类工具进审批流；config.json 已注册默认启用；全量测试 249 通过 |
| 1.10.13 | 68 个工具逐一精修：send_email 多收件人修复（sendmail 传列表）；get_weather 的 date 真正生效（传 wttr.in，近 3 天预报）；read_email IMAP SINCE 英文月份（中文系统不再 BAD）；environment_info 包名映射（pillow→PIL）；read_file 按行模式单行截断（防数百 MB 单行 OOM）；image_process 逐操作明确报错 + 操作计数；write_csv/excel 混合行兜底；search_web 结果链接 SSRF/危险 URL 过滤；fetch_url 编码自适应（GBK 网页不再乱码）；PostgreSQL 查询 15s 语句超时；run_command/start_process 跟随工作目录执行（📁 传导）；cron 值域校验（分时日月周，main 与调度工具同步）；read_csv/excel/DB 查询单元格截断；chart_data 数据校验（非数值/NaN/饼图全零/kind 白名单）；image_generate size 白名单 + URL 20MB 限流；run_python 返回注明工作目录；write_code_project 字节级大小校验；schema 类型修正（integer/number）；pip 静音版本检查 |
| 1.10.12 | 全库加固与体验完善：run_python 沙箱 ast 深度检查（拦截 from-import 别名/importlib 动态导入/getattr·下标反射/写模式 open/pathlib 写，修复正则可绕过）；SSRF 加 DNS 重绑定防护（域名解析落内网即拦）；image_understand URL 图片 8MB 流式限流；自定义工具 endpoint SSRF 校验；自我进化提案移除 .bat 白名单；Webhook token 恒定时间比较 + 请求体上限；messages 复合读写加锁（worker 压缩/裁剪 vs 主线程快照/回填）；审批/询问/计划弹窗超时自动销毁；快照写盘防并发（_snapshot_writing）；摘要请求响应停止；失败判定前缀统一常量；run_python 沙箱 cwd 锚定工作区；流程编排检查-置位原子化；语音合成异步化防阻塞工具池；桌面通知/OCR 占位符替换修复；定时任务弹窗降级状态栏；外部配置原子写统一；编辑器增强（Tab/Shift+Tab 缩进、括号自动配对、配对退格、Ctrl+Backspace 删词）；聊天增强（右键朗读指定消息、快速动作扩充至 8 项、F5 重新生成）；Whisper 模型实例缓存；search_local 控制流清理；全量测试 181 通过 |
| 1.10.11 | 全代码库审查修复（30+ 项）：语音/OCR 失效修复（subprocess 补漏）、worker 线程安全（Tk 变量捕获）、会话 ID 路径穿越防护、SSRF 防护（内网/回环/元数据地址）、数据库只读校验强化（INTO OUTFILE/pg_read_file 等拦截）、run_python 静态黑名单恢复、Windows 进程树终止、权限模型大小写/符号链接/shlex 修复、工具停止竞态（副作用如实记录）、后台导出/落盘不再冻结 UI、右键菜单子菜单泄漏、_trim_context O(n²) 修复、分帧渲染挂起项丢失修复、面板 destroy 后守卫等；全量测试 120 通过 |
| 1.10.8 | 模式三态单选：标准 / 🤖完全智能 / 💬纯对话（互斥，消除同时开启的语义冲突），切换即时生效并持久化 |
| 1.10.7 | 建议展示改固定停靠：菜单栏右侧独立建议区（不弹窗不遮挡），采纳/关闭按钮，60 秒自动隐藏 |
| 1.10.6 | 纯对话模式人格重写：纯正向设定（博学友善的对话伙伴），零工具/任务/否定式词汇（消除"此地无银三百两"），记忆引导语自然化 |
| 1.10.5 | 对话/任务分离：纯对话模式（不注入工具提示词/行为指令/成功模式/任务记录，不传工具 schema，AI 回归纯粹对话写作能力），状态栏 💬 标识 |
| 1.10.4 | 任务面板懒启动：纯对话不再弹出悬浮面板（首个工具调用时才显示），观感大幅改善 |
| 1.10.3 | 采纳功能建议一期：智能思考档 auto（按复杂度路由 none/high/max）、主动建议引擎（代码块/模板/工作目录启发式 + 右下角建议条一键采纳）、项目任务记录（tasklog 跨会话交接，按工作目录） |
| 1.10.2 | 自我进化第三维度：功能建议——鲸语基于自我认知提出新功能/升级方向（名称/价值/实现思路/复杂度/优先级），产出建议 MD 文档 |
| 1.10.1 | 采纳第二轮审查新增项：Profile API Key DPAPI 加密（明文不再落盘）、产物核验覆盖 write_code_project/edit_file、run_python 入审批名单、stats 公共只读接口、统一原子 JSON 写（快照/会话/状态文件）、摘要显式超时 |
| 1.10.0 | 采纳第二份审查报告（6 核心 + 3 观察）：run_python 静态危险拦截（防任意代码执行，修正提案正则误拦）、calculate 移除幂+深度/位数限制（防 DoS）、publish_draft 路径穿越防护、crypto 加密 fail-closed（明文不落盘）、stats 原子写、首启误报修复、exporters 粗体成对替换、stop_process 等待回收、read_project_file 分页读取 |
| 1.9.5 | 自我进化工作流重构：审查产出改为**报告 MD 文档**（鲸语做诊断、开发 AI 做实施，职责分离），审查指令强制报告结构（问题总览/现状代码/替换代码/验证方式），新增「打开审查报告目录」 |
| 1.9.4 | 采纳自我进化提案（9 项）：循环防护补齐 tool 结果（防悬空 400）、stats 加锁、read_file 纳入权限模型（安全收紧）、tokens 真 LRU、exporters 行内代码修复、crypto 解密失败处理、save_config 原子写、隐私模式彻底移除文件日志、关键异常补日志 |
| 1.9.3 | 自我进化工具无条件可用（不受 enabled_tools/工具开关限制）、审查指令明确专用工具与项目位置（禁止用工作区工具分析自身） |
| 1.9.2 | 自我进化主动化：管理员一键发起自我审查（5 个重点可选）、定期督促提醒（evolution_reminder_days 默认 7 天） |
| 1.9.1 | 产物核验闭环：写工具返回真实核验结果（实际字节/存在性）、write_code_project 逐文件明细、verify_files 核验工具、行为指令强制写后自检、任务报告自动核验产物（缺失标记 ⚠） |
| 1.9.0 | 自我进化：感知自身代码（project_info/read_project_file）+ 分支提案（create_evolution）+ 提案查看/差异预览/采纳（.evobak 备份）/忽略 |
| 1.8.0 | 任务质量闭环：行为指令注入（先计划/自检/验证）、相关文件自动注入、项目关键文件摘要、成功模式记忆、environment_info 环境感知、验证步骤强制化 |
| 1.7.2 | 工作目录机制：AI 明确任务执行位置（active_dir），用户一键指定/新建子目录（自动加入权限），状态栏常显，工作目录提示注入每次请求，场景包自动重置 |
| 1.7.1 | 进程终端：后台服务器/长驻进程实时输出终端（独立窗口），start_process/stop_process/list_processes 工具，Python 自动 -u 无缓冲，退出自动清理进程 |
| 1.7.0 | 任务执行可见性：悬浮任务面板（实时工具状态/统计/产物）、工具卡片结果摘要与失败自动展开、任务完成报告升级、失败即时提示 |
| 1.6.1 | 完全智能模式：允许目录内全自动免审批（系统阻止列表仍生效），设置面板一键开启/关闭，状态栏 🤖 标识 |
| 1.6.0 | 开箱即用与产品化：场景包（办公/开发/创作一键配置）、试玩任务库（10 个）、项目上下文注入、任务报告、一键回滚 .bak、省钱报告、反馈收集、对话分享、工具进度名称显示 |
| 1.5.0 | 效率与智能体闭环：API Key DPAPI 加密、输入草稿持久化、剪贴板即问、数据清理、任务计划确认、工作区文件树、长期记忆、完成通知、定时任务、语音输入、剪贴板 OCR、缓存统计增强 |
| 1.4.0 | 智能体 L2-L4：write_code_project（多文件工程）/ browser_navigate / web_screenshot（Playwright 可选）/ publish_draft（本地草稿箱，只建草稿）+ Agent 任务模板扩展至 6 个 |
| 1.3.0 | 智能体化 L1-L3：权限模型（permissions.py，默认全关）+ 审批流（confirm 弹窗）+ 审计日志 + 6 个行动工具（write_file / edit_file / list_dir / run_command / search_local / create_doc），全部走现有工具循环与队列协议 |
| 1.2.0 | 非破坏性演进：导出 HTML/JSONL（exporters.py）、输入历史 Alt+↑/↓、Ctrl+Enter 发送、Ctrl+Shift+V 链接粘贴、Profile 多账号、长会话惰性折叠（默认关）、自动更新前自动备份 |
| 1.1.0 | 品牌化：更名「鲸语 WhaleTalk」，数据目录迁移，深海蓝鲸启动界面；新增 JSON 输出 / Beta API（前缀续写 + FIM）/ 回复变体 / 引用回复 / 会话置顶 / 收藏跳转 / 峰谷定价感知 / 缓存警示 / 输入 token 估算 / 思考动画 / 流式智能跟随 / 历史库批量删除；大量性能与健壮性优化 |
| 1.0.0 | 初版：流式对话、思考模式、Agent 工具调用、多会话、上下文压缩、统计预算、历史会话库等核心能力 |
