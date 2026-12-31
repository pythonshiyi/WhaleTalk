# 织网者（weaver）使用说明 & 能力调用文档

> 给鲸语 AI 的主人。这是一个通用采集插件：**登录态管理 + 取数阶梯 + 抗改版抽取 + 配方自愈 + 快照对比**。
> 插件 id：`weaver`　版本：`2.5.0`　自带源码：`bundled_plugins/weaver/`（第二个默认自带插件，随版本自动同步）
>
> **v2.5 基座适配**：`run` 任务走宿主托管任务并声明 `resume_action="resume"`（排队/中断/失败后可在插件中心或 `plugin_manage(action="resume_job")` 恢复，配合断点续采）；任务进度由基座自动推送 `job.progress` / `job.done`（界面已改为事件订阅，旧宿主自动回退轮询）；监控检测到变化时除 Webhook 外还会发桌面通知（`notify_desktop`，默认开）并推送 `monitor.changed` 界面事件；新增 `health` 动作供 `selftest` 使用。

---

## 一、它是什么

一句话：**给它一个 URL 或一句意图，它把页面里的重复列表结构找出来，按你定义的字段抽成结构化的表；
页面改版了它会自己换候选，并把这次成功的候选记下来——下次直接用新的。**

和其他采集工具的区别（也是它的设计目标）：

| 能力 | 说明 |
|---|---|
| **登录态档案** | 按名字存 cookie + headers + **适用域名**（`auth.json`）；支持 Cookie 头字符串 / 浏览器导出 JSON / **Netscape cookies.txt**；解析 `expirationDate`/Netscape 过期列并在列表显示最早过期与已过期数量；抓取时**只能发往档案绑定的域名**；列表只显示元信息；有宿主加密模块时整份 `auth.json` 用 DPAPI 加密落盘，并记录使用/拒绝/变更/过期（HTTP 401）审计 |
| **取数阶梯** | `curl_cffi`（Chrome TLS 指纹）→ `httpx` → `requests` → 可选 `playwright` 渲染兜底；支持 GET/POST、JSON/form 请求体与配方级自定义请求头（`request` 配置）；支持全局 HTTP 代理（`proxy_url`，HTTP 引擎与 Playwright 共用）；Playwright 可等待指定选择器（`render_wait_selector`，命中后缩短固定等待）并执行白名单交互动作（`actions`：click/wait_selector/wait_ms/scroll/fill/select）；确定性抽取为 0 时可自动用 Playwright 渲染重试（`render_on_empty`）；前一个失败/被挡自动换下一个，自动识别 SPA 空壳；整次抓取共用总超时预算，429/503 支持 `Retry-After` 退避重试；响应体大小上限 + 只接受文本/JSON/XML 类 Content-Type（拦截图片/PDF 等二进制） |
| **安全护栏** | 仅允许 `http/https`，默认拦截回环/内网/链路本地/保留地址（SSRF）；逐跳校验重定向并跨主机丢弃 cookie；可选 `robots.txt` 与同域名限速 |
| **JSON API 数据源** | 新增 `source: json_api` 配方：可直接抓取接口 JSON，按 `json.path` 定位数组、按字段 JSON Path 映射；`discover_json` 用真实浏览器捕获 XHR/fetch JSON 响应并推荐接口、自动推断字段草稿 |
| **抗改版抽取** | 每个字段可以挂多个候选（css / anchor 语义锚点 / semantic 属性关键词 / regex），按顺序回退；命中候选带命中率护栏**前移**并写回配方 |
| **配方历史 / 回滚** | 每次自愈/回滚前自动存历史版本（保留最近 10 版），可查看历史并一键回滚 |
| **质量评分 / 诊断 / 回归** | 每次抽取返回 `quality`（填充率、字段区分度、URL 合法率、校验失效、可疑信号、0-1 分）与 `diagnostics`（每个字段每个候选的命中数/命中率/示例值）以及 `validation`；质量历史可查（`quality_history`）；支持保存页面 fixture 离线试跑配方（`fixture_save/list/test/delete`）；自愈后若质量明显下降会提示回滚，开启 `auto_rollback` 可自动跳过劣化自愈 |
| **字段转换管道** | 字段级 `transform` 支持 trim/lower/upper/去前后缀/正则替换/正则提取/数字解析/日期格式化/切片/前后缀/默认值 |
| **字段校验规则** | 字段级 `validate` 支持必填 / 数字（可选 min/max）/ 日期 / URL / 正则 / 枚举；结果返回 `validation`（无效数与样例）并计入质量可疑信号；`on_fail=clear` 可清空无效值 |
| **数据集查询（模型可用）** | 新增对话工具 `p_weaver_query` 与动作 `query_results`：查询配方最新/指定运行的持久化结果，支持 `where`/`contains` 过滤、排序、字段投影、分页；`dataset_list` 返回运行次数/最近运行/结果保留情况；配方可设 `retention_runs` 覆盖结果保留条数 |
| **LLM 兜底抽取** | 确定性候选全部抽空时，可选调用宿主当前模型按字段从正文兜底抽取（`llm_fallback`，需 AI 权限） |
| **无配方也能用** | `discover` 启发式找重复兄弟块生成可验证的 css 选择器，自动识别 HTML 数据表格并按表头列名生成字段；页面无列表 DOM 时依次尝试 JSON-LD `ItemList` 与脚本嵌入 JSON（`__NEXT_DATA__` / `window.__INITIAL_STATE__` 等）；可选 `verify_pages` 抓第二页验证选择器、可选 `llm_suggest` 让 LLM 建议候选（必须通过 DOM 命中率验证才会采纳） |
| **配方（recipe）** | 一份可复用的采集配方：url + 数据源（dom / json_api）+ 列表选择器或 JSON 路径 + 字段候选；保存/导入时校验规范化（仅 http/https、候选 kind/必填项校验）；存在 SQLite，跨运行复用、可导入导出，同一配方写操作带进程内互斥锁 |
| **分页 + 并发 + 断点续采** | `run` 后台任务支持三种翻页：`page`（`{page}` 模板）、`next`（下一页链接）、`cursor`（接口游标）；page 模式可配 `run_concurrency`（1-4）并发抓页；中断/失败自动存断点（`resume:true` 续采）；按 link/title/text/整行哈希去重、跨页合并统计自愈、自愈事件落库可查 |
| **快照对比（diff）** | `monitor` / `p_weaver_diff` 对比上次结果与本次抓取，返回新增/删除/变更条目；page/next/cursor 模式**逐页**保存快照与 `ETag/If-Modified-Since` 条件请求（按旧页 URL 匹配，304 时复用旧页条目/下一页地址）；支持 `ignore_fields`/`ignore_patterns` 降噪；空结果/骤降保护不会破坏旧基线 |
| **运行结果持久化** | `run` 完成时把条目结果写入 SQLite（`run_results`，保留最近 N 次），可用 `run_history` 查看历史、`run_result` 读取某次完整结果、`run_delete` 删除记录、`run_diff` 对比两次运行；UI「运行记录」页可载入历史结果 |
| **监控 Webhook 通知** | 配置 `notify_url` 后，`monitor` 在非首次运行且发现变化时 POST JSON 到该地址（新增/删除/变更计数与样例），受 SSRF 防护约束，结果返回 `notified`；可选 `llm_diff_summary` 生成中文变化摘要并写入 `summary` 与 Webhook `payload.summary` |
| **告警规则与冷却 / 自动暂停** | 配方或 `monitor` 参数 `alert` 支持 `min_added`/`min_removed`/`min_changed`/`fields`/`contains`/`numeric_change`（如价格涨跌%）；`notify_cooldown_s` 通知冷却防刷屏；连续失败达到 `monitor_fail_pause_after` 自动暂停监控，`resume_monitor:true` 恢复 |
| **配方标签与搜索** | 配方支持 `tags`（最多 10 个）；`recipe_list` 支持 `tag`/`query` 过滤；UI 配方页支持关键字搜索与标签展示 |

---

## 二、怎么打开 / 怎么用（UI）

左侧「插件中心」→ 找到「织网者」→ 点「打开界面」。界面分三个标签页：

### 1. 采集台（最常用）

1. 填 **URL**（列表页；分页写 `https://…/list?page={page}`）
2. 需要登录时，在「登录态」下拉里选一个已存档案（不选 = 不带 cookie）
3. **探测** → 看状态码 / 引擎 / 标题 / 字节数；如果是 401/403/429/200 验证码页会被标成"疑似风控或需登录"
4. **识别结构** → 自动找重复列表块，生成 `list.selector` 和字段草稿（右边是前 5 条预览；无 DOM 列表时会尝试 JSON-LD / 嵌入 JSON）；**捕获接口** → 用真实浏览器打开页面，捕获 XHR/fetch JSON 接口并自动生成 `json_api` 配方草稿（需要本机 Playwright/Chromium）
5. 不满意就改「结构草稿」里的 `fields` JSON（候选规则见第四节）
6. **抽取一次**（同步，看结果表）或 **分页采集**（后台任务，按 `页码` 输入如 `1-3`；勾选「续采」从上次断点继续；运行中可点「取消任务」并保留断点）
7. 结果表支持 **筛选 / 点表头排序 / 分页**，可以 **导出 CSV / 导出 JSON**（CSV 为 UTF-8 BOM，Excel 直接开；以 `= + - @` 开头的值会自动加 `'` 防公式注入）
8. 「保存为配方」把当前草稿存下来，下次从下拉里载入；顶部「运行记录」页可查看历史运行并载入持久化结果

### 2. 配方

列出已保存的配方，可以 **载入 / 采集 / 历史 / 回滚 / 删除**，并支持 **导出配方 / 导入配方**（JSON 文件，导入默认生成新 id 不覆盖已有）。
自愈过的配方会保留新的首选候选，并保留历史版本——点「历史」可查看版本列表、对比当前配方与历史版本差异、恢复任意指定版本；点「回滚」快速恢复到上一次自愈前的版本。
「对比变更」结果表会以「_变化」列区分新增 / 删除 / 变更（变更行附带「_旧值」）。

### 3. 登录态

- 新建：填档案名 + Cookie（两种写法都行）+ **适用域名（必填）**
  - Cookie 头字符串：`sid=abc; lang=zh`
  - 浏览器插件导出的 JSON：`[{"name":"sid","value":"abc","expirationDate":...}]`
  - Netscape `cookies.txt`（Tab 分隔多行，支持 `#HttpOnly_` 前缀）
  - 也可以直接粘贴 JSON 对象 `{"sid":"abc"}`
  - 若导出含过期时间，列表会显示「最早过期」与「已过期 N 个」
  - 适用域名：`example.com`（同时匹配子域名）或 `*.example.com`（仅子域名）；多个用逗号/空格分隔。**未绑定域名的档案不会被使用**
- 额外请求头：JSON，例如 `{"Referer":"https://example.com/"}`
- 验证：填一个需要登录的 URL → 用选中档案访问 → 域名在绑定范围内、返回 200 且未命中风控即"会话有效"
- 删除：点档案上的删除
- 审计：登录态页底部显示最近凭据审计（save/use/deny/verify/delete 与目标 host）

### 命令行触发（对话里）

说 `weaver` 或让 AI 调「织网者」相关工具（见第三节）即可。

---

## 三、对话工具（能力包）怎么调

插件通过 `contributes.capabilities` 向鲸语贡献了 4 个对话工具，装在能力组「🌐 浏览器与网页」下
（已与主程序规范组名对齐，用 `activate_tools(["浏览器与网页"])` 或直接点工具名都能激活）。

### 1. `p_weaver_fetch` —— 抓一页，返回标题 + 正文纯文本

| 参数 | 必填 | 说明 |
|---|---|---|
| `url` | ✅ | 页面地址（仅 http/https；默认拦截内网/回环地址） |
| `auth` | | 登录态档案名（不传=不带 cookie） |
| `engine` | | `auto`（默认）/ `curl_cffi` / `httpx` / `requests` / `playwright` |
| `max_chars` | | 正文最大字符数，默认 6000，范围 100-20000 |

返回：`{ok, url, status, engine, title, blocked, text, truncated}`；被挡/失败时 `{ok:false, status, blocked, block_reason, error}`。
正文提取会自动去除导航/页脚/侧栏/脚本，优先 `article`/`main` 容器。

> 适用：读一篇文章、看一个页面内容。比内置 `fetch_url` 多了登录态托底和 TLS 指纹。

### 2. `p_weaver_run` —— 按配方抓列表，返回结构化条目

| 参数 | 必填 | 说明 |
|---|---|---|
| `recipe_id` | 二选一 | 已保存配方 id |
| `url` | 二选一 | 列表页 URL（也允许临时用；支持 `{page}`） |
| `fields` | | 临时字段定义（不传用通用草稿） |
| `pages` | | 页码，如 `1-3` / `1,4`（默认 1；同步单页模式取**第一页**替换 `{page}`） |
| `auth` | | 登录态档案名（需绑定目标域名） |
| `limit` | | 最多返回条数（默认 100） |

返回：`{ok, count, items:[{字段: 值}], missing, healed[], recipe_id, url, page, engine, llm_used}`。

> 说明：这个入口是**同步单次**（取 `pages` 第一页或按 url 直接抓）；要看完整分页 + 去重，
> 用动作 `run`（异步 job，返回 `job_id`，前端/工具按 `__job_status` 轮询）。

### 3. `p_weaver_login` —— 登录态管理

`op` 取值：`list` / `save` / `delete` / `verify`

```jsonc
// 保存（domains 必填，绑定允许携带 cookie 的域名）
{"op":"save","name":"shop_a","cookies":"sid=abc; lang=zh","domains":"shop.a, *.shop.a",
 "headers":"{\"Referer\":\"https://shop.a/\"}"}
// 列出（只有元信息，含 domains）
{"op":"list"}
// 验证（目标域名必须在 domains 范围内）
{"op":"verify","name":"shop_a","url":"https://shop.a/orders"}
// 删除
{"op":"delete","name":"shop_a"}
```

### 4. `p_weaver_diff` —— 快照对比 / 变化监控

按已保存配方抓取当前列表，与上次快照对比，返回 `added` / `removed` / `changed_items` / `counts`。
首次运行建立快照；之后仅变化时更新快照；单页监控命中 `ETag/Last-Modified` 时返回 `not_modified:true`。
若本次抓取为 0 条或失败，返回 `ok:false`、`degraded:true`、`warnings` 且**不会覆盖旧快照**。

```jsonc
{"recipe_id":"r_...","pages":"1-2","limit":100}
// 需要定时监控时，用宿主 schedule_task 定时调用 p_weaver_diff 即可
```

---

## 四、配方（recipe）长什么样，字段候选怎么写

```jsonc
{
  "id": "r_20261225_201500_123456",     // 首次保存时由 store 生成
  "name": "商品列表",
  "url": "https://example.com/list?page={page}",
  "tags": ["电商", "价格"],               // 可选：标签（≤10 个，便于搜索）
  "pages": "1-3",                        // 可选，默认 "1"
  "pagination": { "mode": "page" },      // 可选：page / next / cursor / none（见下）
  "actions": [                           // 可选：Playwright 交互动作（见下，仅渲染路径执行）
    { "type": "click", "selector": "button.load-more" },
    { "type": "wait_selector", "selector": ".item", "timeout_ms": 3000 }
  ],
  "ignore_fields": ["views"],            // 可选：监控 diff 忽略的字段
  "ignore_patterns": ["\\d+次阅读"],      // 可选：比较前从字段值剔除的文本
  "alert": {                             // 可选：监控告警规则（满足全部配置条件才触发通知）
    "min_added": 1,
    "min_changed": 1,
    "fields": ["price"],                 // 仅当这些字段变化时计入变更
    "contains": {"field": "title", "pattern": "降价"},
    "numeric_change": {"field": "price", "min_pct": 5}
  },
  "auth": "shop_a",                      // 可选，登录态档案名（需绑定该域名）
  "list": { "selector": "div.item" },    // 列表条目的容器选择器（也接受字符串）；空则启用启发式/JSON-LD
  "fields": {
    "title":  { "type": "text", "candidates": [
        { "kind": "css", "selector": "h3, h2", "attr": "text" },
        { "kind": "anchor", "text": "标题", "pick": "next" },
        { "kind": "semantic", "keywords": ["title", "name", "标题"], "attr": "text" }
    ]},
    "price":  { "type": "text", "candidates": [
        { "kind": "anchor", "text": "价格", "pick": "next" },
        { "kind": "regex", "pattern": "(?:价格|¥|￥)\\s*([0-9.]+)", "group": 1 }
    ]},
    "link":   { "type": "url", "candidates": [
        { "kind": "css", "selector": "a[href]", "attr": "href" }
    ]}
  }
}
```

### JSON API 配方示例（`source: json_api`）

```jsonc
{
  "name": "商品接口",
  "url": "https://api.example.com/list?page={page}",
  "source": "json_api",
  "json": { "path": "data.items" },          // 条目数组在 JSON 里的路径；空表示根就是数组
  "fields": {
    "title": { "type": "text", "candidates": [{"kind": "json", "path": "name"}] },
    "link":  { "type": "url",  "candidates": [{"kind": "json", "path": "url"}] },
    "price": { "type": "text", "candidates": [
        {"kind": "json", "path": "offers.price"},
        {"kind": "regex", "pattern": "\"price\":\\s*([0-9.]+)", "group": 1}
    ]}
  }
}
```

> `json_api` 配方同样支持多候选回退、命中率护栏自愈、版本回滚、分页 `{page}` / 游标、monitor 快照/ETag。
> 支持 GET 与 POST：在配方里配置 `request` 即可，`body` 中的 `{page}` / `{cursor}` / `{url}` 会按当前页替换（整个字符串正好是占位符时保留原值类型，如整数）：

```jsonc
"request": {
  "method": "POST",
  "content_type": "json",               // json（默认）或 form
  "body": {"page": "{page}", "size": 20, "keyword": "手机"},
  "headers": {"X-Api": "1", "X-Page": "{page}"}   // 可选：额外请求头（不允许 Cookie/Host/Content-Length）
}
```

> 303 重定向或跨主机重定向会自动降级为不带请求体的 GET；`playwright` 引擎不支持 POST（会降级到 HTTP 引擎）。

### 交互动作（`actions`，仅 Playwright）

| type | 参数 | 说明 |
|---|---|---|
| `click` | `selector`、可选 `timeout_ms` | 点击元素（如“加载更多/下一页”按钮） |
| `wait_selector` | `selector`、可选 `timeout_ms` | 等待元素出现 |
| `wait_ms` | `ms` | 固定等待（≤15000） |
| `scroll` | `times`（1-10）、可选 `ms`（默认 400） | 滚动到底部若干次，触发懒加载 |
| `fill` | `selector`、`value` | 输入文本；`value` 支持 `{page}` / `{cursor}` / `{url}` 占位 |
| `select` | `selector`、`value` | 选择下拉项 |

> 白名单动作，最多 20 步，禁止任意 JS 注入；单个动作失败会跳过继续后续动作。
> HTTP 引擎不执行 actions；配合 `engine=playwright`、`render_fallback` 或 `render_on_empty` 生效。

### 翻页配置（`pagination`）

| mode | 配置 | 说明 |
|---|---|---|
| `page`（默认） | `pages: "1-3"`，URL 用 `{page}` | 按页码列表抓取；`run` 支持 `run_concurrency` 并发（同域名仍受限速），`monitor` 逐页条件请求 |
| `next` | `{"mode":"next","selector":"a.next"}` | 顺序跟随“下一页”链接；不写 `selector` 时自动识别 `rel=next` 和常见“下一页/Next”文本；`pages`/`max_pages` 限制最大页数 |
| `cursor` | `{"mode":"cursor","cursor_path":"data.next_cursor","has_more_path":"data.has_more"}` | 顺序游标翻页；URL 可用 `{cursor}` 占位，或自动追加 `cursor` 查询参数（`cursor_param` 可改）；`has_more_path` 为假/游标为空即停止 |
| `none` | — | 只抓第一页 |

`discover` 检测到 `rel=next`/“下一页”链接时会在 `recipe_draft.pagination` 中建议 `{"mode":"next"}`。

### 告警规则（`alert`）

- `min_added` / `min_removed` / `min_changed`：对应变化数量下限（都配置时需同时满足）
- `fields`：只把这些字段发生变化的条目计入 `changed`（用于 `min_changed`/关键字/数值判断）
- `contains`：`{field, pattern}` 在新增/删除/变更新值里至少命中一条（不填 `field` 则匹配整行 JSON）
- `numeric_change`：`{field, min_pct}` 变更条目的数值字段变化（绝对值百分比）达到阈值
- 未配置任何规则时等价于 `changed_any`；`monitor` 返回 `alert: {trigger, reasons, failed}`，未满足规则时通知会标记 `notified.skipped`
- 可用 `monitor` 参数 `alert` 临时覆盖配方规则

### 忽略字段（监控降噪）

配方或 `monitor` 参数可传 `ignore_fields`（字段名数组/逗号串）与 `ignore_patterns`（正则数组/逗号串）：被忽略字段不参与变化判定，正则匹配的文本会在比较前从字段值中剔除。适合忽略阅读数、点赞数、抓取时间等噪声字段。

### 候选类型（按数组顺序尝试，第一个非空值胜出）

| kind | 写法 | 语义 |
|---|---|---|
| `css` | `{"kind":"css","selector":"h3","attr":"text"}` | CSS 选一个节点；`attr=text` 取文本，其它取属性（如 `href`/`src`）；`{"self":true}` 表示取条目自身 |
| `json` | `{"kind":"json","path":"offers.price"}` | json_api 数据源：按点号/数组下标路径从条目对象取值（`data.items[0].name`）；对象/数组值会序列化为文本 |
| `anchor` | `{"kind":"anchor","text":"价格","pick":"next"}` | 找到含锚点文本的最深元素，`pick`：`next` 取后面兄弟（`<span>价格</span><b>99</b>`）/ `self` 去掉标签取剩余（`价格：99元`→`99元`）/ `parent` 取父元素去标签 / `prev` 取前一个兄弟 |
| `semantic` | `{"kind":"semantic","keywords":["price","价格"],"attr":"text"}` | 在条目的 class/id/name/itemprop/data-testid/aria-label 里匹配关键词（英文按词段匹配，如 `item-title` 命中 `title`、`subtitle` 不误命中；多命中取最具体且文档靠前的元素） |
| `regex` | `{"kind":"regex","pattern":"…","group":1}` | 对条目全文做正则提取（兜底，容错最强）；带超时/嵌套量词校验防 ReDoS |

### 字段级选项

- `"type":"url"` → 值会用 `urljoin(页面地址, 值)` 转绝对地址
- `"regex":"…"` → 对命中值再做一次二次提取（不匹配则视为空）
- `"transform": [...]` → 字段转换管道（按顺序执行，最多 20 项）：

```jsonc
"price": {
  "type": "text",
  "candidates": [{"kind": "anchor", "text": "价格", "pick": "next"}],
  "transform": [
    {"op": "replace", "pattern": "[¥￥,]", "repl": ""},
    {"op": "number", "decimals": 2},
    {"op": "prefix", "value": "¥"}
  ]
}
```

| op | 参数 | 说明 |
|---|---|---|
| `trim` / `lower` / `upper` | — | 合并空白 / 小写 / 大写 |
| `strip_prefix` / `strip_suffix` | `value` | 去掉前后缀（值非空时） |
| `replace` | `pattern`（正则）、`repl` | 正则替换 |
| `extract` | `pattern`、`group`（默认 1） | 正则提取，不匹配则为空 |
| `number` | `decimals`（可选） | 提取数字（去千分位）并可选保留小数位 |
| `date` | `format`（默认 `%Y-%m-%d`） | 识别常见日期格式并格式化 |
| `slice` | `start` / `end` | 字符串切片 |
| `prefix` / `suffix` | `value` | 非空时拼前后缀 |
| `default` | `value` | 候选全空时使用默认值 |

### 字段校验（`validate`）

```jsonc
"price": {
  "type": "text",
  "candidates": [{"kind": "anchor", "text": "价格", "pick": "next"}],
  "validate": {
    "required": true,                 // 空值视为无效
    "type": "number",                 // number / date / url / regex / enum
    "min": 0, "max": 100000,          // number 范围（可选）
    "on_fail": "keep"                 // keep（默认保留但标记）或 clear（清空无效值）
  }
}
```

- `regex` 类型需配 `pattern`；`enum` 类型需配 `enum: [...]`；非 regex 类型也可加 `pattern` 额外校验
- 抽取结果新增 `validation: {字段: {invalid, samples}}`；无效行同时进入质量可疑信号

### 质量评分与自动回滚

抽取结果里的 `quality` 结构：`{rows, score, fill_rate, fields:{字段:{fill_rate,distinct,distinct_ratio,valid_rate}}, suspicious:[...]}`。
质量基线按配方存库（`recipe_quality`）；自愈发生时对比上次基线，明显下降则返回 `rollback_suggested:true` 与 warning，
`auto_rollback=true` 时直接跳过保存该次自愈（保持原配方），并在结果里返回 `rolled_back:true`。

### 自愈是怎么发生的

1. 每个字段逐候选尝试，命中即停 → 记录**本轮每行命中的候选序号**
2. 若首选（序号 0）失效、改由第 N 个候选命中 → 需满足护栏：**总行数 ≥ 3、该候选命中率 ≥ 80%、原首选命中为 0**，才把该候选**前移到第一位**并持久化回配方
3. 列表选择器失效 → `auto_discover()` 重新找重复块，优先生成 `#id`/`.class`/`data-testid` 等语义选择器（先在页面上验证等价），仅在必要时退回 `nth-of-type` 路径
4. 多页采集（`run`/`monitor`）先**合并所有页的命中统计**再统一决定是否自愈，避免逐页摇摆
5. 只有**成功抽取**才会写回——不会把临时错误学成"规律"；每次自愈前自动把旧配方存进历史版本
6. 每次变化都写进 `healing` 表（UI「最近自愈」/ `overview` 可看）；不满意可用 `recipe_rollback` 或 UI「回滚」恢复

> 注意：自愈的"前移"会改配方，但有命中率护栏和版本历史兜底；配方历史保留最近 10 个版本。

---

## 五、动作（`plugin_manage invoke` 可直接调）

| 动作 | 作用 |
|---|---|
| `overview` | 总览：配方数、登录态档案、最近运行、最近自愈 |
| `probe` | 探测 URL：状态码/引擎/标题/字节/是否疑似风控 |
| `discover` | 启发式识别列表结构/HTML 表格，返回 `list.selector` + `fields` 草稿 + 前 5 条预览 + `recipe_draft`（无 DOM 列表时尝试 JSON-LD / 嵌入 JSON）；可选 `verify_pages:true` 跨第二页验证、`llm_suggest:true` 让 LLM 建议候选并经 DOM 命中率验证 |
| `discover_json` | 用真实浏览器打开页面捕获 XHR/fetch JSON 接口，返回 `candidates`（接口地址/路径/条数/字段）与最佳 `recipe_draft`（`source: json_api`） |
| `extract` | 按 `recipe_id`（或 `recipe` 对象/单 URL）抽取一次（blocked 视为失败；json_api 走接口解析） |
| `run` | 异步分页采集（`job_id` + `__job_status` / `__job_cancel`；支持 page/next/cursor、并发、`resume:true` 断点续采；页数受 `max_pages` 限制） |
| `monitor` | 按配方（或临时 URL/fields）抓取并与上次快照对比，返回 `added` / `removed` / `changed_items` / `counts`；支持 page/next/cursor、逐页条件请求与忽略字段；空结果不覆盖旧快照 |
| `recipe_list` / `recipe_get` / `recipe_save` / `recipe_delete` | 配方管理（`recipe_save` 会校验并规范化配方，url 仅允许 http/https；`recipe_list` 支持 `tag`/`query` 过滤） |
| `recipe_history` / `recipe_revision` / `recipe_diff` / `recipe_rollback` | 查看历史版本列表 / 读取某版本全文 / 对比当前配方与该版本差异 / 回滚到最近或指定版本 |
| `recipe_export` / `recipe_import` | 导出全部或指定配方为 JSON / 导入配方（逐条校验，默认生成新 id，不覆盖已有；返回 `skipped`/`errors`） |
| `run_history` / `run_result` / `run_delete` / `run_diff` | 查看运行历史（可按 `recipe_id` 过滤，带 `has_result`）/ 读取某次 run 的持久化条目结果 / 删除运行记录及结果 / 对比两次持久化运行（added/removed/changed） |
| `query_results` / `dataset_list` | 查询配方最新/指定运行的持久化结果（where/contains/sort/fields/limit/offset）/ 列出数据集元信息（运行次数、最近运行、结果保留情况） |
| `quality_history` | 查看某配方最近 N 次抽取的质量历史（score/rows/完整 quality） |
| `fixture_save` / `fixture_list` / `fixture_test` / `fixture_delete` | 保存当前页面为 SQLite 数据目录下 `fixtures/` 的 HTML fixture / 列出 / 离线用 fixture 试跑配方（返回 preview+quality+diagnostics+validation）/ 删除 |
| `auth_list` / `auth_save` / `auth_delete` / `auth_verify` / `auth_audit` | 登录态管理（`auth_save` 接受 `domains` 绑定域名；`auth_audit` 查看凭据使用审计） |
| `capability_fetch` / `capability_run` / `capability_login` | 三个对话工具的后端动作；`p_weaver_diff` 直接用 `monitor` |

调用示例（对话/脚本里）：

```
plugin_manage(action="invoke", plugin_id="weaver", call_action="probe", args={"url":"https://example.com/"})
plugin_manage(action="invoke", plugin_id="weaver", call_action="discover", args={"url":"https://example.com/list"})
plugin_manage(action="invoke", plugin_id="weaver", call_action="recipe_save", args={"recipe": {...}})
plugin_manage(action="invoke", plugin_id="weaver", call_action="run", args={"recipe_id":"r_…","pages":"1-3"})
plugin_manage(action="invoke", plugin_id="weaver", call_action="recipe_history", args={"id":"r_…"})
plugin_manage(action="invoke", plugin_id="weaver", call_action="recipe_rollback", args={"id":"r_…"})
```

---

## 六、配置（插件中心「配置」页）

| 键 | 默认 | 说明 |
|---|---|---|
| `engine` | `auto` | 取数引擎：`auto`（阶梯升级）/ `curl_cffi` / `httpx` / `requests` / `playwright` |
| `render_fallback` | `true` | HTTP 返回 SPA 空壳/风控时，若本机有 Playwright 则用浏览器再取一次（多页任务复用同一浏览器，拦截图片/媒体/字体，逐请求做 SSRF 校验） |
| `render_wait_ms` | `1800` | Playwright 打开页面后的额外等待（毫秒） |
| `llm_fallback` | `true` | 确定性抽取为空时允许调用宿主模型兜底（需 AI 权限；提示词把它当不可信数据） |
| `auto_rollback` | `false` | 默认关闭：自愈后质量下降仅告警并建议回滚；开启后跳过劣化自愈、保持原配方 |
| `monitor_max_pages` | `5` | `monitor` / `p_weaver_diff` 单次最多对比页数 |
| `monitor_budget_s` | `90` | `monitor` / `p_weaver_diff` 单次同步执行总时间预算（秒） |
| `max_pages` | `50` | `run` 单任务最多抓取页数上限（page/next/cursor 均生效） |
| `run_concurrency` | `1` | page 模式并发抓页线程数（1-4）；next/cursor 始终顺序；同域名仍受 `polite_delay_ms` 限速 |
| `timeout_s` | `20` | 单次 fetch 总时间预算（秒，含重定向、重试与渲染兜底） |
| `retry_count` | `1` | 429/503 同引擎重试次数（支持 `Retry-After`，上限 5） |
| `max_blocks_per_page` | `3000` | 单页最多处理的条目块数（超大页面截断并提示） |
| `max_response_bytes` | `5000000` | 单次响应最大读取字节数（默认 5MB）；超过截断并标记 `truncated_response`；非文本 Content-Type 直接拒绝 |
| `allow_private_hosts` | `false` | 默认关闭 SSRF 拦截；仅在确认要采集本机/内网服务时开启（云元数据地址仍始终拦截） |
| `respect_robots` | `false` | 开启后抓取前检查目标站 `robots.txt`，被禁止的 URL 不抓取 |
| `default_auth` | `""` | 未显式指定登录态时用哪个档案 |
| `polite_delay_ms` | `400` | 同域名请求最小间隔（毫秒；跨分页/重试/监控均生效） |
| `max_items` | `500` | `run` 单任务最大返回条数（上限 5000） |
| `result_retention_runs` | `50` | `run` 持久化结果保留最近 N 次（越旧自动清理；配方可用 `retention_runs` 覆盖） |
| `encrypt_auth` | `true` | 有宿主 DPAPI 加密模块时加密 `auth.json`（默认开启；无模块自动回退明文） |
| `proxy_url` | `""` | 可选 HTTP 代理：`http://127.0.0.1:7890` / `http://user:pass@host:port`（仅 http/https 代理；作用于 HTTP 引擎与 Playwright） |
| `render_wait_selector` | `""` | 可选：Playwright 渲染兜底先等待的 CSS 选择器（配方级 `render_wait_selector` 或 `render.wait_selector` 优先；DOM 配方未指定时可用列表选择器；命中后缩短固定等待） |
| `render_on_empty` | `true` | 确定性抽取 0 条且 `render_fallback` 开启时，用 Playwright 渲染当前页再抽取一次；失败保留原结果；会额外启动浏览器，可按需关闭 |
| `notify_url` | `""` | 可选：monitor 发现变化（非首次运行）时 POST JSON 通知地址；受 SSRF 防护约束 |
| `notify_timeout_s` | `10` | Webhook 通知超时（秒，1-60） |
| `llm_diff_summary` | `false` | monitor 发现变化时用当前模型生成中文变化摘要（写入 `summary` 与 Webhook payload） |
| `notify_cooldown_s` | `300` | 同一配方/地址通知冷却时间（秒，0 关闭）；冷却中返回 `notified.skipped` |
| `monitor_fail_pause_after` | `5` | monitor 连续失败达到该次数自动暂停（0 关闭）；`resume_monitor:true` 恢复 |

---

## 七、代码结构（v1.8 已拆分）

| 文件 | 职责 |
|---|---|
| `weaver_util.py` | 文本规范化、cookie 解析、域名匹配 |
| `weaver_auth.py` | 登录态档案 `AuthStore`（域名绑定、DPAPI 加密、审计） |
| `weaver_store.py` | SQLite 存储 `RecipeStore`（配方/历史/质量基线/运行/结果/断点/自愈/快照） |
| `weaver_fetch.py` | URL 安全校验、robots/限速、取数引擎阶梯、Playwright 会话、`fetch`、接口捕获 |
| `weaver_extract.py` | 候选求值、转换管道、发现、自愈、质量评分、校验、diff、JSON API 抽取 |
| `weaver_core.py` | 兼容门面：重新导出上述模块所有符号，旧 `import weaver_core as core` 继续可用 |

## 八、数据落在哪

插件私有数据目录（`WHALETALK_PLUGIN_DATA_DIR`，通常 `data/plugin_data/weaver/`）：

| 文件 | 内容 |
|---|---|
| `auth.json` | 登录态档案 + 审计记录（cookies + headers + domains；有宿主 DPAPI 模块时整份加密，权限尽量 600） |
| `weaver.sqlite3` | `recipes`（配方）/ `recipe_revisions`（历史版本）/ `recipe_quality`（质量基线）/ `runs`（运行记录）/ `run_results`（持久化运行结果）/ `healing`（自愈记录）/ `run_checkpoints`（续采断点）/ `snapshots`（监控快照 + 页级 ETag/Last-Modified） |

---

## 九、合规边界（重要）

- ✅ 默认带同域名礼逊延迟、可配置超时与页数上限；对 429/503 会退避重试
- ✅ 登录态由你自己导入自己的 cookie，且绑定到明确域名，只能用于**你有权访问的页面**
- ✅ 默认 SSRF 防护：只抓公网 http/https，可显式开启 `respect_robots`
- ❌ 不提供验证码破解、登录爆破、绕过付费墙/反爬
- ⚠️ 抓取前请确认目标站点的 robots / 服务条款；高频请求请调大 `polite_delay_ms`

---

## 十、已知限制（如实写）

- **Playwright 为可选依赖**：未安装时自动跳过渲染兜底；多页任务会复用浏览器（每次仍新建上下文隔离 cookie）
- **无自动登录流程**：登录态靠手动导入 cookie（支持验证是否仍有效与域名校验），过期要重新导
- **LLM 兜底仅作最后手段**：确定性候选有结果时不会调用模型；无 `ai` 权限或关闭 `llm_fallback` 时跳过；会把去除导航后的正文发给当前模型
- **`llm_suggest` 仅在显式传参时调用模型**：LLM 建议的候选必须命中至少一半条目才会写入配方草稿，未命中的候选只在 `llm_suggest.report` 里统计为 rejected
- **自动回滚默认关闭**：质量护栏默认只告警 + 建议回滚，需要显式打开 `auto_rollback` 才会跳过劣化自愈
- **登录态加密按宿主能力启用**：Windows 下用宿主 DPAPI 整份加密 `auth.json`；无加密模块时明文保存；密文损坏/换用户无法解密时列表为空且拒绝覆盖写入（需重新导入 cookie）
- **持久化结果只覆盖 `run` 动作**：`extract` / `monitor` / 对话工具不落条目结果；保留最近 `result_retention_runs` 次运行（或配方级 `retention_runs`）
- **`p_weaver_query` 查询的是已持久化的 `run` 结果**：未运行 `run` 或无保留结果时返回明确错误；过滤为内存过滤（where 精确/contains 包含，不区分大小写）
- **代理仅支持 HTTP/HTTPS**：不支持 SOCKS；代理可看到目标流量，请使用信得过的代理；目标 URL 的 SSRF 校验仍然生效
- **Webhook 通知仅在 monitor 非首次运行、`changed=true` 且满足告警规则时发送**：通知失败只写进 `warnings` 与 `notified.error`，不影响监控结果；默认不重试；冷却中/未满足规则返回 `notified.skipped=true` 不计失败
- **监控自动暂停按配方/URL 记录连续失败**：暂停后需传 `resume_monitor:true` 才会重新抓取并清零失败计数
- **SQLite 结构有版本号**（`PRAGMA user_version` / `stats.schema_version`），旧库启动时自动执行建表/加列迁移
- **交互动作仅 Playwright 路径执行**：`actions` 只在真实浏览器渲染时生效（HTTP 引擎忽略）；仅支持白名单动作，不做任意脚本执行/验证码破解
- **Cookie 过期时间依赖导出文件提供**：纯 Cookie 头字符串没有过期信息；Netscape/JSON 导出才显示最早过期时间
- **fixture 内容上限 2MB**：保存的是当前抓取响应文本；`fixture_test` 对 json_api 配方同样适用（fixture 内容为 JSON 文本）
- **`p_weaver_run` 是同步单页**：完整分页/去重请用 `run` 动作（异步 job）
- **`anchor` 的 `next` 依赖 DOM 顺序**：结构奇特的页面建议用 `css` + `semantic` 组合
- **监控需要宿主调度**：`p_weaver_diff` / `monitor` 只做对比；定时请用宿主 `schedule_task` 定时调用 `p_weaver_diff`
- **条件请求按旧页 URL 匹配**：page/next/cursor 模式都会保存页级 ETag/Last-Modified 与下一页地址；只有当前页 URL 与旧页一致时才发送条件头（cursor 游标刷新导致 URL 变化时自动退化为普通抓取；304 时沿旧 next_url 继续链式校验）
- **并发只用于 page 模式**：并发抓页时 Playwright 不复用同一浏览器实例（每个需要的页面自行启动），渲染兜底场景建议 `run_concurrency=1`
- **断点续采按配方/URL 存一个断点**：同一配方并发启动多次 run 会共享/覆盖断点；需要并行采集不同范围时请用不同配方或先清理旧断点
- **JSON-LD / 嵌入 JSON 兜底只映射通用字段**：title/link/text/price/author/date/image，自定义字段仍建议用选择器；嵌入 JSON 通过启发式寻找最像列表的数组，可能漏选或误选
- **`json_api` 支持 GET/POST**：POST 支持 JSON/form 请求体与 `{page}`/`{cursor}` 占位替换；`playwright` 引擎不支持 POST（自动降级 HTTP 引擎）；`discover_json` 需要本机 Playwright + Chromium，且只能捕获当前页面实际发出的 XHR/fetch JSON
- **响应大小上限是硬截断**：超过 `max_response_bytes` 的内容会被截断，超大列表页可能需要调大或使用 `json_api`
- 联调网络：`example.com` 可达；实际结果以运行环境网络为准

---

## 十一、已验证的结果（交付时可复现）

| 验证 | 结果 |
|---|---|
| `py_compile`（main.py / weaver_core.py / 两个测试） | 通过 |
| `ruff check bundled_plugins/weaver` | 无问题 |
| `pytest bundled_plugins/weaver/tests` | **100 passed**（core 53 + main 47） |
| `pytest tests/test_plugin_system.py` | **27 passed**（宿主插件系统未回归） |
| `node --check ui/app.js` | 退出码 0 |
| 安全回归单测 | 回环/元数据/非 http/非规范数值主机被拦；跨主机重定向丢 cookie；重定向到内网被拦；未绑定/跨域名登录态被拒；配方非法 url/候选 kind 被拒 |
| 状态一致性单测 | 空结果/风控页不覆盖旧快照；304 条件请求判定未变；多页统计合并自愈不摇摆；配方历史可回滚 |
| 结构化兜底单测 | JSON-LD `ItemList` 与 `__NEXT_DATA__` / `window.__INITIAL_STATE__` 嵌入 JSON 均可抽成结构化条目 |
| JSON API 单测 | 候选接口发现/字段推断/json_api 配方校验/JSON 路径抽取/自愈回退/非法 JSON 与路径未命中提示；响应截断与二进制 Content-Type 拒绝 |
| 翻页/并发/续采单测 | next 翻页、cursor 翻页、并发抓页、失败断点保存与 `resume` 续采、多页分别 304、忽略字段降噪、discover 建议 next 翻页、断点与页级快照存储 |
| 智能抽取单测 | 字段转换管道、质量评分与可疑信号、质量基线存储、HTML 表格发现、跨页验证、LLM 候选 DOM 验证、质量下降提示回滚与 `auto_rollback` 自动回滚 |
| 持久化/凭据单测 | 运行结果入库/保留条数清理/按配方查询、登录态加密落盘与损坏密文拒绝覆盖、凭据审计记录（save/use/deny） |
| 配方历史 diff 单测 | 历史版本读取、当前配方与历史版本差异说明（list/字段候选/新增移除字段）、按指定版本回滚 |
| POST/条件监控单测 | GET/POST 请求体下发、303 重定向降级 GET 丢 body、request 校验（含 headers 非法项）、POST 分页 body `{page}` 替换、配方级请求头合并替换、next/cursor 翻页监控逐页 304 |
| 代理/渲染等待/记录删除单测 | 代理地址校验与引擎/Playwright 透传、配置级与配方级等待选择器传递、抽取为空自动渲染重试（含关闭开关与 monitor 路径）、运行记录删除后历史与结果清理 |
| 2.0 单测 | 监控变化 Webhook 通知（首次不通知/变化通知/负载计数）、两次持久化运行结果对比、配方标签规范化与 tag/query 过滤、schema 版本号 |
| 2.1 单测 | 字段 validate 校验（number/date/enum/regex/required/on_fail=clear）与质量可疑信号、最新结果/数据集元信息、`p_weaver_query`（where/contains/排序/字段投影/分页/按名称查找）、监控 LLM 变化摘要写入 Webhook |
| 2.2 单测 | 告警规则规范化与评估（阈值/字段/关键字/数值变化）、通知未达规则跳过与冷却、连续失败自动暂停与 `resume_monitor` 恢复、登录态 HTTP 401 过期审计 |
| 2.4 单测 | 交互动作 DSL 校验与透传（含 `{page}` 填充值替换）、Netscape cookies.txt 解析与过期时间提取/展示、逐候选诊断输出、质量历史存储、fixture 保存/列表/离线试跑/删除、质量历史动作 |
