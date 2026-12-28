# 全站 AI 活动搜集（ai_activity_finder）v1.1 · 鲸语自带插件

用搜索引擎全网搜集**最新的 AI 相关活动信息**：比赛/大赛、征集/征稿、福利免费领（含「领鸡蛋」类）、注册/邀请奖励、内测/试用、活动/直播/课程、招募/扶持计划等。自动还原原文链接、抓取发布时间、分类打标、本地去重沉淀，支持收藏 / 已参与 / 忽略。

> 只做信息搜集与整理：不自动报名、不登录任何账号、不调用大模型（`ai: false`）。

## 功能

- **微信公众号优先（核心来源）**：
  - **搜狗微信垂直搜索**：走新版入口 `https://www.sogou.com/iweixin?tab=weixin_vertical`，用 `curl_cffi` 模拟 Chrome 绕过 TLS 指纹验证码；每张结果卡自带公众号名、发布日期、摘要与 `mp.weixin.qq.com` 链接。单次约取前 4 条分类查询（≈60–80 条微信结果），串行节流 + 命中验证码自动熔断 3 分钟，避免继续撞墙。
  - **百度移动版 `site:mp.weixin.qq.com` 定向搜索**：`m.baidu.com` 结果卡的 `dataUrl` 字段直接给出带 `__biz/mid/idx/sn` 的**微信公众号永久原文链接**、标题与摘要；风控远低于桌面百度，每个分类都执行。
  - **永久链接还原**：搜狗结果是带 `signature` 的临时跳转链接，会优先用同标题的百度移动版永久链接替换；其余用百度精确标题回查还原，失败则保留可打开的 `mp.weixin.qq.com` 链接并标注账号/日期。
- **全站补充引擎**：360、必应、桌面百度（仅深度模式，用于收集搜狐/网易/新浪/政府/高校/掘金/B站等公开网页来源）；每个引擎都有验证码/限流识别与自动熔断，单源失败不影响其它源。
- **8 大分类**：
  - `contest` 比赛/大赛（大赛、竞赛、黑客松、奖金、赛道、报名…）
  - `call` 征集/征稿（作品征集、案例征集、方案征集、投稿、申报…）
  - `benefit` 福利/免费领（免费、领取、领鸡蛋、送会员、免费额度、tokens、算力、体验金、抽奖…）
  - `invite` 注册/邀请奖励（注册有礼、邀请码、邀请有礼、拉新、返现、返佣、助力…）
  - `trial` 内测/试用（内测、公测、体验官、抢先体验、waitlist…）
  - `event` 活动/直播/课程（沙龙、直播、公开课、训练营、大会、峰会、论坛、工作坊…）
  - `recruit` 招募/扶持计划（创作者计划、加速器、孵化、奖学金、资助、校园大使…）
  - `other` 其他活动
- **原文链接还原**：自动解析百度/360/搜狗跳转链接到真实原文地址（微信公众号链接规范化为 `mp.weixin.qq.com` 原文，去重时按 `__biz/mid/idx/sn` 归一）。
- **发布时间（不误抓截止日）**：优先级为引擎时间字段 > 摘要开头的日期/「N 天前 / 昨天 / 3 小时前」等相对时间 > 「发布/更新于」关键词；摘要正文中间的「报名截止 1 月 15 日」「活动时间 2026年12月30日」不会被当成发布时间（此前会把活动误判过期过滤掉）。搜狗微信结果自带日期与公众号名，不再抓微信原文页；百度定向结果缺时间时抓原文页解析 `var ct`、`article:published_time`、JSON-LD `<time>`。
- **时间窗过滤**：默认只保留最近 30 天发布的活动（可配 1–365 天）；时间未知的条目保留并排在底部。
- **本地沉淀与去重**：按标题 + 原文 URL 去重；重复搜集不产生重复条目，更新摘要/时间并保留收藏、已参与、忽略标记；本地库容量可配（优先清理未收藏/未参与的最久未出现条目）。
- **结果治理**：默认排除标题含「招聘/校招/实习/攻略/教程/怎么/如何/指南」等非活动内容；丢弃百科/文库/知道/搜索聚合页等噪音；关键词命中 + AI 相关度 + 发布时间综合打分。
- **界面**：统计卡片、8 分类筛选（带数量）、来源（全部/仅微信公众号/仅网页）、发布时间（3/7/14/30/90 天）、排序（最新发布/最相关/最新发现）、关键词搜索、状态筛选（全部/已收藏/已参与/已忽略）、卡片操作（打开原文/收藏/标记参与/忽略/复制链接）、后台任务进度条与取消、设置与日志弹窗。微信公众号结果带「微信公众号」绿色标签与公众号名徽标。
- **对话能力 `p_ai_activity_finder`**：`collect/search`（全网搜集）、`list`（查本地）、`detail`、`mark`、`status`；返回结构化 items（标题/分类/来源/账号/发布时间/原文链接/摘要）和带原文链接的中文摘要。
- **命令**：`ai_activity` 全网搜集并返回 Top 10；`ai_activity_list` 查看本地已收录。

## 环境与依赖

- Python 依赖：`requests`（宿主已内置）；**强烈建议 `curl_cffi`**（宿主已自带 `curl_cffi 0.17+`）——搜狗微信对普通 `requests` 的 TLS 指纹会直接跳验证码，`curl_cffi` 模拟 Chrome 才能拿到微信搜索结果。缺少 `curl_cffi` 时仍可运行（搜狗降级为普通请求，较易触发验证码；百度移动版/360/必应仍可用）。
- 出网访问搜狗微信（`www.sogou.com/iweixin`）、百度移动版（`m.baidu.com`）、百度/360/必应及目标原文页；所有请求带超时，单引擎失败只记录错误不阻塞整体。
- **限流与熔断**：搜狗微信连续请求 3–5 次就会要求验证码，插件单次最多发起 4 个搜狗查询（串行 0.9s 间隔、共享会话），命中验证码后 3 分钟内不再请求搜狗；桌面百度命中安全验证后暂停 5 分钟；已有结果后遇到的限流不再作为失败提示。百度移动版 `site:mp.weixin.qq.com` 作为微信公众号永久链接的稳定来源，二者互为兜底。

## 配置（config_schema 或界面「设置」）

| 键 | 默认 | 说明 |
|---|---|---|
| `lookback_days` | `30` | 只保留最近 N 天内发布的活动（1–365；时间未知的仍保留） |
| `search_depth` | `standard` | `quick` 快速（约 24 次搜索）/ `standard` 标准（约 32 次）/ `deep` 深度（约 70 次，每分类 2 组关键词）；每个分类都包含搜狗微信 + 百度移动版公众号定向搜索 |
| `fetch_detail` | `true` | 抓原文页补发布时间与公众号名 |
| `fetch_detail_limit` | `16` | 每轮最多抓多少篇原文（0 = 不抓） |
| `max_store` | `1000` | 本地最多保留活动数（100–5000） |
| `exclude_keywords` | 招聘,校招,… | 标题排除词（逗号分隔） |

数据文件（插件私有目录 `data/plugin_data/ai_activity_finder/`）：`activities.json`（活动库 + 最近 50 次搜集记录）、`settings.json`、`run_log.json`。

## 动作（@plugin.action）

| 动作 | 参数 | 说明 |
|---|---|---|
| `collect` | `query?` `category?` `depth?` `async?` `limit?` | 全网搜集；`async=true` 返回 `job_id`（配合 `__job_status` / `__job_cancel`） |
| `list_activities` | `category?` `status?` `source?` `days?` `sort?` `keyword?` `limit?` `offset?` | 查询本地库（返回 items / total / facets / stats / last_run） |
| `get_activity` | `id` | 单条详情 |
| `mark_activity` | `id`, `flag` | `favorite/unfavorite/joined/unjoined/ignored/unignore/read` |
| `get_settings` / `save_settings` | 见上表 | 读写设置 |
| `overview` / `logs` | `limit?` | 统计 / 运行日志 |
| `capability_finder` | 见下 | 对话能力执行体 |
| `ai_activity` / `ai_activity_list` | 命令触发 | 命令行搜集 / 查看 |

## 对话能力 `p_ai_activity_finder`

参数：`action` + 可选 `query / category / days / limit / depth / id / flag / sort / source / status / keyword`。

- `collect` / `search`：按内置分类关键词（或 `query` 自定义关键词）全网搜集，返回 `items`（含 `url` 原文链接、`category_name`、`source_label`、`account`、`published_label`、`snippet`）与 `message`（带原文链接的中文列表）。
- `list`：查本地已收录（支持分类/来源/状态/天数/关键词/排序）。
- `detail`：单条详情；`mark`：标记收藏/已参与/忽略；`status`：收录统计与最近搜集记录。

调用示例：

```json
{"action": "collect", "category": "contest", "days": 14, "limit": 10}
{"action": "collect", "query": "AI 领鸡蛋", "limit": 10}
{"action": "collect", "category": "benefit", "depth": "quick"}
{"action": "list", "source": "wechat", "sort": "latest", "limit": 10}
{"action": "mark", "id": "a1b2c3d4e5f6", "flag": "favorite"}
```

## 权限

```json
"permissions": {"tools": [], "secrets": [], "net": true, "files": [], "ai": false}
```

- 仅访问搜索引擎与原文页面（https），不读写工作区文件，不调用任何工具/密钥/AI。
- 只读取公开搜索结果，不登录、不提交表单、不自动报名。

## 排错

| 现象 | 说明 / 处理 |
|---|---|
| 提示「部分搜索源不可用：搜狗微信…」 | 触发验证码后会自动熔断 3 分钟；等几分钟再点「立即搜集」即可恢复。百度移动版 `site:mp.weixin.qq.com` 是另一条微信来源，会同时尝试 |
| 提示「部分搜索源不可用：baidu_mobile…」 | 百度移动版临时风控；搜狗微信与桌面百度/360/必应仍会工作，稍后重试即恢复 |
| 想只看公众号文章 | 顶部来源筛选选「仅微信公众号」，或看统计卡「微信公众号」数量；卡片带绿色「微信公众号」标签与公众号名 |
| 想拿最新文章 | 搜狗微信结果按时间倒序，默认排序「最新发布」会把带日期的公众号新文章排最前 |
| 命中数量少 | 调大时间窗 → 把搜索深度设为 `deep`；或换更通用的关键词（如「AI 大赛」「大模型 免费额度」） |
| 结果里出现非活动文章 | 在设置里补充「标题排除词」；或忽略该条（忽略后不会再出现在默认列表） |
| 抓原文时间较慢 | 调小「每轮最多抓原文数」，或关闭「抓取原文页发布时间」 |

## 测试（14 条）

```
cd bundled_plugins/ai_activity_finder
python -m pytest tests/test_finder.py -q
```

（或 `cd data/plugins/ai_activity_finder` 执行同一命令；测试全程 mock 搜索与网络，不打真实站点。）
