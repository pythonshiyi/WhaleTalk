# 更新日志

## v4.1.0 — P2（定时发布队列、多平台适配导出、数据复盘看板）

- **定时发布队列**：新增 `publish_queue_list / publish_queue_add / publish_queue_cancel / publish_queue_run` 与 `data/publish_queue.json`（最多保留 100 条）；文章可指定 `publish_at`（`YYYY-MM-DD HH:MM` / ISO / 时间戳）加入队列，同一文章重复加入只更新时间；到点由每分钟 `schedule` 触发器 `queue_tick` 调用 `publish_queue_run`：先走发布前体检（等同已确认发布），成功提交后自动启动 `publish_watch` 后台跟踪并回写状态；失败记录错误原因与尝试次数，可重试或取消。界面工具栏新增「⏰ 定时发布」弹窗（默认时间 +10 分钟，任务列表可取消/刷新）。
- **多平台适配导出（`platforms.py`）**：新增 `platform_list / export_platform`，纯本地确定性处理：
  - 今日头条：标题截断至 30 字并提示，正文输出与公众号同一份内联样式 HTML（含完整 HTML 文件）。
  - 知乎：Markdown 原稿（去掉与标题重复的首个 `#` 标题）+ 标题。
  - 掘金：Markdown 原稿 + 根据小标题推荐的 4 个标签。
  - 小红书：按小标题/段落切成 3:4 图卡（1080×1440 PNG，PIL 绘制、自动拟合字号、最多 9 张，按主题配色）+ 标题（≤20 字）/摘要/话题标签配文。
  - 界面工具栏新增「📤 多平台」弹窗：生成适配内容、复制结果、下载文件（含图卡落盘路径与逐卡文案）。
- **数据复盘看板**：新增 `record_metrics`（手动录入阅读/点赞/在看/分享/关注/打开率/完读率）、`metrics_summary`（总量、均值、互动率、阅读 Top 10、主题表现对比、按星期/小时的发布时段建议，支持 `days` 近 N 天过滤）、`metrics_sync`（调用公众号 `datacube/getarticlesummary` 拉取近 1–30 天数据，按标题匹配本地文章回写 `metrics`，返回未匹配标题）；文章数据字段 `metrics` 随 `published_at` 一起持久化。界面工具栏新增「📊 数据复盘」弹窗：时间范围切换、汇总/榜单/主题/时段展示、同步公众号数据、手动录入当前文章指标。
- **统计**：`wechat_pub` 单元测试 68 → 72 条（新增定时发布队列（加入/更新/取消/到期执行/失败分支）、多平台导出四平台、数据复盘汇总与同步、P2 清单与 UI 接线断言）。

## v4.0.0 — P0/P1 全面升级（批量任务托管、发布跟踪、兼容体检、流式 AI、主题编辑、组件块、多账号、草稿合并）

- **P0 批量任务宿主托管**：`batch_delete_articles` / `batch_delete_drafts` / `batch_delete_published` / `upload_images` 支持 `async=true` 走宿主托管 Job（进度回调、可取消、账本持久化），`meta` 记录原参数，`resume_batch` 动作支持宿主任务恢复；界面批量操作改为 `runJobAction` + `job.progress`/`job.done` 事件显示进度，旧宿主自动回退轮询。
- **P0 发布状态后台跟踪**：`publish` 成功后自动启动 `publish_watch` 托管任务（`async=true` 可单独调用），后台轮询 `freepublish/get` 直到 published/failed/removed/超时；每次状态变化更新文章、自动桌面通知，并通过 `ctx.ui_emit("publish.status")` 推送界面；前端 `whale.on("publish.status")` 实时刷新徽标/侧栏并 toast（旧宿主回退轮询 `publish_status`）。
- **P0 体检升级**：`_preflight` 在原有长度/图片/封面检查上增加结构化 `checks` 与三类新检查——**排版兼容性**（内嵌会被公众号清洗的标签/`style`/`class`/grid/flex 等）、**合规用语**（广告法极限词、诱导关注/分享词）、**封面规格**（尺寸比例 900×383 / 大小 ≤2MB）；界面「体检」按 ✓/⚠/⛔ 分级展示。
- **P1 编辑器内流式 AI**：`permissions.ai=true`；工具栏新增「✨ AI 润色」弹窗，支持润色校对 / 扩写 / 缩写 / 改写重述 / 翻译 / 自定义任务，可处理**选中文本**或**整篇正文**，经基座 `whale.chat.stream` 流式输出，结果支持替换选区 / 插入光标处 / 替换全文 / 复制。
- **P1 主题编辑器 + 组件块**：新增 `theme_list / theme_save / theme_delete / theme_export / theme_import`，基于内置主题覆盖颜色/字号/圆角生成自定义主题（最多 20 个，可导出 `.wxtheme.json` 分享）；文章新增 `components`（自动目录 `toc/toc_title`、顶部关注引导 `follow`、文末名片 `footer`），Markdown 支持 `:::toc` 目录指令与 `:::gallery ... :::` 两列图组指令；预览/保存/草稿/发布共用同一份渲染结果。
- **P1 多账号 Profile**：`accounts` + `current_account` 账号列表（最多 20 个），新增 `account_list / account_save / account_switch / account_delete`；切换账号自动切换 AppID/AppSecret/作者，token 缓存按 AppID 隔离，不再因一次 40001 清空全部账号 token；设置弹窗新增多账号管理区域。
- **P1 草稿冲突对比与合并**：新增 `draft_diff`（对比本地与公众号后台草稿的标题/摘要/正文，正文反解为 Markdown 预览）与 `draft_merge`（按字段选择本地/后台版本或手工值，支持 `push=true` 合并并覆盖草稿）；`create_draft` 遇到 `needs_force` 时不再简单二选一，改弹「草稿冲突」窗口，可逐字段合并、强制用本地覆盖、仅合并到本地或另存为新草稿。
- **统计**：`wechat_pub` 单元测试 61 → 68 条（新增兼容体检、主题编辑+组件块、异步批量任务+恢复、发布跟踪推送、多账号与 token 缓存、草稿 diff/合并、UI 接线断言）。

## v3.7.0 — 适配鲸语插件基座（剪贴板导入 / 发布桌面通知 / selftest）

- **剪贴板导入新文章**：侧栏新增「剪贴板导入」按钮 → `import_clipboard` 动作读取系统剪贴板（宿主新能力 `ctx.clipboard_get`），按 Markdown/HTML/文本解析为新文章并写入历史记录「剪贴板导入」。
- **发布成功桌面通知**：提交发布成功（`freepublish/submit`）后通过宿主 `ctx.notify` 发送桌面通知；设置项 `notify_on_publish`（默认开）可在设置/弹窗中关闭。
- **自检与基座适配**：新增 `health` 动作（`manifest.selftest` 指向它），返回版本、配置状态与支持特性；`plugin.json` 增加 `notify_on_publish` 配置 schema。

## v3.6.1 — 发给鲸语 AI 可选「新建对话」或「当前对话」

- 编辑器「🤖 发给鲸语 AI」弹窗新增「发送到哪个对话」选择：**新建对话**（默认，干净上下文、不打断/不污染当前会话，即使当前会话正在生成也会在后台继续）或**当前对话**（把文章任务发进当前会话，带入已有上下文）。
- 桥接与宿主：`editor.send_to_chat` 参数新增 `target: "new" | "current"`；`App.jsx` 透传给 `sendChatFromEditor(message, { target })`；`ChatPage` 的发送器：`target=new` 时调用 `switchToFreshDraft()` 新建独立 draft runtime 并发送（`onSend(text, [], { rt })` 显式指定目标 runtime，不受旧会话 busy 阻塞），`target=current` 时发到当前会话（当前正在生成则把任务放入输入框并提示）；`editorBridge.js` 发送器支持 opts。
- 前端重新构建 `webui/dist`；后端无改动，58 条测试与前端 49 条测试继续全部通过。

## v3.6.0 — 真正打通编辑器与鲸语主对话（发送到对话 + 对话直接插入编辑器）

- **问题**：v3.5 的「发给鲸语 AI」用 `window.whale.chat.ask` 调 `/v1/chat` 做一次性问答，仍停留在编辑器弹窗里，没有进入鲸语主对话；无法在对话里继续追问、使用完整上下文/工具，也不能把主对话任意一条回复插回编辑器。
- **编辑器 → 主对话**：工具栏「🤖 发给鲸语 AI」改为任务弹窗（再创作/润色校对/重拟标题与摘要/提炼要点/自定义任务）→ 自动保存当前文章 → 后端新增 `editor_chat_prompt` 组装一条带写作规则、`article_id`、当前标题/摘要/正文的任务消息（要求成稿用 ```` ```article ```` JSON 代码块给出，不直接调用 save_article）→ 界面经鲸语桥 `window.whale.call("editor.send_to_chat", …)` 交给宿主 → 宿主**切到鲸语主对话标签**并把消息作为用户消息发进真实会话，同时登记写回目标；会话输入框上方显示「📝 写回目标：公众号编辑器《标题》」提示条（可点「不再写回」取消）。
- **主对话 → 编辑器**：当写回目标存在时，每条已完成的助手回复下方新增「📝 插入到编辑器」按钮：解析回复中的 ```` ```article ```` / ```` ```json ```` / 平衡 JSON 成稿（title/digest/content）；若回复不是结构化成稿则确认后追加到正文末尾；经宿主 `api.pluginAction` 调用本插件 `save_article` 写回**同一篇**（旧版本自动留档），成功后宿主自动切回公众号编辑器标签并转发 `whale:command(article_updated)`，编辑器刷新显示新内容。
- **宿主桥接**：`webui/src/editorBridge.js` 共享写回目标/发送器/未挂载插件命令队列；`PluginAppFrame` 新增桥方法 `editor.send_to_chat` 与主机→插件 `whale:command` 转发（iframe 就绪前命令排队补发）；`App.jsx` 监听 `whaletalk:editor-to-chat` / `whaletalk:editor-insert`；`ChatPage` 注册真实会话发送器、展示写回目标提示条、渲染「插入到编辑器」并实现成稿解析与写回；`Message.jsx` 新增按钮；`app.css` 新增提示条样式；前端重新构建 `webui/dist`。
- **权限**：`permissions.ai` 恢复为 `false`（插件后端与界面均不再自行调用模型；写作由鲸语主对话完成），runtime timeout 保持 180。
- 测试：后端 58 条全部通过（新增 `editor_chat_prompt` 回归）；前端 49 条全部通过；`vite build` 成功。

## v3.5.1 — 修复导入微信文章后界面提示「导入失败：操作失败」

- **根因**：导入微信文章时会下载封面并裁成 900×383 PNG（实测约 600KB），`action_import_wechat_article` / `action_get_article` 返回的 `_article_full` 里带原图 `cover_data_url`（base64 后约 820KB），导致动作结果 JSON 超过宿主插件 RPC 的 100,000 字符上限被截断；前端 `JSON.parse` 失败后退回字符串，`fmtErr` 读到无 `error` 字段就显示成「操作失败」。实际上后端已成功保存文章（本地库可见两篇同链接文章），只是响应被截断。
- **修复**：
  - `_data_url` 改为把封面压缩成小尺寸 JPEG 预览（宽 ≤480、质量自适应、base64 ≤90KB），不再把原图塞进响应；`make_cover` / 正文页的封面预览同步变小。
  - `_article_full` 返回给界面/能力调用的文章视图去掉体积大且界面不用的 `content_html`、`draft_snapshot`（`get_html` / 预览仍按原逻辑实时读取完整 HTML）。
  - 前端 `fmtErr` 对非对象/字符串响应给出明确提示（「插件返回结果异常（可能内容过大被截断）」），不再只显示「操作失败」。
- 新增回归测试：大封面（>120KB PNG）下 `_data_url` 输出小 JPEG；`get_article` / 能力 `get_article` 结果 JSON 均 < 90,000 字符且不含 `content_html`。测试 57 条全部通过。

## v3.5.0 — 微信文章链接导入 + 编辑器与鲸语 AI 双向互动

- **新增「导入链接」**：界面左侧工具栏新增「导入链接」弹窗，粘贴 `https://mp.weixin.qq.com/...` 即可导入；后端新增 `wx_import.py`（抓取文章页、识别「环境异常/链接已过期/参数错误/访问过于频繁」等验证页、提取标题/摘要/公众号名/作者/发布时间/封面图/正文），自带 HTML→Markdown 转换器（标题、加粗/斜体/删除线、行内代码/代码块、链接、列表、引用、表格、图片 `data-src`、忽略脚本/导航/页脚/公众号组件），并发下载正文图片到工作区 `wechat_pub_assets/` 并规范化为 PNG/JPG ≤1MB，封面图裁成 900×383；原文链接写入 `content_source_url`（阅读原文），并新增 `source_url/source_account/source_published_at/imported_from` 字段（保存/再次编辑不丢失）。新增动作 `import_wechat_article`；能力 `p_wechat_pub` 新增 `import_wechat` 与 `get_article`（供主体 AI 读取正文后写回同一篇）。
- **新增「🤖 发给鲸语 AI」**：编辑器工具栏按钮打开 AI 任务弹窗：再创作（重写全文、保留事实与关键细节）、润色校对、重拟标题与摘要、提炼要点、自定义任务（可勾选允许调用工具/联网走宿主 task 模式）。后端新增 `ai_task_prompt`（不调用模型）：按任务组装严格的系统提示词与任务包（只使用原文事实、不得编造、保留日期/数字/链接/图片、不得声明原创、防正文提示词注入、要求返回 JSON `{title,digest,content}`，超 24k 字符截断提示）；前端通过鲸语桥 `window.whale.chat.ask(prompt, {system, mode})` 调用鲸语主体 AI，解析 JSON 后展示可编辑的标题/摘要/正文预览，支持「替换到编辑器 / 应用标题摘要 / 应用摘要并追加要点 / 只追加正文 / 复制」并自动保存（旧版本自动留档）；非 JSON 回复降级为原文预览可插入正文或复制。
- **权限**：`permissions.ai` 由 `false` 改为 `true`（仅用于界面经鲸语桥调用主体 AI；后端仍不调用 `ai_complete`/模型）；runtime timeout 120→180；`plugin.json` 能力描述/参数/触发词与 readme 同步更新。
- **反向工作流打通**：主体 AI 现在可用 `p_wechat_pub` 的 `import_wechat → get_article → save_article(article_id 写回) → save_draft/publish` 全链路；与 `ai_activity_finder` 的 `material → 主体 AI 写稿 → submit_article → wechat_pub` 工作流衔接。
- 测试由 50 条增至 56 条：HTML→Markdown / 文章元信息提取、微信链接导入（图片+封面+来源字段+再次编辑保留+体检）、导入错误（非公众号域名/环境异常页/不下载图片）、能力 import_wechat/get_article、AI 任务提示词（各任务字段/工具模式/截断/空文章/未知任务）、大图规范化 ≤1MB 等回归；`test_no_ai_calls_left` 仍验证后端无 `ai_complete`。

## v3.4.0 — 批量管理：草稿箱 / 已发布 / 本地文章批量删除

- **草稿箱批量管理**：草稿列表每项增加复选框 + 「全选 / 已选 N 篇 / 批量删除」工具条；支持跨分页勾选已加载草稿，确认后逐条调用 `draft/delete`，单条失败不影响其它并汇总「已删除 X 篇，失败 Y 篇」；删除后自动解除本地关联文章（本地文章保留、状态回到仅本地、清除 dirty）。
- **已发布批量管理**：已发布列表同样支持复选、全选与批量删除（`freepublish/delete`，按 `article_id + index` 逐条处理并汇总成功/失败）。
- **本地文章批量管理**：本地列表工具栏新增「批量」开关，进入后每篇显示复选框 + 全选 + 删除选中；批量删除本地记录与封面缓存，不触碰公众号草稿/已发布内容；若删除的是当前正在编辑的文章，自动回到新建空白页。
- 后端新增动作：`batch_delete_drafts`（media_ids，最多 50，逐条容错+汇总）、`batch_delete_published`（items [{article_id,index}] 或 article_ids，最多 50）、`batch_delete_articles`（ids，最多 200）；单条 `draft_delete` 复用同一解除关联逻辑。
- 测试由 47 条增至 50 条（批量删本地/草稿/已发布、去重、部分失败、非法参数）。

## v3.3.0 — 封面升级：8 套模板 + 自动重绘 + 排版自适应

- 新增 `cover.py` 封面引擎（纯 PIL、确定性、900×383），提供 8 套模板：`gradient` 渐变光晕、`split` 撞色分栏、`minimal` 极简留白、`frame` 描边杂志、`dots` 点阵网格、`diagonal` 斜切色块、`waves` 层叠波浪、`terminal` 终端窗口；配色跟随文章排版主题的强调色/文字色。
- **修复封面重绘问题**：此前 `make_cover` 在已有封面时会直接返回旧文件，改封面短句或换模板不生效；现在显式点「按模板生成」始终重绘。自动模板封面记录参数指纹 `cover_key`，文章的模板/短句/标题/主题/作者变化后，下次存草稿/发布会自动重绘并重新上传封面、回收旧永久素材。
- **自定义图片保护**：本地上传的封面（`cover_source=image`）裁成 900×383 后不会被模板自动覆盖，旧文章已有封面按自定义图保护；只有显式按模板生成才切回自动模板。
- **排版自适应**：标题/短句按可用宽高自动选字号（28–66px）并均衡折行，中文逐字、英文单词/数字不拆开（不再出现 WorkBuddy 被拆成 WorkBu/ddy）；长标题不再溢出压住作者或被硬截断（最多 3 行，仍放不下才省略号）。
- 新增文章字段 `cover_template` 与设置 `default_cover_template`；`make_cover` 支持 `template` 参数；新增 `list_cover_templates` 动作；对话能力 `p_wechat_pub` 支持 `cover_template`。
- 界面：封面弹窗新增 8 个模板色卡选择 + 模板说明 + 「不用图片」按钮；设置里新增默认封面模板；存草稿后封面变化同步刷新预览。
- 测试新增 5 条（8 模板均可生成且互不相同/确定性、显式重绘、自动重绘与旧素材回收、自定义封面不被覆盖、默认模板设置），共 47 条全绿。

## v3.2.1 — 修复同步到公众号后列表重复 / 标点错位

- **根因**：Python-Markdown 会在块级标签之间输出换行文本节点；公众号编辑器（草稿箱同步后打开/保存草稿）会把列表里的换行文本节点转成空条目 `<li><section><span leaf=""><br /></span></section></li>`，导致每个列表项之间多出一个空条目（实测 47 个 `<li>` 变成 105 个），有序列表序号错乱、列表标点与文字错位，同时产生额外空行。
- **修复**：渲染阶段剔除 `<pre>` 之外所有标签间/`<br>` 后的换行文本节点（`<pre>` 代码块内换行保留），输出紧凑 HTML；已用真实公众号草稿箱更新并回读验证：远程 `<li>` 数量从 105 降回 47、空条目 0、文本内容与本地完全一致。
- **容器样式保护**：公众号会清空最外层根 `<section>` 的 `style`（主题字体/字号/行高/字间距全丢）；改为外层无样式 `<section>` 保护壳 + 内层带主题样式的 `<section>`；同时 `style` 属性里的字体名单引号保留字面量 `'`（转成 `&#x27;` 会被公众号清空整个 style）。真实接口回读验证：`<section style="font-family:'PingFang SC',...">` 完整保留。
- **响应编码修复**：微信接口返回 `Content-Type: text/plain`（无 charset），`requests` 默认按 ISO-8859-1 解码导致 `draft/get` / `draft/batchget` 等返回的中文标题摘要变成 mojibake；`_wx_call` 与取 token 统一强制 UTF-8 解码。旧草稿基线快照自动失效重建一次（`snapshot.v=2`），升级后首次更新不会误报「后台草稿被修改」。
- 新增回归测试：HTML 无块间换行（`<pre>` 内换行保留、列表项数量不翻倍）、旧基线不误报冲突。

## v3.2.0 — 预览=草稿=发布保真修复与数据安全

- **主题优先级修复**：排版主题改为「显式 theme > 文章自身 theme > 全局默认 default_theme」，保存缓存 / `get_html` / 体检 / 草稿 / 发布 / 导出全部走同一入口 `_render_article`；文章选 warm/green 等不再被默认主题 minimal 覆盖（补 article.theme != default_theme 一致性测试）。
- **源稿不再被改写**：正文本地图片上传后只写 `article.images`（src / wechat_url / sha）映射，`content_md` 永远保留原始本地路径；保存/预览/草稿/导出时按映射把 `<img src>` 替换为公众号 URL，文件哈希未变不重复上传，换图自动重传。
- **草稿覆盖保护**：更新草稿前读取公众号后台当前草稿并与上次同步基线比对；后台被手工改过时默认拒绝更新并返回 `needs_force=true`（UI 提供「覆盖草稿 / 另存为新草稿 / 取消」）；`force=true` 才覆盖，`force_new=true` 另存新草稿；`draft/update` 使用文章的 `draft_index`。
- **旧封面素材回收**：封面更换后旧 `thumb_media_id` 排队，在下次草稿更新成功后调用 `material/del_material` 回收，避免永久素材配额无声消耗。
- **复制 HTML 不再静默裂图**：`get_html` 返回未上传的 `local_images`；界面复制前明确提示，可选「上传后复制」（`prepare_copy` → `media/uploadimg`）或「仅复制文字版」（移除本地图片）；上传失败时再次确认，不再悄悄复制带坏图的 HTML。
- **草稿页/图片交互**：导入、插入图片、选择封面改为文件选择器（`save_asset` base64 → 工作区 `wechat_pub_assets/`），正文支持直接粘贴剪贴板图片；未保存修改在切换文章/新建/导入/关闭页面前会确认（`beforeunload`）。
- **导出修复**：front matter 用 JSON 字符串转义（标题/摘要含冒号、引号、换行可无损再导入）；导出文件名追加文章 id 后缀避免同名覆盖；导出目录强制约束在工作区内。
- **诚实配置**：`cover_text_max` 真正生效（保存/生成封面时截断）；正文图片上限固定 1MB 且仅允许 PNG/JPG（与微信 `media/uploadimg` 官方限制一致）。
- **正确性修补**：callout 正文计入字数/`plain_text` 且不再出现 `WTCALLOUTTOKEN` 残留（自动摘要不再带 `[!TIP]`）；callout 内段落间距收紧、块内标题进入 outline；`save_article` 能力兼容 `article_id`（不再重复建文章），`publish` 带新 `content` 时生效；`_draft_inline` 等临时键不再落盘；标题推断与首行/H1 去重行为统一；`_wrap_lines` 截断不再吞字；外链图体检覆盖 HTML `<img>`；删除未使用的 `render.preflight` 死代码；链接/图片 URL 改协议白名单；token 获取加锁、`-1 系统繁忙` 重试一次；损坏 JSON 保留 `.corrupt` 备份；草稿/已发布列表支持加载更多；表格横向滚动、长链接断行；`plugin.json` 声明 Python 依赖（markdown / Pillow）。
- 测试由 22 条扩充到 40 条，覆盖主题穿透、callout 字数、图片映射、草稿冲突、导出转义、能力参数、素材回收、文件选择素材等。

## v3.1.0 — 编辑器体验与手机预览保真

- 预览改为 375px 手机 iframe 真预览：外壳只模拟公众号文章页（标题 + 作者 + `#js_content` 容器），不再叠加预览页自己的字体/间距样式，避免「预览好看、发出去变样」。
- 预览 HTML 与草稿 `draft/add`/`draft/update`、发布、导出使用**同一份**内联渲染结果；保存文章时同步缓存 `content_html`。
- 修复已保存文章编辑时预览仍显示旧内容的问题：`get_html`/`check_article`/`format_preview` 支持 `id` + 当前编辑器内容覆盖（不落盘）。
- 预览中尚未上传的本地图片会临时内嵌为 data URL 展示；存草稿/发布时仍自动上传到公众号正文图 URL，视觉保持一致。
- UI 转为编辑器形态：Markdown 格式工具栏（标题/加粗/斜体/删除线/行内代码/引用/代码块/提示块/列表/链接/表格/分割线/插入图片）、分栏/编辑/预览视图切换、Tab 缩进、保存后编辑器与手机预览同步刷新。
- 文章纳入仓库 `bundled_plugins/wechat_pub`，随主仓库分发（内置插件，只可停用不可卸载）。

## v3.0.0 — 从「写作发布」转为「AI 编辑的排版与发布助手」

- 定位转变：不再生成文章，不做联网调研 / AI 审稿 / 润色改写 / 选题库 / 定时写作；文章由对话模型或用户提供。
- 新增确定性 Markdown → 公众号内联样式 HTML 排版引擎（`render.py`）：标题/段落/列表/引用/代码块/表格/分割线/图片图注/链接/脚注/callout，自动清理不兼容 HTML。
- 新增 5 套内置主题：minimal / magazine / warm / tech / green。
- 新增双栏编辑与 375px 手机预览、复制富文本 HTML、`check_article` 发布前体检、`list_themes`。
- 草稿箱：已有草稿再次保存自动 `draft/update`，不重复创建；40007 自动降级新建；新增 `update_draft`；草稿/已发布列表关联本地文章。
- 发布：`publish` 必须显式 `confirm=true`；默认只返回体检结果；发布前自动同步最新内容/封面/图片。
- 图片：正文图片按文件哈希缓存上传；`upload_images` 批量上传；封面支持本地图片裁成 900×383 或模板生成。
- 本地文章模型升级：`content_md/theme/content_html/images/dirty/status`；保留旧 v2 文章兼容读取；保存版本可配置保留数量；导出 .md/.html/.json。
- 对话能力 `p_wechat_pub` 重定义：`format_preview / save_article / save_draft / update_draft / publish / status / list_articles / draft_list / publish_list`，不再写作。
- 配置项精简为：凭据、默认主题、评论设置、摘要/图片/封面/版本/导出目录；旧写作配置读取忽略并备份为 `settings.v2.bak.json`。
- 移除 schedule/webhook 写作触发器；旧写作类 action 保留废弃桩并返回明确迁移提示。
- 权限 `ai: false`：插件内不再有任何 AI 调用。

## v2.4.0

- 写作去框架化：不再限制小节数/标题长度/套话/行动号召，AI 自由决定结构；保留平台硬上限与质量分落档。
- 草稿/发布动作与质量闸门。

## v2.3.0

- 写前多源联网调研（Bing / 搜狗微信 / GitHub / Hacker News）与带编号来源的研究简报。

## v2.2.0

- 代码硬校验 + 主编 rubric 审稿 + 定向修订一次；封面 900×383；正文插图；版本快照与恢复；效果指标记录；导出/导入。

## v2.0.0

- 插件化公众号写作发布：设置、AI 写作、草稿箱、发布、草稿/已发布管理。
