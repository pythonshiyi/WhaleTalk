# 织网者（weaver）使用说明 & 能力调用文档

> 给鲸语 AI 的主人。这是一个通用采集插件：**登录态管理 + 取数阶梯 + 抗改版抽取 + 配方自愈 + 快照对比**。
> 插件 id：`weaver`　版本：`1.1.0`　自带源码：`bundled_plugins/weaver/`（第二个默认自带插件，随版本自动同步）

---

## 一、它是什么

一句话：**给它一个 URL 或一句意图，它把页面里的重复列表结构找出来，按你定义的字段抽成结构化的表；
页面改版了它会自己换候选，并把这次成功的候选记下来——下次直接用新的。**

和其他采集工具的区别（也是它的设计目标）：

| 能力 | 说明 |
|---|---|
| **登录态档案** | 按名字存 cookie + headers（`auth.json`），抓取时按档案名带上去；列表只显示元信息，不回传 cookie 值 |
| **取数阶梯** | `curl_cffi`（Chrome TLS 指纹）→ `httpx` → `requests` → 可选 `playwright` 渲染兜底；前一个失败/被挡自动换下一个，自动识别 SPA 空壳 |
| **抗改版抽取** | 每个字段可以挂多个候选（css / anchor 语义锚点 / semantic 属性关键词 / regex），按顺序回退；命中候选自动**前移**并写回配方 |
| **LLM 兜底抽取** | 确定性候选全部抽空时，可选调用宿主当前模型按字段从页面文本兜底抽取（`llm_fallback`，需 AI 权限） |
| **无配方也能用** | `discover` 会启发式找页面里重复的兄弟块，生成可验证的 css 选择器 + 通用字段草稿 |
| **配方（recipe）** | 一份可复用的采集配方：url + 列表选择器 + 字段候选；存在 SQLite，跨运行复用、可导入导出 |
| **分页 + 去重 + 自愈记录** | `run` 后台任务支持 `{page}` 分页、按 link/title 去重、自愈事件落库可查 |
| **快照对比（diff）** | `monitor` / `p_weaver_diff` 对比上次结果与本次抓取，返回新增/删除/变更条目，首次运行建立快照 |

---

## 二、怎么打开 / 怎么用（UI）

左侧「插件中心」→ 找到「织网者」→ 点「打开界面」。界面分三个标签页：

### 1. 采集台（最常用）

1. 填 **URL**（列表页；分页写 `https://…/list?page={page}`）
2. 需要登录时，在「登录态」下拉里选一个已存档案（不选 = 不带 cookie）
3. **探测** → 看状态码 / 引擎 / 标题 / 字节数；如果是 401/403/429 会被标成"疑似风控或需登录"
4. **识别结构** → 自动找重复列表块，生成 `list.selector` 和字段草稿（右边是前 5 条预览）
5. 不满意就改「结构草稿」里的 `fields` JSON（候选规则见第四节）
6. **抽取一次**（同步，看结果表）或 **分页采集**（后台任务，按 `页码` 输入如 `1-3`）
7. 结果表可以 **导出 CSV**（UTF-8 BOM，Excel 直接开）
8. 「保存为配方」把当前草稿存下来，下次从下拉里载入

### 2. 配方

列出已保存的配方，可以 **载入 / 采集 / 删除**。
自愈过的配方会保留新的首选候选——这就是"越用越准"。

### 3. 登录态

- 新建：填档案名 + Cookie（两种写法都行）
  - Cookie 头字符串：`sid=abc; lang=zh`
  - 浏览器插件导出的 JSON：`[{"name":"sid","value":"abc"}]`
  - 也可以直接粘贴 JSON 对象 `{"sid":"abc"}`
- 额外请求头：JSON，例如 `{"Referer":"https://example.com/"}`
- 验证：填一个需要登录的 URL → 用选中档案访问 → 返回 200 且未命中风控即"会话有效"
- 删除：点档案上的删除

### 命令行触发（对话里）

说 `weaver` 或让 AI 调「织网者」相关工具（见第三节）即可。

---

## 三、对话工具（能力包）怎么调

插件通过 `contributes.capabilities` 向鲸语贡献了 3 个对话工具，装在能力组「🌐 浏览器与网页」下
（已与主程序规范组名对齐，用 `activate_tools(["浏览器与网页"])` 或直接点工具名都能激活）。

### 1. `p_weaver_fetch` —— 抓一页，返回标题 + 正文纯文本

| 参数 | 必填 | 说明 |
|---|---|---|
| `url` | ✅ | 页面地址 |
| `auth` | | 登录态档案名（不传=不带 cookie） |
| `engine` | | `auto`（默认）/ `curl_cffi` / `httpx` / `requests` |
| `max_chars` | | 正文最大字符数，默认 6000 |

返回：`{ok, url, status, engine, title, text, truncated}`；被挡时 `{ok:false, status, blocked, block_reason}`。

> 适用：读一篇文章、看一个页面内容。比内置 `fetch_url` 多了登录态托底和 TLS 指纹。

### 2. `p_weaver_run` —— 按配方抓列表，返回结构化条目

| 参数 | 必填 | 说明 |
|---|---|---|
| `recipe_id` | 二选一 | 已保存配方 id |
| `url` | 二选一 | 列表页 URL（也允许临时用；支持 `{page}`） |
| `fields` | | 临时字段定义（不传用通用草稿） |
| `pages` | | 页码，如 `1-3` / `1,4`（默认 1） |
| `auth` | | 登录态档案名 |
| `limit` | | 最多返回条数（默认 100） |

返回：`{ok, count, items:[{字段: 值}], missing, healed[], recipe_id, url}`。

> 说明：这个入口是**同步单次**（取 `pages` 第一页或按 url 直接抓）；要看完整分页 + 去重，
> 用动作 `run`（异步 job，返回 `job_id`，前端/工具按 `__job_status` 轮询）。

### 3. `p_weaver_login` —— 登录态管理

`op` 取值：`list` / `save` / `delete` / `verify`

```jsonc
// 保存
{"op":"save","name":"shop_a","cookies":"sid=abc; lang=zh","headers":"{\"Referer\":\"https://shop.a/\"}"}
// 列出（只有元信息）
{"op":"list"}
// 验证
{"op":"verify","name":"shop_a","url":"https://shop.a/orders"}
// 删除
{"op":"delete","name":"shop_a"}
```

### 4. `p_weaver_diff` —— 快照对比 / 变化监控

按已保存配方抓取当前列表，与上次快照对比，返回 `added` / `removed` / `changed_items` / `counts`。

```jsonc
{"recipe_id":"r_...","pages":"1-2","limit":100}
// 首次运行会建立快照；之后仅变化时更新快照
```

> 需要定时监控时，用宿主 `schedule_task` 定时调用 `p_weaver_diff` 即可；本插件只负责对比与返回变化。

---

## 四、配方（recipe）长什么样，字段候选怎么写

```jsonc
{
  "id": "r_20261225_201500_123456",     // 首次保存时由 store 生成
  "name": "商品列表",
  "url": "https://example.com/list?page={page}",
  "pages": "1-3",                        // 可选，默认 "1"
  "auth": "shop_a",                      // 可选，登录态档案名
  "list": { "selector": "div.item" },    // 列表条目的容器选择器；空则启用启发式发现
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
| `semantic` | `{"kind":"semantic","keywords":["price","价格"],"attr":"text"}` | 在条目的 class/id/name/itemprop/data-testid/aria-label 里匹配关键词 |
| `regex` | `{"kind":"regex","pattern":"…","group":1}` | 对条目全文做正则提取（兜底，容错最强） |

### 字段级选项

- `"type":"url"` → 值会用 `urljoin(页面地址, 值)` 转绝对地址
- `"regex":"…"` → 对命中值再做一次二次提取（不匹配则视为空）

### 自愈是怎么发生的

1. 每个字段逐候选尝试，命中即停 → 记录**本轮多数行命中**的候选序号
2. 若首选（序号 0）失效、改由第 N 个候选命中 → 把该候选**前移到第一位**并持久化回配方
3. 列表选择器失效 → `auto_discover()` 重新找重复块，生成可验证的 css 选择器并写回 `list.selector`
4. 每次变化都写进 `healing` 表（UI「最近自愈」/ `overview` 可看）
5. 只有**成功抽取**才会写回——不会把临时错误学成"规律"

> 注意：自愈的"前移"是永久改配方。如果你不确定，可以先 `recipe_get` 备份一份原文再跑。

---

## 五、动作（`plugin_manage invoke` 可直接调）

| 动作 | 作用 |
|---|---|
| `overview` | 总览：配方数、登录态档案、最近运行、最近自愈 |
| `probe` | 探测 URL：状态码/引擎/标题/字节/是否疑似风控 |
| `discover` | 启发式识别列表结构，返回 `list.selector` + `fields` 草稿 + 前 5 条预览 + `recipe_draft` |
| `extract` | 按 `recipe_id`（或 `recipe` 对象/单 URL）抽取一次 |
| `run` | 异步分页采集（`job_id` + `__job_status` / `__job_cancel`） |
| `monitor` | 按配方（或临时 URL/fields）抓取并与上次快照对比，返回 `added` / `removed` / `changed_items` / `counts` |
| `recipe_list` / `recipe_get` / `recipe_save` / `recipe_delete` | 配方管理 |
| `auth_list` / `auth_save` / `auth_delete` / `auth_verify` | 登录态管理 |
| `capability_fetch` / `capability_run` / `capability_login` | 三个对话工具的后端动作；`p_weaver_diff` 直接用 `monitor` |

调用示例（对话/脚本里）：

```
plugin_manage(action="invoke", plugin_id="weaver", call_action="probe", args={"url":"https://example.com/"})
plugin_manage(action="invoke", plugin_id="weaver", call_action="discover", args={"url":"https://example.com/list"})
plugin_manage(action="invoke", plugin_id="weaver", call_action="recipe_save", args={"recipe": {...}})
plugin_manage(action="invoke", plugin_id="weaver", call_action="run", args={"recipe_id":"r_…","pages":"1-3"})
```

---

## 六、配置（插件中心「配置」页）

| 键 | 默认 | 说明 |
|---|---|---|
| `engine` | `auto` | 取数引擎：`auto`（阶梯升级）/ `curl_cffi` / `httpx` / `requests` / `playwright` |
| `render_fallback` | `true` | HTTP 返回 SPA 空壳/风控时，若本机有 Playwright 则用浏览器再取一次 |
| `render_wait_ms` | `1800` | Playwright 打开页面后的额外等待（毫秒） |
| `llm_fallback` | `true` | 确定性抽取为空时允许调用宿主模型兜底（需 AI 权限） |
| `monitor_max_pages` | `5` | `monitor` / `p_weaver_diff` 单次最多对比页数 |
| `timeout_s` | `20` | 单页超时（秒） |
| `default_auth` | `""` | 未显式指定登录态时用哪个档案 |
| `polite_delay_ms` | `400` | 分页抓取的礼逊延迟（毫秒） |
| `max_items` | `500` | `run` 单任务最大返回条数 |

---

## 七、数据落在哪

插件私有数据目录（`WHALETALK_PLUGIN_DATA_DIR`，通常 `data/plugin_data/weaver/`）：

| 文件 | 内容 |
|---|---|
| `auth.json` | 登录态档案（cookies + headers，本地私有；权限尽量 600） |
| `weaver.sqlite3` | `recipes`（配方）/ `runs`（运行记录）/ `healing`（自愈记录）/ `snapshots`（监控快照） |

---

## 八、合规边界（重要）

- ✅ 默认带礼逊延迟、可配置超时与并发；对 429/503 会退避重试
- ✅ 登录态由你自己导入自己的 cookie，用于**你有权访问的页面**
- ❌ 不提供验证码破解、登录爆破、绕过付费墙/反爬
- ⚠️ 抓取前请确认目标站点的 robots / 服务条款；高频请求请调大 `polite_delay_ms`

---

## 九、已知限制（如实写）

- **Playwright 为可选依赖**：未安装时自动跳过渲染兜底，继续用 curl_cffi/httpx/requests 的结果
- **无自动登录流程**：登录态靠手动导入 cookie（支持验证是否仍有效），过期要重新导
- **LLM 兜底仅作最后手段**：确定性候选有结果时不会调用模型；无 `ai` 权限或关闭 `llm_fallback` 时跳过
- **`p_weaver_run` 是同步单页**：完整分页/去重请用 `run` 动作（异步 job）
- **`anchor` 的 `next` 依赖 DOM 顺序**：结构奇特的页面建议用 `css` + `semantic` 组合
- **监控需要宿主调度**：`p_weaver_diff` / `monitor` 只做对比；定时请用宿主 `schedule_task` 定时调用 `p_weaver_diff`
- 联调网络：`example.com` 可达；`news.ycombinator.com` 在测试环境连接超时（以实际网络为准）

---

## 十、已验证的结果（交付时可复现）

| 验证 | 结果 |
|---|---|
| `py_compile`（main.py / weaver_core.py / 两个测试） | 通过 |
| `ruff`（plugins/weaver） | 无问题 |
| `pytest bundled_plugins/weaver/tests` | **22 passed**（core 12 + main 10） |
| `pytest tests/test_plugin_system.py` | **26 passed**（宿主插件系统未回归） |
| `node --check ui/app.js` | 退出码 0 |
| `plugin_manage reload` | running，已注册工具 `p_weaver_fetch` / `p_weaver_run` / `p_weaver_login` / `p_weaver_diff` |
| 安装冒烟 | `overview` / `probe`（example.com 200 via curl_cffi）/ `discover` / `extract` / `auth_save→list→delete` 全部 ok |
| 抗改版单测 | "价格"锚点→`99.5`；语义候选第 2 位命中并前移；列表选择器失效→自愈为 `body:nth-of-type(1) > div:nth-of-type(1) > div` |
