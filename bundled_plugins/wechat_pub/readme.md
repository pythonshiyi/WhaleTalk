# 公众号排版与发布（wechat_pub）v4.1.0 · 鲸语自带插件

鲸语内置插件（`bundled_plugins/wechat_pub`，随主仓库分发，只可停用不可卸载）的公众号编辑器：接收**已经写好的文章**或**导入微信公众号文章链接**，以编辑器方式完成 Markdown 编辑 → 确定性排版 → 本地保存/版本 → 图片与封面 → 公众号草稿箱 → 发布前体检 → 用户确认后发布；并可与鲸语 AI 双向互动（编辑器一键发给主体 AI 再创作/润色并应用回编辑器；主体 AI 也可通过能力导入微信文章、读取正文、写回文章）。

> 插件后端自身不直接调用模型（`main.py` 无 `ai_complete` 调用）；「发给鲸语 AI」是经宿主鲸语桥 `editor.send_to_chat` 把文章与任务真正发到**鲸语主对话**，由鲸语主体 AI 在会话里处理，回复可直接「插入到编辑器」写回同一篇。v4.0 起 `permissions.ai=true` 仅用于编辑器内「✨ AI 润色」经宿主 `whale.chat.stream` 流式调用鲸语对话模型（提示词与结果流均由宿主处理，插件后端不保存模型密钥）。

## v4.0 / v4.1 新增能力（P0 + P1 + P2）

- **P0 批量任务宿主托管 + 发布状态后台跟踪**：批量删除本地/草稿/已发布与批量上传图片支持 `async=true` 走宿主 Job（`job.progress / job.done` 实时进度、可取消、`resume_batch` 恢复）；`publish` 成功后自动启动 `publish_watch` 后台跟踪任务，状态变化经 `ui_emit("publish.status")` 推送界面并桌面通知。
- **P0 兼容体检**：`_preflight` 输出结构化 `checks`（ok/warn/error），新增排版兼容性（script/style/iframe/class/grid/flex 等）、合规用语（广告法极限词、诱导关注/分享）、封面规格（900×383、≤2MB）三类检查；界面体检按 ✓/⚠/⛔ 分级展示。
- **P1 编辑器内流式 AI**：工具栏「✨ AI 润色」弹窗，支持润色校对/扩写/缩写/改写/翻译/自定义，处理选中文本或整篇正文，经 `whale.chat.stream` 流式输出，可替换选区/插入光标处/替换全文/复制。
- **P1 自定义主题编辑器 + 组件块**：`theme_list / theme_save / theme_delete / theme_export / theme_import`（基于内置主题覆盖调色板/字号/圆角，最多 20 个，可导出 `.wxtheme.json`）；文章 `components` 支持自动目录（`toc/toc_title`）、关注引导（`follow`）、文末名片（`footer`）；Markdown 支持 `:::toc` 与 `:::gallery ... :::` 两列图组。
- **P1 多账号 Profile + 草稿冲突合并**：`account_list / account_save / account_switch / account_delete`，切换账号自动切换 AppID/AppSecret/作者，token 缓存按 AppID 隔离；`draft_diff` 逐字段对比本地与公众号后台草稿，`draft_merge` 按字段选本地/后台或合并并覆盖推送，界面冲突弹窗可逐字段合并、强制覆盖、仅合并到本地或另存为新草稿。
- **P2 定时发布队列**：`publish_queue_list / publish_queue_add / publish_queue_cancel / publish_queue_run` + 每分钟 `schedule` 触发器 `queue_tick`；到点自动执行发布前体检并提交发布，成功后自动启动发布状态跟踪。
- **P2 多平台适配导出**：`platform_list / export_platform`，支持今日头条（标题 ≤30 字，内联 HTML）、知乎（Markdown）、掘金（Markdown + 推荐标签）、小红书（按段落切 3:4 图卡 PNG 1080×1440 最多 9 张 + 配文与标签）。
- **P2 数据复盘看板**：`record_metrics / metrics_summary / metrics_sync`，汇总总阅读/点赞/在看/分享/互动率、阅读 Top 10、主题表现对比、发布星期与时段建议；`metrics_sync` 调公众号 `datacube/getarticlesummary` 按标题匹配回写指标。

## 功能

- **文章接入**：对话传入 `title + content`（Markdown）、读取工作区 `.md / .txt / .html / .json`（支持 YAML front matter）、界面粘贴/导入、按 `article_id` 继续编辑；标题可从首个 `#` 标题/文件名推断；摘要为空时按设置自动截取正文。
- **导入微信文章链接（v3.5）**：左侧「导入链接」粘贴 `https://mp.weixin.qq.com/...` → 后端抓取文章并解析标题、摘要、公众号名、作者、发布时间、封面图与正文，正文 HTML（section/span/strong/em/h2/列表/引用/表格/`img data-src` 等）转成可编辑 Markdown；正文图片并发下载到工作区 `wechat_pub_assets/`（自动转 PNG/JPG 且 ≤1MB，便于后续自动上传公众号），封面图裁成 900×383；原文链接写入 `content_source_url`（阅读原文）与 `source_url/source_account/source_published_at/imported_from` 字段，保存为一篇新的本地文章。微信「环境异常/链接已过期/参数错误/访问过于频繁」等验证页会返回明确错误与处理提示；图片下载失败保留外链并在 notes 提示。`download_images=false` 可只导入文字。
- **发给鲸语 AI（v3.6，真正走鲸语主对话，编辑器 ⇄ 对话双向）**：编辑器工具栏「🤖 发给鲸语 AI」弹窗选择任务（再创作 / 润色校对 / 重拟标题与摘要 / 提炼要点 / 自定义任务）与发送目标（**新建对话**默认干净上下文，或**当前对话**带入当前会话上下文；当前会话生成中时会排队到输入框）→ 前端先保存当前文章，再调 `editor_chat_prompt` 组装一条带写作规则与当前编辑器正文的任务消息（要求成稿用 ```` ```article ```` JSON 代码块给出，不调用 `save_article` 直接保存），然后通过鲸语桥 `window.whale.call("editor.send_to_chat", …)` 交给宿主：宿主自动**切到鲸语主对话标签**并把这篇文章任务作为用户消息发进当前真实会话，同时登记写回目标（会话输入框上方显示「📝 写回目标：公众号编辑器《标题》」）。鲸语 AI 在主对话里用完整模型/上下文/工具完成，可继续追问；每条已完成的助手回复下方出现「📝 插入到编辑器」按钮：解析 ```` ```article ````/JSON 成稿（无结构化成稿时确认后追加到正文末尾），经宿主直接调用本插件 `save_article` 写回同一篇（旧版本自动留档），再通过 `whale:command(article_updated)` 回推编辑器刷新并自动切回编辑器标签。反向通道：主体 AI 也可调 `capability_pub` 的 `import_wechat / get_article / save_article / save_draft / publish` 完成「导入 → 读取 → 写回同一篇 → 存草稿」。
- **排版引擎（纯确定性）**：Markdown → 公众号内联样式 HTML，不使用 `<style>` / class / JS / 外链 CSS；支持标题、段落、列表、引用、代码块、表格、分割线、图片（含图注）、链接、脚注、`> [!NOTE/TIP/WARNING/IMPORTANT/CAUTION]` callout；自动清理 script/iframe/事件属性/危险 URL。输出为紧凑 HTML（块级标签间不保留换行文本节点，`<pre>` 内换行保留），避免公众号编辑器把列表里的换行转成空条目导致列表重复/序号错位；外层加无样式 `<section>` 保护壳，防止公众号清空根节点 `style` 导致主题字体/字号/行高丢失。
- **5 套内置主题**：`minimal` 极简黑白、`magazine` 杂志排版、`warm` 暖纸、`tech` 科技蓝、`green` 清新绿；`list_themes` 可查。
- **编辑器体验**：Markdown 格式工具栏（标题/加粗/斜体/删除线/行内代码/引用/代码块/提示块/列表/链接/表格/分割线/插入图片）、分栏/编辑/预览视图、Tab 缩进、Ctrl+S 保存；导入文章 / 插入图片 / 选择封面均用文件选择器（自动保存到工作区 `wechat_pub_assets/`），正文支持直接粘贴剪贴板图片；切换文章/新建/导入/关闭页面前未保存修改会确认；左编辑右 375px 手机预览。
- **预览保真**：手机 iframe 外壳仅模拟公众号文章页（标题 + 作者 + `#js_content`），主题优先级为「显式 `theme` > 文章 `theme` > 默认 `default_theme`」，预览/保存缓存/草稿/发布/导出全部使用同一份内联 HTML；未上传本地图片在预览中临时内嵌 data URL，存草稿/发布时上传并在最终 HTML 中替换为微信 URL，视觉一致不漂移。
- **复制 HTML 降级路径**：正文含未上传本地图片时明确提示，可选「上传后复制」（`prepare_copy` 先 `media/uploadimg` 再复制带微信 URL 的 HTML）或「仅复制文字版」（移除本地图片）；上传失败时二次确认，不静默复制带裂图的 HTML。
- **图片 / 封面**：正文本地图片按文件哈希缓存上传（`media/uploadimg`，仅 PNG/JPG 且 ≤1MB，与官方限制一致），批量上传、失败逐项回报；上传映射写入 `article.images`（`src / wechat_url / sha`），`content_md` 源稿永远保留原始本地路径。
- **8 套封面模板**（`cover.py`，纯 PIL 确定性绘制 900×383）：`gradient` 渐变光晕、`split` 撞色分栏、`minimal` 极简留白、`frame` 描边杂志、`dots` 点阵网格、`diagonal` 斜切色块、`waves` 层叠波浪、`terminal` 终端窗口。文字按可用宽度/高度自动选字号并均衡折行（中文逐字、英文单词不腰斩，不再出现长标题溢出盖住作者或被截断）；封面配色跟随文章排版主题色。`make_cover` 每次显式调用都会按当前短句 + 模板重绘（即使已有封面）；文章保存的 `cover_template` / `cover_text` / 标题 / 主题 / 作者变化后，自动模板封面会在下次存草稿时自动重绘并重新上传。自定义上传的本地图片（`cover_source=image`）裁成 900×383 后不会被模板自动覆盖，需显式点「按模板生成」才切回模板封面；旧文章已有封面按自定义图片保护。上传为永久素材 `thumb_media_id`，换封面后旧素材在下次草稿更新成功后自动回收；`cover_text_max` 超出会截断；界面封面弹窗提供模板色卡选择与说明，设置里可选全局默认封面模板。
- **本地保存与版本**：保存自动快照旧版本（保留数量可配），可列出/恢复；`status` 为 `local / wechat_draft / publishing / published / failed / removed`；本地改稿后标记 `dirty`（提示草稿箱为旧版）。
- **草稿箱同步**：`create_draft` 新建草稿（`draft/add`）；已有草稿再次保存自动走 `draft/update`，不重复建草稿；更新前读取 `draft/get` 与上次同步基线比对，**公众号后台被手工修改时默认拒绝覆盖**并返回 `needs_force=true`（界面可选覆盖 / 另存为新草稿 / 取消；接口传 `force=true` 覆盖或 `force_new=true` 另存）；`media_id` 失效（40007）自动降级新建。
- **发布前体检（确定性）**：标题 ≤64、摘要 ≤120、正文 HTML ≤20000 字符、正文非空/标题非空、本地图片存在且允许上传、封面存在/可自动生成、清理不兼容标签提示、外链图片提示；只检查平台限制与产物完整性，不做写作评价。
- **发布**：`publish` 必须显式 `confirm=true`，否则只返回体检结果、不调用微信接口；确认后按需同步最新内容到草稿，再 `freepublish/submit`，`publish_status` 刷新并回写 `publish_id / article_id / article_url / 状态`。
- **草稿箱 / 已发布 / 本地文章批量管理**：三个列表均支持复选、全选与批量删除。草稿箱批量删除逐条 `draft/delete`（单条失败不影响其余并返回成功/失败汇总），删除后自动解除本地关联；已发布批量删除按 `article_id + index` 逐条 `freepublish/delete`；本地文章工具栏「批量」模式可一次删除多篇本地记录与封面缓存（不影响公众号内容）。列表仍自动关联本地文章，另有素材计数。
- **导入导出**：导出 `.md`（front matter 用 JSON 字符串转义，标题/摘要含冒号、引号、换行可无损再导入；文件名追加文章 id 避免同名覆盖）+ `.html`（当前文章主题）+ `.json` 备份；导入 `.md / .txt / .html / .json`（文件选择器直接传文本，无需先放进工作区）；导出目录强制限制在工作区内。
- **可观测**：`ctx.log` + 运行日志缓冲（最近 200 条）。

## 配置（config_schema 或界面「设置」）

| 键 | 默认 | 说明 |
|---|---|---|
| `appid` / `appsecret` | 空 | 公众号 AppID / AppSecret（本地保存，不回显） |
| `author` | 空 | 草稿默认作者 |
| `default_theme` | `minimal` | 默认排版主题：minimal / magazine / warm / tech / green |
| `open_comment` | `true` | 草稿是否允许评论 |
| `only_fans_can_comment` | `false` | 是否仅粉丝可评论 |
| `auto_digest` | `true` | 摘要为空时自动截取正文前 N 字 |
| `digest_max` | `120` | 摘要字数上限（≤120） |
| `auto_upload_images` | `true` | 存草稿/发布前自动上传正文本地图片 |
| `upload_image_max_mb` | `1` | 固定为 1：公众号 `media/uploadimg` 官方硬上限 1MB（仅 PNG/JPG） |
| `auto_cover` | `true` | 无封面（或自动封面参数变化）时自动生成 900×383 模板封面 |
| `cover_text_max` | `14` | 封面短句最大长度，保存/生成封面时超出截断 |
| `default_cover_template` | `gradient` | 默认封面模板：gradient / split / minimal / frame / dots / diagonal / waves / terminal |
| `version_keep` | `10` | 每篇保留最近版本数 |
| `export_dir` | 空 | 导出目录；留空 = 工作区 `wechat_pub_exports/` |

v2 旧配置键（字数/受众/文风/风格卡/审稿/调研/定时写作等）读取时忽略；首次升级会把旧 `settings.json` 备份为 `settings.v2.bak.json`。

## 触发器

| 类型 | 命令 / ID | action | 说明 |
|---|---|---|---|
| command | `wechat_pub` | `overview` | 状态摘要 |
| command | `wechat_status` | `status_report` | 统计 + 最近日志 |
| capability | `p_wechat_pub` | `capability_pub` | 对话入口：已写好的文章 → 排版/保存/草稿/发布 |
| schedule | `queue_tick` | `publish_queue_run` | 每分钟检查并提交到期的定时发布队列任务（cron `* * * * *`） |

> v3.0 移除定时写作（`scheduled_write`）与 Webhook 写作（`webhook_write`）触发器。旧动作 `start_write / research_topic / ai_titles / ai_digest / ai_polish / ai_rewrite / ai_continue / scheduled_write / webhook_write / capability_write / import_topics` 仍注册但只返回明确的废弃提示。v4.1 新增的 `schedule` 触发器仅用于提交用户在界面显式加入队列的文章（不生成内容）。

## 对话能力 `p_wechat_pub`

参数：`action` + 文章内容。`action`：

- `format_preview`：只排版预览，返回 `html / outline / warnings / errors / passed`
- `save_article`：保存本地文章（传 `article_id` 时更新同一篇），返回 `article_id`
- `get_article`：读取本地文章全文（`content_md/title/digest/source_url/...`），供鲸语 AI 再创作或写回
- `import_wechat`：按微信公众号文章链接 `url` 导入为本地文章（可选 `download_images=false`），返回 `article_id/title/images/notes`
- `save_draft`：排版并存入/更新公众号草稿箱（已有草稿自动 `draft/update`）
- `update_draft`：更新已有草稿
- `publish`：发布前体检；`confirm=true` 才真正提交发布
- `status`：查看文章状态与发布前体检（`refresh=true` 时刷新 publish 状态）
- `list_articles / draft_list / publish_list`

典型调用：

```json
{"action": "import_wechat", "url": "https://mp.weixin.qq.com/s?__biz=..."}
{"action": "get_article", "article_id": "261229..."}
{"action": "save_article", "article_id": "261229...", "title": "改写后的标题", "content": "## 新正文", "digest": "新摘要"}
{"action": "save_draft", "title": "文章标题", "content": "Markdown 正文", "theme": "warm"}
{"action": "publish", "article_id": "261227...", "confirm": true}
```

## 动作（@plugin.action）

| 动作 | 参数 | 说明 |
|---|---|---|
| `get_settings` / `save_settings` | 见上表 | 读写设置 |
| `list_themes` | — | 内置主题列表 |
| `check_connection` | — | 取 token + `draft/count` |
| `list_articles` / `get_article` / `save_article` / `delete_article` | id / title / content_md / path / theme / digest / author... | 本地文章 CRUD（保存自动快照） |
| `list_versions` / `restore_version` | id / id,file | 版本列表 / 恢复 |
| `record_metrics` | id + reads/likes/... | 记录发布后效果指标（可选） |
| `make_cover` | id, template? / cover_text? / cover_path? | 按模板重绘 900×383 封面（8 套模板），或把本地图片裁成 900×383 自定义封面 |
| `list_cover_templates` | — | 封面模板列表（id/name/desc）与默认模板 |
| `upload_image` / `upload_images` | path / paths[] | 正文图片上传（带哈希缓存） |
| `get_html` | id 或 title+content+theme | Markdown → 主题 HTML，返回 outline/warnings/`local_images`（未上传的本地图） |
| `prepare_copy` | 同 get_html | 复制 HTML 前上传正文本地图片，返回带微信 URL 的 HTML |
| `save_asset` | name, data(data URL/base64) | 界面文件选择/粘贴图片 → 保存到工作区 `wechat_pub_assets/`，返回相对路径 |
| `check_article` | id 或 inline；for_publish? | 发布前确定性体检 |
| `create_draft` | id 或 inline；force_new? / force? | 新建/更新草稿（有 media_id 默认 update；后台被改过时返回 `needs_force`，`force=true` 覆盖、`force_new=true` 另存） |
| `update_draft` | id；force? / 可带正文覆盖字段 | 按最新内容更新已有草稿（同样受后台修改保护） |
| `publish` | id, confirm=true（可带新正文/主题覆盖） | 体检 → 同步草稿 → `freepublish/submit` |
| `publish_status` | id | `freepublish/get` 并回写状态 |
| `draft_list` / `draft_delete` | offset,count / media_id | 草稿箱管理 |
| `batch_delete_drafts` | media_ids[]（≤50） | 批量删除公众号草稿，逐条容错并返回 deleted/failed 汇总，自动解除本地关联 |
| `publish_list` / `publish_delete` | offset,count / article_id,index | 已发布管理 |
| `batch_delete_published` | items[{article_id,index}] 或 article_ids[]（≤50） | 批量删除已发布文章，逐条容错并返回汇总 |
| `batch_delete_articles` | ids[]（≤200） | 批量删除本地文章与封面缓存（不影响公众号草稿/已发布） |
| `material_count` | — | 素材计数 |
| `export_article` / `import_article` | id / path | 导出 .md+.html+.json / 导入 |
| `import_wechat_article` | url, download_images?=true, max_images?=30 | 导入微信公众号文章链接：正文/图片/封面/来源字段 → 新的本地文章 |
| `editor_chat_prompt` | task=rewrite/polish/title/summary/custom, id 或 title/content/digest, instruction? | 组装一条可直接发到鲸语主对话的文章任务消息（不调用模型；界面经鲸语桥 `editor.send_to_chat` 发送） |
| `ai_task_prompt` | task=rewrite/polish/title/summary/custom, id 或 title/content/digest, instruction?, allow_tools? | 兼容保留：组装 system/prompt 供插件内 `chat.ask` 一次性调用（v3.6 界面不再使用） |
| `overview` / `status_report` / `logs` | limit | 观测 |
| `capability_pub` | 见上 | 对话能力执行体 |

## 权限与依赖

```json
"permissions": {"tools": [], "secrets": [], "net": true, "files": ["workspace"], "ai": false}
```

- 出网：`https://api.weixin.qq.com`（公众号接口，代码写死 `WX_API`）、`https://mp.weixin.qq.com`（导入文章页面）、`https://mmbiz.qpic.cn` 等文章图片地址（导入时下载正文图片/封面）。
- 插件**后端**不调用任何 host 工具、不直接调用模型（无 `ai_complete`，`ai: false`）。「发给鲸语 AI」通过宿主鲸语桥 `window.whale.call("editor.send_to_chat", …)` 把任务消息交给宿主前端，由宿主切到鲸语主对话并在真实会话里发送（模型、工具与权限由鲸语主对话决定）；主对话「插入到编辑器」由宿主调用本插件 `save_article` 并回推 `article_updated`。
- Python 依赖：`markdown>=3.5`（排版解析）、`Pillow>=10`（封面生成/裁切/导入图片规范化）、`requests`（宿主已内置，用于抓取微信文章与图片）；已在 `plugin.json` 的 `dependencies.python` 声明。缺少 `markdown` 时排版会明确报“缺少 markdown 依赖”。

## 排错

| 错误 | 含义 / 处理 |
|---|---|
| 40164 | 本机 IP 不在公众号 IP 白名单 → 公众号后台 → 设置与开发 → 基本配置 → IP 白名单 |
| 48001 | 该公众号无此接口权限（个人订阅号）→ 用「复制 HTML」手动粘贴 |
| 40013 / 40125 | AppID / AppSecret 错误 |
| 45002 | 正文超 2 万字符上限 |
| 40007 | media_id 失效 → 自动降级重新创建草稿 |
| 40009 / 40005 | 图片过大/格式不支持（正文图 ≤1MB，封面 ≤2MB，PNG/JPG） |
| 导入提示「环境异常 / 链接已过期 / 参数错误」 | 微信对非浏览器/高频访问的风控或链接已失效：在浏览器打开确认链接有效后重试；或把链接交给鲸语 AI 用浏览器工具读取；也可用公众号永久链接（带 `__biz/mid/idx/sn`） |
| 导入后图片是外链且体检提示外链图片 | 部分图片下载失败（网络/防盗链/超过 15MB），已保留原链接；可手动把图片下载到工作区替换为本地路径，或忽略（公众号后台手动补图） |
| 点「发给鲸语 AI」没有跳到对话 | 确认插件版本为 3.6.0 且前端已重新构建/刷新页面（宿主鲸语桥需支持 `editor.send_to_chat`）；需从插件中心打开本界面 |
| 对话回复下方没有「插入到编辑器」 | 写回目标来自「从编辑器发给鲸语 AI」；若点了「不再写回」或切换了会话，重新从编辑器发一次即可。回复不是 ```` ```article ```` JSON 时仍可点按钮，确认后追加到正文末尾 |

## 测试（58 条）

仓库内源码在 `bundled_plugins/wechat_pub`，运行时由插件底座同步到 `data/plugins/wechat_pub`（两份需保持一致）。在插件目录内运行测试：

```
cd bundled_plugins/wechat_pub
python -m pytest tests/test_wechat_pub.py -q
```

（或 `cd data/plugins/wechat_pub` 后执行同一命令；不要在主仓库根目录直接跑，测试按插件目录定位 `main.py`。）
