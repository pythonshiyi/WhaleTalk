# 织网者（weaver）使用说明 & 能力调用文档

> 给鲸语 AI 的主人。这是一个通用采集插件：**登录态管理 + 取数阶梯 + 抗改版抽取 + 配方自愈 + 快照对比**。
> 插件 id：`weaver`　版本：`1.3.0`　自带源码：`bundled_plugins/weaver/`（第二个默认自带插件，随版本自动同步）

---

## 一、它是什么

一句话：**给它一个 URL 或一句意图，它把页面里的重复列表结构找出来，按你定义的字段抽成结构化的表；
页面改版了它会自己换候选，并把这次成功的候选记下来——下次直接用新的。**

和其他采集工具的区别（也是它的设计目标）：

| 能力 | 说明 |
|---|---|
| **登录态档案** | 按名字存 cookie + headers + **适用域名**（`auth.json`）；抓取时按档案名带上去，**只能发往档案绑定的域名**；列表只显示元信息，不回传 cookie 值 |
| **取数阶梯** | `curl_cffi`（Chrome TLS 指纹）→ `httpx` → `requests` → 可选 `playwright` 渲染兜底；前一个失败/被挡自动换下一个，自动识别 SPA 空壳；整次抓取共用总超时预算，429/503 支持 `Retry-After` 退避重试 |
| **安全护栏** | 仅允许 `http/https`，默认拦截回环/内网/链路本地/保留地址（SSRF）；逐跳校验重定向并跨主机丢弃 cookie；可选 `robots.txt` 与同域名限速 |
| **抗改版抽取** | 每个字段可以挂多个候选（css / anchor 语义锚点 / semantic 属性关键词 / regex），按顺序回退；命中候选带命中率护栏**前移**并写回配方 |
| **配方历史 / 回滚** | 每次自愈/回滚前自动存历史版本（保留最近 10 版），可查看历史并一键回滚 |
| **LLM 兜底抽取** | 确定性候选全部抽空时，可选调用宿主当前模型按字段从正文兜底抽取（`llm_fallback`，需 AI 权限） |
| **无配方也能用** | `discover` 启发式找重复兄弟块生成可验证的 css 选择器；页面无列表 DOM 时依次尝试 JSON-LD `ItemList` 与脚本嵌入 JSON（`__NEXT_DATA__` / `window.__INITIAL_STATE__` 等） |
| **配方（recipe）** | 一份可复用的采集配方：url + 列表选择器 + 字段候选；保存/导入时校验规范化（仅 http/https、候选 kind/必填项校验）；存在 SQLite，跨运行复用、可导入导出 |
| **分页 + 去重 + 自愈记录** | `run` 后台任务支持 `{page}` 分页、按 link/title/text/整行哈希去重、跨页合并统计自愈、自愈事件落库可查 |
| **快照对比（diff）** | `monitor` / `p_weaver_diff` 对比上次结果与本次抓取，返回新增/删除/变更条目；支持 `ETag/If-Modified-Since` 条件请求（304 直接判定未变）；空结果/骤降保护不会破坏旧基线 |

---

## 二、怎么打开 / 怎么用（UI）

左侧「插件中心」→ 找到「织网者」→ 点「打开界面」。界面分三个标签页：

### 1. 采集台（最常用）

1. 填 **URL**（列表页；分页写 `https://…/list?page={page}`）
2. 需要登录时，在「登录态」下拉里选一个已存档案（不选 = 不带 cookie）
3. **探测** → 看状态码 / 引擎 / 标题 / 字节数；如果是 401/403/429/200 验证码页会被标成"疑似风控或需登录"
4. **识别结构** → 自动找重复列表块，生成 `list.selector` 和字段草稿（右边是前 5 条预览；无 DOM 列表时会尝试 JSON-LD）
5. 不满意就改「结构草稿」里的 `fields` JSON（候选规则见第四节）
6. **抽取一次**（同步，看结果表）或 **分页采集**（后台任务，按 `页码` 输入如 `1-3`；运行中可点「取消任务」）
7. 结果表可以 **导出 CSV / 导出 JSON**（CSV 为 UTF-8 BOM，Excel 直接开；以 `= + - @` 开头的值会自动加 `'` 防公式注入）
8. 「保存为配方」把当前草稿存下来，下次从下拉里载入

### 2. 配方

列出已保存的配方，可以 **载入 / 采集 / 回滚 / 删除**，并支持 **导出配方 / 导入配方**（JSON 文件，导入默认生成新 id 不覆盖已有）。
自愈过的配方会保留新的首选候选，并保留历史版本——点「回滚」可恢复到上一次自愈前的版本。

### 3. 登录态

- 新建：填档案名 + Cookie（两种写法都行）+ **适用域名（必填）**
  - Cookie 头字符串：`sid=abc; lang=zh`
  - 浏览器插件导出的 JSON：`[{"name":"sid","value":"abc"}]`
  - 也可以直接粘贴 JSON 对象 `{"sid":"abc"}`
  - 适用域名：`example.com`（同时匹配子域名）或 `*.example.com`（仅子域名）；多个用逗号/空格分隔。**未绑定域名的档案不会被使用**
- 额外请求头：JSON，例如 `{"Referer":"https://example.com/"}`
- 验证：填一个需要登录的 URL → 用选中档案访问 → 域名在绑定范围内、返回 200 且未命中风控即"会话有效"
- 删除：点档案上的删除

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
  "pages": "1-3",                        // 可选，默认 "1"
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

### 候选类型（按数组顺序尝试，第一个非空值胜出）

| kind | 写法 | 语义 |
|---|---|---|
| `css` | `{"kind":"css","selector":"h3","attr":"text"}` | CSS 选一个节点；`attr=text` 取文本，其它取属性（如 `href`/`src`）；`{"self":true}` 表示取条目自身 |
| `anchor` | `{"kind":"anchor","text":"价格","pick":"next"}` | 找到含锚点文本的最深元素，`pick`：`next` 取后面兄弟（`<span>价格</span><b>99</b>`）/ `self` 去掉标签取剩余（`价格：99元`→`99元`）/ `parent` 取父元素去标签 / `prev` 取前一个兄弟 |
| `semantic` | `{"kind":"semantic","keywords":["price","价格"],"attr":"text"}` | 在条目的 class/id/name/itemprop/data-testid/aria-label 里匹配关键词（英文按词段匹配，如 `item-title` 命中 `title`、`subtitle` 不误命中；多命中取最具体且文档靠前的元素） |
| `regex` | `{"kind":"regex","pattern":"…","group":1}` | 对条目全文做正则提取（兜底，容错最强）；带超时/嵌套量词校验防 ReDoS |

### 字段级选项

- `"type":"url"` → 值会用 `urljoin(页面地址, 值)` 转绝对地址
- `"regex":"…"` → 对命中值再做一次二次提取（不匹配则视为空）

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
| `discover` | 启发式识别列表结构，返回 `list.selector` + `fields` 草稿 + 前 5 条预览 + `recipe_draft`（无 DOM 列表时尝试 JSON-LD） |
| `extract` | 按 `recipe_id`（或 `recipe` 对象/单 URL）抽取一次（blocked 视为失败） |
| `run` | 异步分页采集（`job_id` + `__job_status` / `__job_cancel`；页数受 `max_pages` 限制） |
| `monitor` | 按配方（或临时 URL/fields）抓取并与上次快照对比，返回 `added` / `removed` / `changed_items` / `counts`；空结果不覆盖旧快照 |
| `recipe_list` / `recipe_get` / `recipe_save` / `recipe_delete` | 配方管理（`recipe_save` 会校验并规范化配方，url 仅允许 http/https） |
| `recipe_history` / `recipe_rollback` | 查看配方历史版本 / 回滚到最近或指定版本 |
| `recipe_export` / `recipe_import` | 导出全部或指定配方为 JSON / 导入配方（逐条校验，默认生成新 id，不覆盖已有；返回 `skipped`/`errors`） |
| `auth_list` / `auth_save` / `auth_delete` / `auth_verify` | 登录态管理（`auth_save` 接受 `domains` 绑定域名） |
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
| `monitor_max_pages` | `5` | `monitor` / `p_weaver_diff` 单次最多对比页数 |
| `monitor_budget_s` | `90` | `monitor` / `p_weaver_diff` 单次同步执行总时间预算（秒） |
| `max_pages` | `50` | `run` 单任务最多抓取页数上限 |
| `timeout_s` | `20` | 单次 fetch 总时间预算（秒，含重定向、重试与渲染兜底） |
| `retry_count` | `1` | 429/503 同引擎重试次数（支持 `Retry-After`，上限 5） |
| `max_blocks_per_page` | `3000` | 单页最多处理的条目块数（超大页面截断并提示） |
| `allow_private_hosts` | `false` | 默认关闭 SSRF 拦截；仅在确认要采集本机/内网服务时开启（云元数据地址仍始终拦截） |
| `respect_robots` | `false` | 开启后抓取前检查目标站 `robots.txt`，被禁止的 URL 不抓取 |
| `default_auth` | `""` | 未显式指定登录态时用哪个档案 |
| `polite_delay_ms` | `400` | 同域名请求最小间隔（毫秒；跨分页/重试/监控均生效） |
| `max_items` | `500` | `run` 单任务最大返回条数（上限 5000） |

---

## 七、数据落在哪

插件私有数据目录（`WHALETALK_PLUGIN_DATA_DIR`，通常 `data/plugin_data/weaver/`）：

| 文件 | 内容 |
|---|---|
| `auth.json` | 登录态档案（cookies + headers + domains，本地私有；权限尽量 600） |
| `weaver.sqlite3` | `recipes`（配方）/ `recipe_revisions`（历史版本）/ `runs`（运行记录）/ `healing`（自愈记录）/ `snapshots`（监控快照 + ETag/Last-Modified） |

---

## 八、合规边界（重要）

- ✅ 默认带同域名礼逊延迟、可配置超时与页数上限；对 429/503 会退避重试
- ✅ 登录态由你自己导入自己的 cookie，且绑定到明确域名，只能用于**你有权访问的页面**
- ✅ 默认 SSRF 防护：只抓公网 http/https，可显式开启 `respect_robots`
- ❌ 不提供验证码破解、登录爆破、绕过付费墙/反爬
- ⚠️ 抓取前请确认目标站点的 robots / 服务条款；高频请求请调大 `polite_delay_ms`

---

## 九、已知限制（如实写）

- **Playwright 为可选依赖**：未安装时自动跳过渲染兜底；多页任务会复用浏览器（每次仍新建上下文隔离 cookie）
- **无自动登录流程**：登录态靠手动导入 cookie（支持验证是否仍有效与域名校验），过期要重新导
- **LLM 兜底仅作最后手段**：确定性候选有结果时不会调用模型；无 `ai` 权限或关闭 `llm_fallback` 时跳过；会把去除导航后的正文发给当前模型
- **`p_weaver_run` 是同步单页**：完整分页/去重请用 `run` 动作（异步 job）
- **`anchor` 的 `next` 依赖 DOM 顺序**：结构奇特的页面建议用 `css` + `semantic` 组合
- **监控需要宿主调度**：`p_weaver_diff` / `monitor` 只做对比；定时请用宿主 `schedule_task` 定时调用 `p_weaver_diff`
- **单页监控才用条件请求**：多页监控不会带 ETag（各页 URL 不同）
- **JSON-LD / 嵌入 JSON 兜底只映射通用字段**：title/link/text/price/author/date/image，自定义字段仍建议用选择器；嵌入 JSON 通过启发式寻找最像列表的数组，可能漏选或误选
- 联调网络：`example.com` 可达；实际结果以运行环境网络为准

---

## 十、已验证的结果（交付时可复现）

| 验证 | 结果 |
|---|---|
| `py_compile`（main.py / weaver_core.py / 两个测试） | 通过 |
| `ruff check bundled_plugins/weaver` | 无问题 |
| `pytest bundled_plugins/weaver/tests` | **48 passed**（core 30 + main 18） |
| `pytest tests/test_plugin_system.py` | **27 passed**（宿主插件系统未回归） |
| `node --check ui/app.js` | 退出码 0 |
| 安全回归单测 | 回环/元数据/非 http/非规范数值主机被拦；跨主机重定向丢 cookie；重定向到内网被拦；未绑定/跨域名登录态被拒；配方非法 url/候选 kind 被拒 |
| 状态一致性单测 | 空结果/风控页不覆盖旧快照；304 条件请求判定未变；多页统计合并自愈不摇摆；配方历史可回滚 |
| 结构化兜底单测 | JSON-LD `ItemList` 与 `__NEXT_DATA__` / `window.__INITIAL_STATE__` 嵌入 JSON 均可抽成结构化条目 |
