# 许愿大师（wish_master）· 鲸语自带插件

把任何清晰 / 模糊 / 简单 / 详细的需求，先做结构化深度分析，再生成一份可直接复制给鲸语 AI 执行的**自包含提示词**。

## 功能

- **需求画像**：自动识别需求类型（插件开发、能力包/工具、自动化/定时任务、文档报告、数据分析、代码开发、内容创作、调研分析、图像/音视频、通用任务）、清晰度与缺失维度。
- **宿主能力感知**：通过插件系统 `ctx.host_info()` / `ctx.list_tools()` 读取鲸语真实可用工具清单，提示词只引用真实存在的工具与能力。
- **高质量提示词**：包含任务目标、背景与输入、输出格式与交付物路径、执行步骤、约束与边界、待确认问题、风险与验收标准。
- **结构化报告**：需求类型、信息完整度、合理假设、澄清要点、风险点、验收标准、下一步建议。
- **分步进度 + 流式输出**：生成在后台任务中执行，界面实时展示 5 个处理步骤、进度条与模型流式文本；可随时清空/取消，不受普通接口 15 秒超时限制。
- **基座适配（v1.3）**：后台任务由宿主账本托管并声明 `resume_action="resume"`（运行中断/失败后可在插件中心任务列表点「恢复」或 `plugin_manage(action="resume_job")` 重新发起，复用原需求/背景/详细度）；进度由基座自动推送 `job.progress` / `job.done` 事件，界面实时更新（旧宿主自动回退轮询）；完成时发送桌面通知（`notify_on_done`，默认开）；新增 `health` 自检动作。
- **可靠降级**：模型超时 / 未配置 Key / 返回格式异常 / 调用失败分别提示原因并给出可执行的本地兜底提示词。
- **历史记录**：保存完整结果快照，支持恢复、复制提示词 / 完整报告、清空历史。
- **调用入口**：插件界面、对话命令 `/wish`、对话能力 `p_wish_master_prompt`。

## 作为自带插件分发

本目录是鲸语仓库的**内置插件源目录**（`bundled_plugins/wish_master/`）：

- 鲸语启动时 `plugin_system.sync_bundled_plugins()` 会自动把本目录同步到 `data/plugins/wish_master/`；
- 内置插件文件更新后随版本自动同步，保留 `data/plugin_data/wish_master/` 下的配置与历史；
- 内置插件可在插件中心停用/启用，但不可卸载（从 `data/plugins` 删除会在下次启动自动恢复）；
- 手动更新源码后可在插件中心点「重载」，或重启鲸语。

## 配置项

| 配置 | 默认 | 说明 |
|---|---|---|
| `detail_level` | `auto` | 提示词详细度：`auto` / `lite` / `standard` / `deep` |
| `ask_questions_max` | `5` | 最多给出多少条澄清要点（0-8） |
| `model_timeout` | `240` | 调用鲸语当前模型的超时秒数（10-600） |
| `temperature` | `0.4` | 模型温度（0-1.5） |
| `history_limit` | `20` | 历史记录保留条数 |
| `notify_on_done` | `true` | 后台分析完成时发送桌面通知 |

## 开发与测试

```bash
cd bundled_plugins/wish_master
python -m ruff check . --no-cache
python -m pytest test_wish_master.py -q
```

插件通过 `whale_plugin` SDK 调用宿主能力（`ctx.ai_complete`、`ctx.call_tool`、`ctx.list_tools` 等），不要直接 `import deepseek_client` 或读取宿主 `config.json`。
