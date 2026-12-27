# 更新日志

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
