# 许愿大师（wish_master）· 鲸语自带插件

把用户的任何需求，整理成一份干净、可直接发给鲸语 AI 执行的**提示词**。只给提示词，不附加分析报告或执行要求。

## 功能

- **只输出提示词（v1.5）**：结果只有「标题 + 提示词」；不再打印需求画像、核心目标、交付物、约束、假设、澄清问题、风险、验收标准、下一步建议等报告内容。
- **不替鲸语 AI 做决定**：不再规定输出路径/文件名/格式、执行步骤、使用哪些工具、验收清单、自检或汇报模板。鲸语 AI 自己知道怎么规划与执行，过多指示只会增加噪音甚至带偏任务。
- **只转写需求**：保留用户真正想做的事、必要背景与用户明确提出的约束；需求简单就写短，需求复杂才自然分段，不硬凑结构。
- **AI 自主判断**：界面不再有「详细度 / 澄清问题数 / 需要澄清要点」设置；不输出问题清单，也不强行补充假设说明。
- **可靠降级**：模型超时 / 未配置 Key / 返回格式异常 / 调用失败时，直接用「原始需求 + 补充背景」作为提示词，不拼装模板噪音。
- **流式输出稳定**：后台任务实时推送进度与模型流式文本；流式回调只做内存缓冲，进度由独立线程节流上报宿主，避免回调里再调宿主 RPC 导致管道互等、卡死或界面断连。
- **基座适配**：宿主账本托管后台任务并支持 `resume_action="resume"`；`job.progress` / `job.done` 事件实时更新界面；完成时桌面通知（`notify_on_done`）；提供 `health` 自检动作。
- **历史记录**：保存标题、提示词、原始需求与时间，支持恢复、一键复制、清空。
- **调用入口**：插件界面、对话命令 `/wish`、对话能力 `p_wish_master_prompt`（仅需 `requirement` 与可选 `context`）。

## 作为自带插件分发

本目录是鲸语仓库的**内置插件源目录**（`bundled_plugins/wish_master/`）：

- 鲸语启动时 `plugin_system.sync_bundled_plugins()` 会自动把本目录同步到 `data/plugins/wish_master/`；
- 内置插件文件更新后随版本自动同步，保留 `data/plugin_data/wish_master/` 下的配置与历史；
- 内置插件可在插件中心停用/启用，但不可卸载（从 `data/plugins` 删除会在下次启动自动恢复）；
- 手动更新源码后可在插件中心点「重载」，或重启鲸语。

## 配置项

| 配置 | 默认 | 说明 |
|---|---|---|
| `model_timeout` | `240` | 调用鲸语当前模型的超时秒数（10-600） |
| `temperature` | `0.4` | 模型温度（0-1.5） |
| `history_limit` | `20` | 历史记录保留条数 |
| `notify_on_done` | `true` | 后台分析完成时发送桌面通知 |

> 旧版本遗留的 `detail_level`、`ask_questions_max` 配置会被忽略，不影响使用。

## 开发与测试

```bash
cd bundled_plugins/wish_master
python -m ruff check . --no-cache
python -m pytest test_wish_master.py -q
```

插件通过 `whale_plugin` SDK 调用宿主能力（`ctx.ai_complete`、`ctx.call_tool` 等），不要直接 `import deepseek_client` 或读取宿主 `config.json`。
