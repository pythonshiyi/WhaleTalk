# 🐋 鲸语 WhaleTalk · AI 全能桌面智能体

[![CI](https://github.com/pythonshiyi/WhaleTalk/actions/workflows/ci.yml/badge.svg)](https://github.com/pythonshiyi/WhaleTalk/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/pythonshiyi/WhaleTalk?color=blue)](https://github.com/pythonshiyi/WhaleTalk/releases)
[![官网](https://img.shields.io/badge/%E5%AE%98%E7%BD%91-whaletalk.top-0a84ff)](https://whaletalk.top/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.9%2B-blue)](https://www.python.org/)

> Windows 本地优先的 AI 桌面智能体 · 本地 API + React 界面 + 系统托盘常驻 · 默认接入 **DeepSeek V4.1 Flash（`deepseek-flash`，2026-12-14 迭代至 V4.1-Flash-1214，原生多模态）**，可选 **DeepSeek V4 Pro（`deepseek-v4-pro`，纯文本）**

**鲸语 WhaleTalk** 不止是聊天窗口：它能**看屏幕、听语音、动键鼠**，调用 **149 项 Agent 工具**完成真实任务。每轮只带当前任务所需的判断与上下文，不注入历史经验/配方。数据只在本机流转，浏览器即界面，开箱即用。

> 🌐 官网：<https://whaletalk.top/>　·　📦 更新记录：[CHANGELOG.md](CHANGELOG.md)

---

## 📑 目录

- [它是什么](#-它是什么)
- [能力总览](#-能力总览164-工具)
- [界面与体验](#-界面与体验)
- [系统架构](#-系统架构)
- [快速开始](#-快速开始)
- [安全与隐私](#-安全与隐私)
- [更新与版本](#-更新与版本)
- [文档](#-文档)
- [English Introduction](#english-introduction)
- [品牌与免责](#-品牌与免责)

---

## ✨ 它是什么

一句话：**看得见、说得出、做得了、会进化。**

| | 能力 |
|---|---|
| 🖼 **看得见** | 原生多模态视觉——图片理解、图表阅读、OCR、扫码、屏幕截图自查；聊天模型直接看图，无需切换模式 |
| 💬 **说得出** | 对话 / 深度思考 / 语音合成（Piper 本地离线 · Edge 在线 · SAPI，可逐句流式跟读）/ 语音转文字 |
| ⚡ **做得了** | 文件 / 代码 / 数据库 / 浏览器 / 邮件 / 媒体 / 桌面 RPA / 应用管理 / 快照恢复，共 149 项工具 |
| 🧬 **会进化** | evolve(action=\"propose\") 提案审阅、evolve(action=\"apply\") 四层验证与回滚——合入权始终在你 |
| 🔁 **能自疗** | 同一调用连续失败即时换路径、工具循环提醒；不依赖历史经验库 |

---

## ⚡ 能力总览（149 工具）

全部 149 项工具由 `@tool()` 装饰器统一声明（单一事实源），分为 11 个能力组。智能模式下不一次性注入全部 schema，而是常驻「能力地图」+ 关键词预激活 + `activate_tools` 按需点菜，兼顾成本与命中率。

### Agent 工具链（149 项）

| 能力组 | 代表工具 |
|---|---|
| 🌐 浏览器与网页 | `search_web` · `fetch_url` · `fetch_url_smart` · `browser_navigate` · `web_screenshot` · `rss_fetch` · `webdav` · `call_api` · `net_diagnose` · `fetch_blocked` |
| 💻 编程与执行 | `run_python` · `run_command` · `run_lint` · `run_tests` · `verify` · `code_lookup` · `project_map` · `ds_agent` · `pip_install` |
| 📁 文件与目录 | `read_file` · `write_file` · `edit_file` · `list_dir` · `search_local` · `find_images` · `asset_import` · `clipboard` · `snapshot` · `batch_rename` · `process` |
| 📊 数据与文档 | `read_excel` · `write_excel` · `database_query` · `database_execute` · `pdf_extract` · `pdf_toolkit` · `docx_read/edit` · `doc_extract` · `doc_tables` · `docx_outline` · `docx_build` · `docx_check` · `pptx_create` · `html_to_ppt/pdf` · `create_doc` |
| 📧 邮件与消息 | `send_email` · `read_email` · `email_summary` · `im_send` · `telegram_poll_updates` · `agent_mail` |
| 🎨 媒体与图像 | `image_generate` · `image_understand` · `ocr_image` · `screen_capture` · `media_ffmpeg` · `qrcode` · `image_inpaint` · `make_gif` · `sprite_sheet` |
| 🖱 桌面自动化 | `rpa_windows`（窗口锚点）· `rpa_controls` / `rpa_control`（Win32 控件读写）· `rpa_uia`（UIA 语义操作）· `rpa_verify`（图像差分回执）· `rpa_flow`（动作→断言→重试）· `rpa_click` · `rpa_type` · `screen_find_click` · `vision_loop` |
| 📦 应用与环境 | `app_manage`（winget/choco 装/卸/搜/升级）· `environment_info` · `pip_install` |
| ⏰ 定时与任务 | `schedule_task` · `run_workflow` · `task_checkpoint_save/load` · `watch_files` · `recall_session` |
| 🧠 知识与任务 | `knowledge_index/search` · `recall_session` · `task_checkpoint_save/load` · `run_workflow` |
| 🔧 系统与基础 | `get_date` · `get_weather` · `notify_desktop` · `git` · `usage_report` · `list_my_capabilities` · `evolve` |

### 自我改进 / 任务目标路由表（按改动对象选唯一入口）

| 改动对象 | 唯一入口 |
|---|---|
| 插件（data/workspace/plugins/<id>/ 源码） | edit_file 改源码 → py_compile / pytest → plugin_manage(action="reload") 热重载 |
| 主程序（可被编译/测试证明） | evolve(action="apply")（小改动用 tier=auto 自动合入并给回滚点） |
| 主程序（架构/依赖/授权取舍，无法自动证明） | evolve(action="propose")（只写提案，交人拍板） |
| 文档 / 报告 | write_file 写到工作区，不走进化分支 |

### 几个代表性能力

- **🎨 视觉理解与图像编辑** `image_understand` / `image_inpaint` / `image_process` / `qrcode`：截图或扫描件理解、局部重绘、格式处理与二维码生成。
- **🖥 屏幕视觉闭环** `screen_capture` + `image_understand` / `screen_find_click`：截图 → 理解 → 定位 → 点击，一步完成；点击后自动图像差分，回答「到底点中了没有」。
- **🖱 RPA 四层闭环**：`rpa_windows` 定窗口锚点（DPI 感知 + 客户区相对坐标）→ `rpa_controls` / `rpa_uia` 找控件 → `rpa_control` / `rpa_uia` 语义操作 → `rpa_verify` / `rpa_flow` 验证状态并按「动作→断言→重试」走完流程。
- **🤝 多智能体编排** `team_run`：协调者拆解 + 角色接力 + 共享黑板。
- **📄 长文档解析**：`doc_extract` / `doc_tables` / `docx_outline` / `docx_build` / `docx_check` 覆盖旧版 `.doc` 原生解析、标题结构索引、表格二维数组、游标续读与生成后自动验收；不依赖 antiword/aspose。

---

## 🖥 界面与体验

纯 Web：`api_server` 同源服务前端产物，浏览器是唯一界面，系统托盘常驻——关掉标签页不关服务，切页 / 多标签页也不打断生成（生成跑在独立后台作业线程）。

- **五个一级入口**：会话 / 工作台 / 创作 / 插件中心 / 设置；任务记录并入工作台，角色 / 指令库 / 直播并入创作，接入通道、权限、可选能力与「工具与能力」收进设置
- **三套主题**：星空（默认）/ 深海 / 北极冰，一处切换全局生效
- **控制台侧栏**：模型 / 思考档 / 场景 / 温度 / Seed / 输出上限 + 工具开关 / 主题 / 密度 / 字号
- **消息体验**：流式 Markdown、思考卡片、工具卡片、收藏 / 固定 / 分叉 / 变体 / 续写、多选批量导出
- **会话管理**：多会话 / 标签 / 搜索 / 导入导出（JSON / JSONL）
- **工作台**：三层驾驶舱——KPI 条（处理中任务 / 任务记录 / 本月成本与预算 / 启用计划）+ 正在处理（生成作业 / 检查点 / 后台进程）+ 快捷行动与任务模板 + 最近任务 / 最近产物 / 最近会话 / 系统与运行环境；任务记录与计划任务独立为二级页签
- **任务记录管理**：按全部 / 置顶 / 收藏 / 已忽略 / 已删除分区，支持服务端搜索、多选批量收藏 / 置顶 / 忽略 / 删除、删除与忽略可撤销、软删除可恢复；详情可看每一步与失败原因、跳回会话或带入输入框重跑
- **设置页签**：模型与网关 / 外部服务 / 接入通道 / 角色预设与工具 / 工具与能力 / 安全、权限与通知 / 外观 / 可选能力 / 高级；能力页（工具库 / 能力包 / 工具测试台）已从左侧固定入口收进设置，旧 `abilities` 深链与命令面板工具结果会自动跳到设置对应页签
- **全局搜索 / 待办**：`Ctrl+K` 跨会话、工具、指令、角色、文件、页面搜索；侧栏「待办」聚合失败任务、定时任务与通道异常
- **能力与备份**：工具库支持搜索/收藏/健康度/测试台，能力包可安装/重载/卸载/重置熔断；备份支持数据与配置恢复（恢复前自动再备份）
- **创作资产**：工作区目录浏览、最近产物、收藏、搜索与预览，按项目文件夹管理音频 / 公众号草稿等素材
- **备用网关**：可配置第二套 OpenAI 兼容网关，主网关连接失败或模型不可用时只重试模型调用，不重跑工具
- **指令库**：提示词资产中心，输入框打 `/` 模糊调用，支持变量替换与模板纳管
- **角色**：角色卡库（头像 / 性格 / 说话方式 / 背景 / 开场白 / 边界），按会话绑定；对话模式使用人设，任务模式下可为单张角色卡开启「接管任务模式系统提示词」
- **QQ 陪伴**：本地 OneBot / NapCat 私聊接入，每个 QQ 独立会话与角色；支持文字、图片（原生视觉）与语音转写（需可选 faster-whisper）；默认关闭，在「QQ」页配置
- **QQ 官方 Bot**：官方 API v2（AppID/AppSecret + WebSocket + C2C），不依赖 NapCat；按 openid 独立会话与角色，支持被动回复、图片与语音 ASR；在「QQ 官方」页配置

> 渲染链路为零依赖纯数据 AST（流式安全、防注入），长会话窗口化渲染 + 不可变更新保证高频流式不卡顿。

---

## 🏗 系统架构

```
┌──────────── Web 前端（React 19 + Vite 8 / webui/）────────────┐
│  ChatPage · Sidebar · AuxPanel · ContextPanel · 工作台 · 设置  │
│  文件面板 · 产物直达 · 主题/密度 · 指令库                       │
└───────────────────────────┬──────────────────────────────────┘
                            │ REST + SSE（http://127.0.0.1:8745）
┌───────────────────────────▼──────────────────────────────────┐
│              api_server.py（本地 API · 标准库 HTTP）           │
│  会话/配置/上下文/工具调用/文件/进程/状态 · SSE 后台作业       │
├───────────────────────────────────────────────────────────────┤
│                    deepseek_client.py                         │
│   统一模型客户端（thinking/多模态/tool/压缩/缓存）+ smart_tools │
│   六层工具注册表（@tool 单一源 · 149 工具）                    │
├───────────────────────────────────────────────────────────────┤
│  agent_tools/（13 个工具域模块） · toolkit.py（声明/注册）     │
│  横切收口：context_providers · tool_hooks · degrade · egress · │
│           trust_kernel · snapshot · degrade · egress          │
│  基础设施：permissions · security · crypto · stores · stats …  │
└───────────────────────────────────────────────────────────────┘
```

- **入口**：`web_app.py`（唯一入口）——启动本地 API + 自动打开浏览器 + 系统托盘常驻；`--server` 无头 API，`--no-tray` / `--no-browser` 可选。
- **数据目录**：便携版 / 源码运行默认 `<程序目录>\data\`；**安装版**（程序目录含 `.installed` 标记）默认 `%LOCALAPPDATA%\WhaleTalk\data\`，配置在 `%LOCALAPPDATA%\WhaleTalk\config.json`——程序文件与用户数据分离，升级/卸载不丢数据；安装版首次启动会把旧 `<程序目录>\data\`、`config.json` 或 `~/Documents/WhaleTalk` 的数据**复制**过来（只复制不删旧、目标已有内容不覆盖、只迁一次）。`WHALETALK_DATA_DIR` / `WHALETALK_CONFIG` 可覆盖；只读盘时回退 `~/Documents/WhaleTalk`。API Key 经 DPAPI 加密。
- **安全**：仅 `127.0.0.1` 监听 + Bearer token；默认自由权限（黑名单为唯一限制来源 + 一键全放行）。
- **规模**：149 工具（11 组）· 117 个 `/v1` 路由 · 后端 157 个 pytest 文件 / 1627 用例 · 前端 50 个 node 套件（自动发现，`npm test` 全跑）。

---

## 🚀 快速开始

### 零环境用户（推荐）：下载即用，无需预装 Python / Node

1. 打开 [Releases](https://github.com/pythonshiyi/WhaleTalk/releases)，二选一：
   - **安装版（推荐）**：下载 `WhaleTalk-Setup-<版本>.exe`，双击安装（无需管理员权限）→ 装完在完成页直接启动，桌面/开始菜单有「鲸语 WhaleTalk」快捷方式，可在系统设置里正常卸载；用户数据在 `%LOCALAPPDATA%\WhaleTalk`，卸载/升级不丢数据。
   - **便携版**：下载 `WhaleTalk-v<版本>-win64-portable.zip`，解压到任意目录，双击 **`启动鲸语.cmd`**。
2. 首次进入界面后，在设置里粘贴 DeepSeek API Key 即可开始对话。

> 安装包与便携版都自带独立 Python 3.12、全部依赖的离线 wheel（`wheels/`）与预构建前端（`webui/dist`），**全程不需要联网，也不需要任何编程环境**。
> 直接从仓库下载源码也可以双击 `启动鲸语.cmd`：本机没有 Python 3.11+ 时，脚本会自动下载 uv 与独立 Python 3.12 再继续；npm 自动走国内镜像，重复启动检测到依赖齐全直接跳过安装。

### 方式一：一条命令自举（已装 Python 3.11+ 的开发者 / 手动）

```bash
# 建 .venv → 逐包装依赖 → 启动；死代理自动绕过
python bootstrap.py               # 推荐
python bootstrap.py --server      # 透传参数给 web_app.py：仅 API 服务
python bootstrap.py --no-venv     # 直接用当前解释器（CI / 已激活 venv）
python bootstrap.py check         # 只体检环境，不安装不启动
python bootstrap.py doctor        # 生成可贴 issue 的诊断报告（代理/端口/系统件/依赖）
python bootstrap.py --installer uv    # 有 uv 时自动用 uv 秒装（默认 auto）
python bootstrap.py --offline --wheel-dir wheels   # 内网离线安装
python bootstrap.py build         # 打包为 dist\WhaleTalk.exe

# 方式二：手动（技术用户）
pip install -r requirements.txt     # 完整默认依赖（34 项 = 硬核心 openai/httpx + 32 项能力依赖）
pip install -r requirements-core.txt  # 最小硬核心（仅 openai/httpx；其余能力缺失时对应工具提示安装）
python web_app.py                 # 启动本地服务 + 打开浏览器 + 托盘常驻（推荐）
python web_app.py --server        # 仅启动 API 服务（终端常驻，供远程/开发）
python web_app.py --no-tray       # 常驻但不启用系统托盘
```

要求：**Windows 10/11**；手动/开发者方式需要 **Python 3.11+**（零环境用户直接双击 `启动鲸语.cmd` 或使用上面的便携版）。首次启动会自动准备环境：

- **`bootstrap.py` 逐包自举**：建 `.venv` → 按 `requirements.txt` **逐包**安装（单包失败不阻断其余，超时/重试兜底）→ 启动；安装前做代理预检，系统代理已配置但不可达时自动绕过直连（避免 pip 继承死代理导致全量失败）。
- **核心组件**零操作自动安装（进度条 + 实时日志），装完自动进入主界面；`requirements.txt` 与 `deps.AUTO_INSTALL_DEPS` 严格一致（硬核心仅 `requirements-core.txt` 的 2 项，其余 32 项为按能力域分层的能力依赖，缺失时对应工具显式报错/引导安装）。
- **大型可选能力**（浏览器自动化 / 本地语音转写 / Piper 离线语音 / 二维码识别 / RAR 解压）不强制安装，进入程序后在**设置 → 🔌 可选能力**按需一键装。
- **前端自动构建**：检测到 `webui/dist` 缺失或源码更新时自动执行 `npm ci/install && npm run build`；打包版已内置前端，无需 Node。前端单独开发：`cd webui && npm i && npm run dev`。

### 配置

1. 在 <https://platform.deepseek.com> 申请 API Key。
2. 首次启动向导会自动安装核心组件，随后进入「配置 API Key」步骤：粘贴 Key →「验证并继续」（发一次最小真实请求验证连通，通过后才加密保存）；也可先跳过，之后在设置页「API Key」粘贴保存（或编辑 `config.json`）。
3. 模型填 `deepseek-flash`（默认值，原生支持图像输入，无需切换模式）；也可选 `deepseek-v4-pro`（纯文本，带图请求会自动切到 Flash）。

> 💰 **定价**（元/百万 tokens，峰谷定价）：`deepseek-flash` 高峰 缓存命中 **0.04** · 未命中 **2.0** · 输出 **8.0**；`deepseek-v4-pro` 高峰 **0.30 / 9.0 / 27.0**；空闲时段减半。高峰为工作日 9:00–12:00 与 14:00–18:00，其余（含周末）为空闲。

---

## 🔐 安全与隐私

安全模型为「**默认自由 + 用户黑名单 + 程序内置底线 + 硬限额**」四层：

- **默认自由**：默认任务模式零审批、零白名单，AI 可调用全部 149 项工具；`run_python` / `run_command` 等同本机直接执行（无沙箱）。
- **黑名单**：唯一限制来源——用户在权限页添加 shell 命令 / 文件路径 / 网络主机黑名单；`blocklist_enabled` 可一键全放行。
- **程序内置底线（两条）**：
  1. **网络 SSRF 硬底线**——私网段 / 链路本地（含云元数据）/ 保留段一律拦截，域名先做 DNS 解析防重绑定；回环默认放行，可加严。
  2. **自我完整性 · 信任内核**——决定「AI 能做什么」的代码（`permissions` / `security` / `crypto` / `snapshot`）的改动**可声明 · 可见 · 可回滚**。刻意不阻止写入，靠「不可隐瞒」实现可信。
- **硬限额**：读取 / 下载 / 响应体大小与工具超时上限；写操作自动快照可恢复；删除默认进回收站。
- **数据不出本机**：仅 `127.0.0.1` 监听 + Bearer token；API Key DPAPI 加密；隐私模式可关快照 / 会话 / 统计。

详见 [SECURITY.md](SECURITY.md) 与 [docs/信任内核.md](docs/信任内核.md)。

---

## 🕘 更新与版本

- **版本单一源**：`config_defaults.VERSION`（当前 **3.35.0**），最新变更见 [CHANGELOG.md](CHANGELOG.md)。
- **更新源**：GitHub Releases（`api.github.com/repos/pythonshiyi/WhaleTalk/releases/latest`，可自定义 `update_url`）。
- **更新方式**：应用内「设置 → 更新检查」比对版本；**安装版/便携版**可点「下载并安装」自动完成：清单 Ed25519 验签（配置 `update_public_key` 时 fail-closed）→ 下载并校验 SHA-256 → `backup.py` 备份旧版本 → 静默运行 Setup exe / 覆盖便携版程序文件（保留用户数据）→ 失败自动回滚并提示重启；源码目录运行不自动覆盖，请 `git pull` 或手动下载发行包。未配置公钥时保持兼容（仅做 SHA-256 校验，`verified=false`）。
- **兼容性**：旧配置自动迁移，旧数据目录无缝升级。
- **分支**：`main`（稳定版）。

---

## 📄 文档

| 文档 | 内容 |
|---|---|
| [docs/AI_PROJECT_GUIDE.md](docs/AI_PROJECT_GUIDE.md) | **接手开发者的可执行地图**（推荐先读） |
| [docs/梦境.md](docs/梦境.md) | **梦境设计稿**：离线记忆——假设 + 证据 + TTL，默认不注入，用户确认才升格 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | **升级路线**：从能力广度转向任务成功率的四阶段规划（含指标、验收与不做清单） |
| [docs/eval/BASELINE.md](docs/eval/BASELINE.md) | **智能体评测基线**：30 个黄金任务的通过率、成本与失败样本 |
| [docs/优化基线提案.md](docs/优化基线提案.md) | **优化基线**：可测试项、权限/网络/注入提案、待补统计指标 |
| [docs/新用户启动改造-进度.md](docs/新用户启动改造-进度.md) | **新用户零环境启动改造进度板**：P0/P1/P2 任务清单、完成状态、验证记录与续作指引 |
| [CHANGELOG.md](CHANGELOG.md) | 版本历史 |
| [TECH_NOTES.md](TECH_NOTES.md) | 架构笔记与踩坑记录 |
| [MODULES.md](MODULES.md) | 模块拆分清单与职责边界 |
| [docs/配置与上限.md](docs/配置与上限.md) | **全部 `WHALETALK_*` 开关速查**（上限可配、0=不限；含 config 开关） |
| [docs/能力协议.md](docs/能力协议.md) | **新工具接入的唯一标准**：能力 manifest、六种执行体（含外部 MCP / 插件）、权限与预算、热插拔 |
| [docs/插件系统.md](docs/插件系统.md) | **独立插件系统**：manifest、SDK（`ctx.ai_complete` / `ctx.start_job`）、触发/进程隔离、安装/升级/分享/备份、CLI/API 与安全边界 |
| [docs/信任内核.md](docs/信任内核.md) | 自我完整性：内核改动可声明 · 可见 · 可回滚 |
| [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md) | UI 令牌与一致性规范（前端改界面必读） |
| [docs/直播角色.md](docs/直播角色.md) | 直播角色 v2（本地 P0）：注意力/导演/演员/舞台，以及接 B 站的路径 |
| [docs/出网账本.md](docs/出网账本.md) | 出网审计：每次带内容外发都留痕（不阻断、默认不存明文） |
| [docs/架构收口-P0.md](docs/架构收口-P0.md) | 上下文装配 / 退化日志 / 工具钩子管线 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 贡献指南 |
| [SECURITY.md](SECURITY.md) | 安全策略与加固路径 |

---

## English Introduction

**WhaleTalk v3.35.0** is a local-first Windows AI desktop agent built around **DeepSeek V4.1 Flash** (`deepseek-flash`, natively multimodal), with optional **DeepSeek V4 Pro** (`deepseek-v4-pro`, text-only). It runs as a local API (`127.0.0.1:8745`) with a React 19 / Vite 8 web UI and a system-tray resident process — the browser is the only window.

- **Capabilities**: **149 Agent tools** (files / browser / databases / docs / media / desktop RPA / app management / snapshots), native vision (image / OCR / screenshots) and speech (Whisper / TTS).
- **Self-evolution**: proposal branches, failure-pattern lifecycle, success-pattern reuse — merging stays in your hands.
- **Security**: default-open permission model, user blocklist as the only restriction source, plus an SSRF hard floor and a trust kernel that makes edits to authorization code declarable, visible, and reversible.
- **Stack**: Python 3.11+ · React 19 (Vite 8) · local HTTP API (openai / httpx) · Windows 10/11.

### Quick Start

```bash
pip install -r requirements.txt
python web_app.py          # Browser + tray resident (default)
python web_app.py --server # Headless API at http://127.0.0.1:8745/
```

Get an API Key at <https://platform.deepseek.com>. The default model `deepseek-flash` handles image input natively; `deepseek-v4-pro` is available as a text-only option.

---

## ⚠️ 品牌与免责

鲸语 WhaleTalk 是**独立产品**，与 DeepSeek 官方**无任何关联**，不基于任何官方内部接口。请遵守当地法律法规，合理使用 AI 能力。
