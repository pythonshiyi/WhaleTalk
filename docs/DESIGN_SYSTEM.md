# 鲸语 WhaleTalk 设计系统（单一事实源）

> 目的：让"一致性地基"可长期维持——任何人加组件/改界面时，照本文件就能**不破坏一致性**。
> 原则：**UI 一律引用令牌，禁止裸写色值/尺寸；例外必须登记**。
> 令牌定义位置：`webui/src/theme.css`（三主题：星海 starfield 默认 / 深海 deepsea / 北极冰 arctic）。

---

## 0. 三条铁律（违反即需在代码注释说明理由）

1. **颜色走语义，不走色值**：不用 `#xxx`，用 `--brand/--ok/--danger/--warn/--ai` 或 `--text-*`/`--border`。需透明度用 `rgba(var(--brand-rgb), .N)`。
2. **尺寸/间距/字号/圆角走令牌**：`--sp-*`、`--fs-*`、`--r-*`。避免散落裸 `padding:8` / `fontSize:12`。
3. **三态必齐**：列表/面板类组件必须覆盖「空态 / 加载态 / 错误态」（用 `.empty-tip` 三态族，见下）。

---

## 1. 语义色（含义恒定，跨主题只调明度）

| 令牌 | 含义 | 用法 |
|---|---|---|
| `--brand` / `--brand-strong` | 主操作 / 链接 / 选中 / AI 主题 | 主按钮、链接、激活态 |
| `--ai` | AI / 模型相关 | 工具图标、模型标签 |
| `--ok` | 成功 / 安全 / 已启用 | 完成态、绿色对勾 |
| `--warn` | 警告 / 接近上限 | 提醒、接近阈值 |
| `--danger` | 失败 / 破坏 / 删除 | 错误、删除按钮 |
| `--text-1/2/3` | 主/次/弱 文字层级 | 正文/说明/占位 |
| `--text-link` | 链接色 | 文中链接 |

软底（`--*-soft`）与 RGB 分量（`--*-rgb`）配套使用：底色用 `var(--X-soft)`，需要透明度叠加用 `rgba(var(--X-rgb),a)`。
语义别名（`--accent≈--brand`、`--success≈--ok`、`--panel≈--bg-2`、`--bg≈--bg-0`）为兼容历史组件，**新代码用规范名**。

### 1b. 可访问性前景令牌（彩色底上的文字，2026-09 补）

| 令牌 | 用途 | 取值策略 |
|---|---|---|
| `--text-on-brand` | 品牌渐变按钮/圆点上的前景 | 深色主题=深墨蓝（亮蓝底），北极冰=白（深蓝底） |
| `--text-on-ok` | 成功色实底上的前景 | 深墨蓝（#10b981 亮绿底，三主题通用） |
| `--on-banner` / `--on-banner-soft` / `--on-banner-soft-hover` / `--on-banner-track` / `--on-banner-border` | 顶部横幅（danger/ok/warn 深渐变）上的白字与半透明白控件 | 三主题统一白 |
| `--ok-text` / `--warn-text` / `--danger-text` | **语义色当「正文文字」用**时的可读变体 | 深色主题=原色；北极冰加深（ok `#047857` / warn `#b45309` / danger `#b91c1c`） |

> 规则：`var(--ok)` 等语义色只用于**色块/图标底**；一旦作为**文字前景**，必须用 `--ok-text` 等变体，
> 否则北极冰下对比度不足 AA。浅色主题 `--text-3` 已由 `#7486a5` 调深至 `#5b6b88`。


## 2. 表面 / 边框 / 阴影

| 令牌 | 含义 | 层级 |
|---|---|---|
| `--bg-0` | 页面底色 | 最深（深色主题）/ 纯白（北极冰）|
| `--bg-1` | 卡片/主面板 | 主要承载面 |
| `--bg-2` | 内嵌块/输入框底 | 次级承载面 |
| `--bg-3` | 分隔/表头/hover 深化 | 对比强调 |
| `--bg-hover` / `--bg-active` | 悬停 / 激活 | 可点项 |
| `--border` / `--border-strong` | 常规 / 强调 边框 | |
| `--header-bg` / `--bubble-bg` / `--chat-glow` / `--composer-fade` | 头部/气泡/辉光/输入渐变 | 专用 |
| `--shadow-1/2/3` | 轻/中/重投影 | 层级抬升 |

## 3. 圆角 / 间距 / 字号 / 字体 / 动效

| 族 | 令牌 | 建议 |
|---|---|---|
| 圆角 | `--r-2xs 3 / --r-xs 4 / --r-sm 6 / --r-md 10 / --r-lg 14 / --r-xl 18 / --r-full 999` | 卡片 `--r-lg`，控件 `--r-sm/md`，进度条/勾选框等微元素 `--r-2xs/--r-xs` |
| 间距 | `--sp-1..6 = 4/8/12/16/24/32px`（8px 网格） | 组内小、组间大 |
| 字号 | `--fs-4xs 9 / 3xs 10 / 2xs 11 / xs 12 / sm 13 / md 14 / lg 16 / xl 20 / 2xl 26 / 3xl 30` | 正文 `--fs-md`，说明 `--fs-sm`，弱 `--fs-xs`，微标签 `--fs-4xs/3xs` |
| 字体 | `--font-ui`（界面）/ `--font-mono`（代码/数字） | 代码/行号用 mono |
| 动效 | `--ease = cubic-bezier(.22,1,.36,1)`；时长 `--dur-fast .15 / --dur .2 / --dur-slow .24` | 时长 ≤240ms；只动 transform/opacity；尊重 `prefers-reduced-motion`（含平滑滚动） |

## 4. 代码高亮（恒深底，跨主题亮色系）

`--hl-kw/str/com/num/fn/ty/at/tag` + `--code-bg/--code-text`。代码块三主题都保持深底（刻意设计）；浅色主题下正文用浅色即可，勿把代码块底改浅。

## 5. 三态提示族（统一视觉语义）

| 类 | 语义 | 视觉 |
|---|---|---|
| `.empty-tip`（裸） | 空态 / 中性说明 | 弱化文字 |
| `.empty-tip.is-loading` | 加载中 | `::before` 转圈 + 次强调色 |
| `.empty-tip.is-err` | 错误 | 危险色 + ⚠ |
| `EmptyState` 组件 | 图文空态（图标+标题+引导） | 面板/列表大空态用 |

---

## 6. 设计评审 Checklist（加功能/改 UI 前逐条过）

- [ ] 颜色：无裸 `#hex`；语义色 + 主题正确（切到 arctic 浅色再自查一遍对比度）
- [ ] 尺寸：间距/圆角/字号用了 `--sp-*`/`--r-*`/`--fs-*`，无散落裸数值
- [ ] 焦点：可交互元素有可见焦点（`:focus-visible` 已全局兜底，勿手写 outline 破坏）
- [ ] 三态：列表/面板覆盖 空/加载/错误，错误不复用"空态"文案
- [ ] 动效：只动 transform/opacity，时长≤240ms；`reduced-motion` 下应完全静止
- [ ] 文本：正文用 `--text-1`，勿用 `--text-1` 之外的近似色替代；代码走 mono
- [ ] 键盘可达：Tab 顺序合理，弹窗可 Esc/✕ 关闭，不出现"无出口"态
- [ ] 悬停操作：`opacity:0` + `:hover` 揭示的操作（消息操作/会话操作/复制）必须同时支持 `:focus-within`（键盘）与 `@media (hover:none)`（触屏）恒显
- [ ] 语义/无障碍：图标-only 按钮有 `aria-label`；折叠项有 `aria-expanded`；标签组 `role="tablist"`+`role="tab"`+`aria-selected`；弹层 `role="dialog"`+`aria-modal`+Esc+焦点陷阱（`useFocusTrap`）；流式正文 `role="log" aria-live="polite"`，状态条 `role="status"`
- [ ] 三态一致：加载用 `.empty-tip.is-loading` 或 Skeleton；错误用 `.empty-tip.is-err`（含 `⚠` 自动前缀）+ 重试；空态用 `EmptyState`/`.empty-tip`；**错误不得复用空态文案**
- [ ] 深/浅主题：至少切星海 + 北极冰目检一次

## 7. 维护约定

- 新增组件样式放 `app.css` 对应 `═══` 区段下（见文件顶部 TOC 索引）。
- 新增令牌：先在 `theme.css` 定义（三主题都要给值），勿只在组件内联 `var(--x, #兜底)`——历史教训：幽灵变量静默落 hex 兜底、不随主题。
- **已登记例外（硬编码色值，勿再复制）**：① `exporters.js` 导出独立 HTML 模板——运行时无 `:root`，须内置色值；② `SettingsPage.jsx` 主题预览色块与 `app.css` 的 `.px-theme-dot`——预览需展示各主题原始底色，非当前主题令牌。新增例外请在此登记。
- **已登记例外（尺寸）**：① 超大字（`.welcome-logo 64` / `.app-boot-whale 56` / `.empty-whale 52` / `.wmode-icon 36`）为图标/emoji 视觉尺寸，非文字排版层级，不纳入 `--fs-*`；② 少量 6/7/9/10/14/18px 间距为历史微调，新代码请用 `--sp-*` 8px 网格，勿再新增裸值。
- 全局改 `transition` 只列具体属性，勿用 `all`。

## 8. 图标系统（`webui/src/components/icons.jsx`）

- **界面 chrome 一律用 SVG 图标，不用 emoji**（emoji 随系统变形、彩色、无法统一尺寸/颜色）。
  仅**用户内容**（消息正文、AI 产出）可含 emoji。
- 用法：`<Icon name="folder" size={16} />`；`stroke="currentColor"`，颜色随语义令牌/父级文字色。
  统一 `viewBox 24 / stroke-width 1.8 / round`，与 Sidebar、顶栏同源。
- 尺寸档：页签 15、分组/行内 14、按钮 13–14、状态点 7–11。新增图标在 `icons.jsx` 的 `PATHS` 里加一条。
- 需要填充态（如收藏星）传 `fill="currentColor"`。

## 9. 第四栏 · 控制台设计语言（`AuxPanel.jsx` + `app.css` 末尾「控制台 2.0」区段）

> 该区段位于 `app.css` 末尾，**覆盖**上方较旧的 aux/px/fx/act 规则（历史规则暂留，新增改动应落在 2.0 区段）。

- **页签**：下划线式（`.aux-tabbtn`）——图标+文字居中，active 用 `--brand` 2px 下划线；
  徽标绝对定位于右上角（`.aux-tab-badge`，流式中用脉冲点）。
- **字号**：面板正文 13(`--fs-sm`)/次级 12(`--fs-xs`)/弱 11(`--fs-2xs`)；**不再使用 9px**。
- **状态带**：`.px-stats` 为 4 等分网格 + 竖分隔线，值 mono 14px 品牌色、标签 11px。
- **分组**：`.px-group` 卡片 + `.px-group-title`（图标+标题+右侧状态）；字段 `.px-field` 统一「上标签下控件」；布尔项 `.px-tgl-row` 为「左标签右开关」的行式，二者是有意区分。
- **活动**：`.act-steps` 时间线（左侧连线 + 状态节点），详细结果折叠在 `.act-detail`；产物用 `.act-prods` 网格卡片。
- **文件**：`.fx-row` 行高 30、整行 hover、类型图标、右侧 mono meta、hover 揭示操作；分组头 `.fx-group-title` 吸顶。
- **进程**：`.px-term-head`（图标+选择+状态）+ `.px-term-ops`（跟随/复制/清屏/重启/停止图标按钮）+ 等宽终端 `.px-term`。
- **保存条**：`.px-savebar` 贴底 sticky。
- **2.1 追加**（`app.css` 末尾同区段）：活动轮次时间线 `.act-turn*`、结构化结果 `.act-kv*`、文件工具条 `.fx-toolbar`、进程列表 `.px-proc*`、终端回到最新 `.px-jump`。
- **2.2 追加**（P1）：运行事件合流 `.act-events*`、预算条 `.px-budget*`、注入清单 `.px-inj*`、工具清单 `.px-domain*/.px-tool*`、作用域标签 `.px-scope*`、文件多选 `.fx-check/.fx-batchbar`。
- **2.3 追加**（P2）：文件内联重命名 `.fx-rename`/全局搜索结果 `.fx-gsearch`、进程资源与固定标签 `.px-proc-res/.px-proc-pin/.px-proc-tabs`、头部操作 `.aux-head-ops`、弹出窗口 `body.wt-popout/.aux-popout-root`。
- **2.4 追加**（P3·参数抽屉）：折叠分组头 `.px-group-btn/.px-group-chev/.px-group-body`、未保存脏点 `.px-dirty-dot`、分组工具条 `.px-groups-bar`、保存条脏分组数 `.px-dirty-note`。参数页默认只露大项，展开态存 `localStorage: wt_params_open`。
- **可折叠分组已抽为共享组件** `components/CollapsibleGroup.jsx`（默认导出）：提供 `onToggle` 即变抽屉式，未提供则退化为静态标题块；控制台以外页面可直接复用 `.px-group*` 样式。进程「已退出」列表用同款折叠（`.px-proc-group-btn`，>3 条默认收起）。
- **执行过程（对话 ↔ 右栏分工）**：`.aux-tabs` 含 `过程 / 活动 / 参数 / 文件 / 进程` 五页签；对话正文默认只渲染 `.rail.rail-anchor` 单行摘要锚点（`rail-anchor-btn` 整行可点，失败 `.rail-has-fail` 红边），点击由 `openTrace` 打开右栏 `过程` 并定位本轮；`trace` 与 `activity` 页签共用 live/失败角标。完整内联步骤组（`.rail-open/.rail-body`）仅在设置页把 `对话内执行过程` 切到「完整步骤」时使用。正文流式阶段条用 `.act-stage.act-compact` 单行样式，完整阶段瀑布仍在 `过程` 页签。

## 10. 文档渲染设计系统（`assets/render/`，面向导出而非界面）

> 与 UI（第 1–9 节）不同：这是**导出文档**（HTML→PNG/PDF/PPT）用的设计语言，随渲染管线自动注入。

- `wt-design.css`：文档组件与令牌（封面 `.wt-cover`、章节 `.wt-h`、卡片 `.wt-card(s)`、指标 `.wt-metrics`、
  时间线 `.wt-timeline`、专业表格 `.wt-table`、引用 `.wt-quote`、提示 `.wt-note`、徽标 `.wt-badge`、
  双栏 `.wt-two`、图注 `.wt-figure/.wt-cap`、页脚 `.wt-footer`）。三套色板：默认 / `.wt-theme-tech` / `.wt-theme-forest`。
- **零特异性原则**：所有元素级默认（`body/h1/p/pre/table…`）都包在 `:where()` 里——只做兜底，
  **绝不覆盖作者（AI）自己写的样式**。组件类 `.wt-*` 才是有意启用的高特异性样式。
- `wt-render.js` + `mermaid.min.js`/`katex.min.js`+`fonts`/`echarts.min.js`：离线、按需注入；
  渲染前等字体就绪与 `data-wt-ready` 标志（`_wait_render_ready`）。
- 作者写法：图表 `<div class="wt-chart"><script type="application/json">{ECharts option}</script></div>`；
  流程图 `<pre class="mermaid">flowchart LR …</pre>`；公式 `<span class="tex">E=mc^2</span>`。
- `templates/`：`report.html` / `onepager.html` / `slide.html`，可用 `design_kit action=template` 取用。
- 质量门禁：`design_kit action=lint`（配色数/字号层级/图片 alt/内联样式）；PDF 几何/分页分别由
  `ppt_layout_check` / `pdf_visual_check` 覆盖。


