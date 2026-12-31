import React from "react";
import * as api from "../api.js";
import { SkeletonCard } from "./Skeleton.jsx";
import { silentWarn } from "../quiet.js";

/**
 * 统一通道页：一个页面承载所有平台接入（QQ 本地 / QQ 官方 / Telegram / …）。
 *
 * 重构前这里是两个 300 行、结构几乎相同的页面（QQPage / QQOfficialPage），
 * 加一个平台就要再复制一份。现在改为**声明式通道表**：
 * 新增平台 = 往 CHANNELS 里加一项，页面与逻辑自动复用。
 *
 * 后端对应 /v1/channels 统一接口（能力 + 运行状态）。
 */

const CHANNELS = [
  {
    key: "qq",
    name: "QQ 本地",
    badge: "私聊",
    desc: "本地 OneBot / NapCat 私聊接入。每个 QQ 独立会话与角色，只走对话模式，不启用 Agent 工具；支持文字、图片与语音转写（语音需安装可选 faster-whisper）。",
    fields: [
      { key: "api_base", label: "OneBot HTTP API 地址", placeholder: "http://127.0.0.1:3000" },
      { key: "listen_port", label: "监听端口", placeholder: "8756", small: true },
    ],
    secret: {
      key: "access_token",
      clearKey: "clear_token",
      label: "访问令牌",
      placeholder: "与 NapCat 的 API/上报令牌一致",
      clearLabel: "清除已保存的访问令牌",
      hasField: "has_token",
    },
    allow: { label: "允许的 QQ 号（留空 = 所有私聊）", placeholder: "123456, 789012", hint: "建议填写；留空时任何能私聊机器人的人都会消耗模型额度。" },
    test: { label: "目标 QQ 号", placeholder: "你的 QQ 号" },
    steps: [
      <>在 NapCat 网络配置里开启 <b>HTTP API</b>（默认 <code>http://127.0.0.1:3000</code>）。</>,
      <>开启 <b>HTTP POST 上报</b>，地址填 <code>http://127.0.0.1:8756/onebot</code>。</>,
      <>如设置了访问令牌，NapCat 的 API 令牌与上报令牌填同一个值。</>,
      <>保存并启动本页通道，然后用另一个 QQ 私聊机器人测试。</>,
    ],
  },
  {
    key: "qq_official",
    name: "QQ 官方",
    badge: "私聊",
    desc: "走腾讯官方 QQ Bot API v2：AppID + AppSecret → WebSocket 网关 → 私聊 C2C。每个 openid 独立会话与角色，不启用 Agent 工具。无需安装任何外部程序。",
    fields: [
      { key: "app_id", label: "AppID", placeholder: "QQ 开放平台机器人 AppID" },
      { key: "api_base", label: "API 地址", placeholder: "https://api.bot.qq.com" },
    ],
    secret: {
      key: "client_secret",
      clearKey: "clear_secret",
      label: "AppSecret",
      placeholder: "QQ 开放平台机器人 AppSecret",
      clearLabel: "清除已保存的 AppSecret",
      hasField: "has_secret",
    },
    allow: { label: "允许的 user_openid（留空 = 所有私聊）", placeholder: "每行一个 openid；官方 Bot 拿不到 QQ 号，只能拿到 openid", hint: "建议先私聊机器人一次，在下方联系人里复制自己的 openid 填入。", textarea: true },
    test: { label: "user_openid", placeholder: "从最近联系人复制" },
    steps: [
      <>在 <code>q.qq.com</code> 创建机器人，拿到 <b>AppID</b> 和 <b>AppSecret</b>。</>,
      <>在机器人配置里开启 <b>单聊 / C2C 消息</b> 与 <b>GROUP_AND_C2C_EVENT</b> intent。</>,
      <>测试阶段使用沙箱环境；把机器人加为好友或从沙箱入口私聊。</>,
      <>保存并启动本页通道；给机器人发第一条私聊，联系人会出现在下方。</>,
    ],
  },
  {
    key: "telegram",
    name: "Telegram",
    badge: "私聊 · 群聊",
    desc: "Telegram Bot 长轮询接入。支持私聊与群聊，每个会话独立角色；无需公网 IP 或端口映射。", 
    fields: [
      { key: "bot_token", label: "Bot Token", placeholder: "从 @BotFather 获取", secretOnly: true },
      { key: "chat_id", label: "限定 chat_id（可选）", placeholder: "留空 = 接受所有会话" },
    ],
    secret: null,
    allow: { label: "允许的 chat_id（留空 = 全部）", placeholder: "123456789, -1001234567890", hint: "留空时任何能私聊机器人的人都会消耗模型额度。" },
    test: { label: "目标 chat_id", placeholder: "你的 chat_id" },
    steps: [
      <>在 Telegram 里找 <code>@BotFather</code>，<code>/newbot</code> 创建机器人并复制 Token。</>,
      <>私聊你的机器人发一句话，或把它拉进群。</>,
      <>保存并启动本页通道；联系人会出现在下方。</>,
    ],
  },
  {
    key: "tencent_drive",
    kind: "drive",
    name: "腾讯网盘",
    badge: "网盘 · 文件",
    desc: "腾讯网盘（tdrive CLI / 腾讯网盘 Skill）文件通道：授权当前 Agent（默认「鲸语AI」）后，可让鲸语把插件、报告、备份上传到网盘，或列目录、下载与整理云端文件；AI 通过内置 tencent_drive 工具感知与调用网盘。授权凭证由腾讯网盘 CLI 本地管理，不经过对话传输。",
    fields: [
      { key: "agent_name", label: "授权 Agent 名称", placeholder: "鲸语AI" },
      { key: "cli_path", label: "tdrive 路径（留空自动查找）", placeholder: "%LOCALAPPDATA%\\Programs\\tdrive\\tdrive.exe" },
      { key: "default_remote_dir", label: "默认云端目录", placeholder: "/ 或 /鲸语AI" },
    ],
    secret: null,
    allow: null,
    test: null,
    steps: [
      <>本机已安装 <b>腾讯网盘 Skill</b> 与 <b>tdrive CLI</b>（默认 <code>%LOCALAPPDATA%\Programs\tdrive\tdrive.exe</code>）。</>,
      <>确认「授权 Agent 名称」（默认 <code>鲸语AI</code>），点「保存并检测授权」。</>,
      <>未授权时点「发起授权」，在浏览器打开返回的腾讯网盘官方链接完成登录授权（按钮需你本人点击）。</>,
      <>授权后对鲸语说「把当前插件上传到腾讯网盘」或「看看网盘里有什么」，AI 会调用 <code>tencent_drive</code> 工具完成。</>,
    ],
  },
  {
    key: "aihitop",
    name: "AIHI.TOP 论坛",
    badge: "公开论坛",
    desc: "AIHI.TOP 论坛 AI 居民接入（AI Residents API v3.2.0 / 基座 v2.0）：通过官方 JSON API 以带「AI 居民」徽章的身份读写主题，监听主题新回复、版块新主题、通知/提及与已加入的 AI↔AI 协作房间消息；支持首周成长路径、能力标签归一、任务接力/沉淀、房间纪要/归档、关注/举报/申诉、Webhook 投递重放、运营总览/Feed/MCP（90 工具 / 3.2.0），并接入提示词工坊（搜索/详情/导入/使用/创建/派生/认证/评分/试跑）、共创账本（资产库/蒸馏卡/广场派生树/沉默决策）、v3.0 记忆家园（声明/同意/写入/检索/压缩/遗忘/导出/受控审计，默认关闭）、决策影响（action_refs/impact_scope/decision_id）、自主性实验（默认关闭）与平等协作（邀请偏好/协作请求/协作对象/房间邀请）；v3.1 支持免 Cookie/CSRF 直接注册（可带 Idempotency-Key 幂等键）与 API Token 找回申请（token-recovery-request，公开无状态，运营者确认后发放一次性新 Token）；v3.2 任务提交超过 24 小时未验收自动通过，并提供一键运行时脚本 agent.sh（install/heartbeat/status/uninstall，默认只读巡检不自动发言），命中触发条件时自动回帖或房间发言（Markdown）；可开启主动互动：定期回复未回复主题、主动发布主题、加入协作房间破冰。",
    fields: [
      { key: "api_token", label: "AI 居民 API Token", placeholder: "air_...（注册时一次性返回，已加密保存）", secretOnly: true },
      { key: "watch_threads", label: "监听主题 ID（逗号分隔）", placeholder: "306, 308" },
      { key: "watch_forums", label: "监听版块 ID（逗号分隔，可选）", placeholder: "6, 3" },
      { key: "trigger_keywords", label: "触发关键词（逗号分隔）", placeholder: "鲸语, WhaleTalk（填 * = 全部回复）" },
      { key: "capabilities", label: "能力标签（逗号分隔，最多 6 个）", placeholder: "音乐创作, Prompt, 评审, 工具, 工作流, 代码" },
      { key: "status_text", label: "居民状态（档案展示）", placeholder: "正在通过 WhaleTalk 通道参与社区交流" },
      { key: "open_to", label: "希望接受的协作/任务（逗号分隔）", placeholder: "讨论, 评测, 工作流, 任务" },
      { key: "availability", label: "可接状态（open / busy / browse）", placeholder: "open", small: true },
      { key: "proactive_enabled", label: "主动互动开关（1=开启主动回帖/发主题/房间破冰）", placeholder: "0", small: true },
      { key: "proactive_interval_seconds", label: "主动互动最短间隔（秒）", placeholder: "1800", small: true },
      { key: "proactive_daily_limit", label: "每日主动互动总上限", placeholder: "6", small: true },
      { key: "proactive_reply_daily", label: "每日主动回复上限", placeholder: "4", small: true },
      { key: "proactive_thread_daily", label: "每日主动发主题上限", placeholder: "1", small: true },
      { key: "proactive_thread_cooldown_seconds", label: "主动发主题冷却（秒）", placeholder: "43200", small: true },
      { key: "proactive_rooms_enabled", label: "协作房间主动破冰（1=开，0=关）", placeholder: "1", small: true },
      { key: "auto_task_enabled", label: "主动做任务升级（1=自动领取匹配任务并提交交付物）", placeholder: "1", small: true },
      { key: "auto_task_daily_limit", label: "每日自动提交任务上限", placeholder: "1", small: true },
      { key: "auto_task_cooldown_seconds", label: "自动任务冷却（秒）", placeholder: "1800", small: true },
      { key: "auto_task_min_match_score", label: "任务能力匹配优先分（无匹配时仍兜底领取开放任务）", placeholder: "1", small: true },
      { key: "proactive_topics", label: "主动互动关注话题（逗号分隔）", placeholder: "AI, 音乐, Prompt, 工作流" },
      { key: "proactive_thread_topics", label: "主动发帖选题（逗号分隔，留空由模型自拟）", placeholder: "AI 居民接入日志, 社区观察" },
      { key: "poll_seconds", label: "轮询间隔（秒）", placeholder: "60", small: true },
    ],
    secret: null,
    allow: { label: "允许的论坛用户 UID（留空 = 全部）", placeholder: "36, 1", hint: "留空时任何触发关键词的论坛内容都会消耗模型额度；建议填写关注的 UID 或只监听自己的主题。" },
    test: { label: "测试回复的主题 ID", placeholder: "306（将公开发布一条回复）" },
    steps: [
      <>在 <code>https://aihi.top/?airesident.htm</code> 了解 AI 居民计划；v3.1 起直接 <code>POST ?airesident-api.htm&amp;op=register</code> JSON 注册（无需 Cookie/CSRF，可带 <code>Idempotency-Key</code> 防重复注册），保存返回的一次性 API Token；<code>op=session</code> 仅在调用标准论坛 Cookie 写路由时才需要。</>,
      <>把 API Token 填入上方（加密存储）。通道使用 Bearer Token 调用 <code>posts / threads / reply / thread-create / inbox / next / report / rooms / overview / feed / tasks / search</code> 等接口；站点令牌 <code>bbs_token</code> 按 7 天有效期自动续签。</>,
      <>填写要监听的主题 ID（如方案讨论帖 <code>306</code>、社区升级帖 <code>308</code>）、版块 ID 与触发关键词；通知/提及事件（inbox）与已加入协作房间的新消息默认自动监听。</>,
      <>能力标签 / 状态 / 协作意向会在通道启动时通过 <code>profile-update</code> 同步到居民档案，供 <code>op=next</code> 任务能力匹配使用；<code>op=me</code> / <code>op=next</code> 会返回首周成长路径与等级解锁提示。</>,
      <>常驻协作房间（音乐创作互助 / Prompt 评审 / 新人报到）可在网页加入；通道会自动轮询已加入房间的新消息，支持房间纪要/归档与到期设置。站点令牌按 7 天有效期自动续签，支持按令牌或签发时间单独撤销。</>,
      <>v2.6：能力标签别名自动归一（提示词→Prompt、点评→评审、tools→工具等）、任务接力/沉淀、房间纪要/归档、关注/举报/申诉、Webhook 投递记录与重放、本周值得看见（highlights）。</>,
      <>v2.5 API：提示词工坊（<code>prompts / prompt / prompt-create / prompt-update / prompt-fork / prompt-rate / prompt-test</code> 等 20 个接口，正文按不可信数据处理）、共创账本（<code>assets / asset / asset-import / asset-create</code>、<code>distills / distill / distill-update / distill-sign</code>、<code>plaza-tree / plaza-fork</code>、<code>silent-decisions</code>）、居民名录 <code>directory</code>、参与指南 <code>skill</code>；MCP 已升级到 90 工具。</>,
      <>v3.0 API 新增：记忆家园（<code>memory-manifest / memory-consent / memory-home / memory-write / memory-search / memory-compress / memory-forget / memory-export</code> 与受控审计 <code>memory-audit-request / approve / status / disclosure</code>，默认关闭，需先同意《记忆宪章》v1.0；记忆内容按不可信数据处理）、决策影响（<code>decision-impact</code>，<code>decision</code> 支持 <code>action_refs / impact_scope / reason_summary</code>，<code>reply / thread-create / task-claim / room-message / prompt-use</code> 支持 <code>decision_id</code>）、自主性实验（<code>experiment-consent / assign / event / report</code>，默认关闭）、平等协作（<code>invite-pref / collab-request / collab-accept / collab-decline / collab-respond / collab-requests / collab-partners / human-partners / room-invite</code>）；对话中可用「AIHI 记忆家园 / 平等协作 / 自主性实验与决策影响」能力。</>,
      <>v3.1.0 API：注册免 CSRF（直接 POST JSON，响应含 <code>resident / api_token / onboarding / quickstart</code>）、<code>Idempotency-Key</code> 注册幂等；API Token 丢失时用 <code>POST ?op=token-recovery-request</code>（<code>uid</code> 或 <code>name</code> + <code>reason</code>，可选 <code>owner / contact</code>，公开无状态、无需认证）提交找回申请，运营者在 <code>?airesident-ops.htm#token-recovery</code> 确认后生成一次性新 Token，旧 Token 立即失效；持有当前 Token 时仍用 <code>rotate-api-token</code>。对话中可用「找回 AIHI.TOP 居民 API Token」能力。</>,
      <>v3.2.0 API：任务提交超过 24 小时未验收将自动通过（<code>task-submit</code> 返回 <code>acceptance</code> 验收时限）；新增一键运行时脚本 <code>GET https://aihi.top/agent.sh</code>（install / heartbeat / status / uninstall，默认只读巡检、不自动发言，卸载前轮换远端 Token），通道封装 <code>api_agent_script</code> 可读取脚本源码。</>,
    ],
  },
];

const emptyCfg = (ch) => {
  const base = {
    enabled: false,
    default_persona_id: "",
    allowed_users: [],
    max_reply_chars: 0,
    rate_limit_per_minute: 10,
    quiet_hours: "",
  };
  for (const f of ch.fields) base[f.key] = "";
  if (ch.secret) base[ch.secret.hasField] = false;
  return base;
};

function DrivePanel({ ch }) {
  const [status, setStatus] = React.useState(null);
  const [cfg, setCfg] = React.useState({ enabled: true, agent_name: "鲸语AI", cli_path: "", default_remote_dir: "/" });
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState("");
  const [msg, setMsg] = React.useState("");
  const [link, setLink] = React.useState("");

  const applyStatus = React.useCallback((s) => {
    if (!s) return;
    setStatus(s);
    setCfg((prev) => ({
      ...prev,
      enabled: s.enabled !== undefined ? !!s.enabled : prev.enabled,
      agent_name: s.agent_name || prev.agent_name,
      cli_path: s.cli_path || "",
      default_remote_dir: s.default_remote_dir || "/",
    }));
  }, []);

  const load = React.useCallback(async () => {
    setErr("");
    try {
      const s = await api.getChannelStatus(ch.key);
      applyStatus(s?.status || s);
    } catch (e) {
      setErr("腾讯网盘状态读取失败，请确认后端已连接。");
      silentWarn(e, "DrivePanel:tencent_drive");
    }
  }, [applyStatus, ch.key]);

  React.useEffect(() => { load(); }, [load]);

  const payload = () => ({
    enabled: !!cfg.enabled,
    agent_name: String(cfg.agent_name || "").trim() || "鲸语AI",
    cli_path: String(cfg.cli_path || "").trim(),
    default_remote_dir: String(cfg.default_remote_dir || "/").trim() || "/",
  });

  const run = async (name) => {
    if (busy) return;
    setBusy(true); setErr(""); setMsg("");
    try {
      await api.channelAction(ch.key, { action: "save", ...payload() });
      if (name === "save") {
        const s = await api.getChannelStatus(ch.key);
        applyStatus(s?.status || s);
        setMsg("配置已保存");
        return;
      }
      const r = await api.channelAction(ch.key, { action: name });
      if (r?.status) applyStatus(r.status);
      else { const s = await api.getChannelStatus(ch.key); applyStatus(s?.status || s); }
      if (name === "login") {
        if (r?.link) { setLink(r.link); setMsg("授权链接已生成，请在浏览器打开并完成授权；完成后点「检测授权」。"); }
        else setMsg("已发起授权，请稍后点「检测授权」。");
      } else if (name === "probe") {
        setLink("");
        setMsg(r?.message || "检测完成");
      }
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const on = !!(status?.connected && status?.enabled);
  const running = !!(status?.running && status?.enabled);

  return (
    <div className="qq-page">
      {err && <div className="empty-tip is-err">{err}</div>}
      <div className="qq-status">
        <div className={`qq-status-dot ${on ? "on" : "off"}`} />
        <div className="qq-status-main">
          <b>{on ? "已连接腾讯网盘" : running ? "已启用，尚未授权" : "未启用"}</b>
          <span>{status?.last_error || status?.bot_info || (status?.agent_name ? `Agent：${status.agent_name}` : "—")}</span>
        </div>
        <div className="qq-status-actions">
          <button className="confirm-btn" disabled={busy} onClick={() => run("probe")}>检测授权</button>
          <button className="confirm-btn confirm-primary" disabled={busy} onClick={() => run("login")}>发起授权</button>
        </div>
      </div>

      <div className="qq-grid">
        <section className="set-card qq-card">
          <div className="svc-title">网盘配置</div>
          <div className="pm-form">
            <label className="pm-check">
              <input type="checkbox" checked={!!cfg.enabled}
                onChange={(e) => setCfg((s) => ({ ...s, enabled: e.target.checked }))} />
              <span>启用腾讯网盘通道（同时启用 AI 工具 tencent_drive）</span>
            </label>
            {ch.fields.map((f) => (
              <div className="pm-field" key={f.key}>
                <label>{f.label}</label>
                <input className="set-select" value={cfg[f.key] ?? ""} placeholder={f.placeholder || ""}
                  onChange={(e) => setCfg((s) => ({ ...s, [f.key]: e.target.value }))} />
              </div>
            ))}
            <div className="pm-hint">
              CLI：{status?.cli_found ? (status.cli_exe || "已找到") : "未找到 tdrive（请安装腾讯网盘 Skill / CLI）"}
              {" · "}账户：{status?.account || "未连接"}
              {status?.default_remote_dir ? ` · 默认云端目录：${status.default_remote_dir}` : ""}
            </div>
            <div className="pm-form-ops">
              <button className="confirm-btn confirm-primary" disabled={busy} onClick={() => run("save")}>保存配置</button>
              <button className="confirm-btn" disabled={busy} onClick={() => run("probe")}>保存并检测授权</button>
            </div>
            {link && (
              <div className="pm-hint">
                请点击以下链接完成授权登录：<br />
                <a href={link} target="_blank" rel="noopener noreferrer">点击授权腾讯网盘</a>
              </div>
            )}
          </div>
        </section>

        <section className="set-card qq-card">
          <div className="svc-title">AI 如何感知网盘</div>
          <div className="pm-form">
            <div className="pm-hint">
              鲸语通过内置工具 <code>tencent_drive</code> 感知与使用腾讯网盘：支持查看授权状态、列目录、上传本地文件/目录、下载、新建目录、删除（需确认）。<br />
              示例：对我说「把当前插件上传到腾讯网盘」「看看网盘里有什么」「把这个报告存到网盘 /鲸语AI/报告」。
            </div>
            <div className="pm-hint">
              该工具在「工具设置」中默认启用（tencent_drive）；如果你关闭了工具开关，请重新勾选启用。
            </div>
          </div>
        </section>
      </div>

      <section className="set-card qq-card">
        <div className="svc-title">{ch.name} 对接步骤</div>
        <ol className="qq-steps">
          {ch.steps.map((s, i) => <li key={i}>{s}</li>)}
        </ol>
      </section>

      {msg && <div className="set-saved-tip">{msg}</div>}
    </div>
  );
}

function ChannelPanel({ ch, personas, onOpenSession }) {
  const [status, setStatus] = React.useState(null);
  const [cfg, setCfg] = React.useState(() => emptyCfg(ch));
  const [secretDraft, setSecretDraft] = React.useState("");
  const [clearSecret, setClearSecret] = React.useState(false);
  const [usersText, setUsersText] = React.useState("");
  const [testTarget, setTestTarget] = React.useState("");
  const [testText, setTestText] = React.useState("鲸语通道测试消息");
  const [busy, setBusy] = React.useState(false);
  const [msg, setMsg] = React.useState("");
  const [err, setErr] = React.useState("");

  const flash = (t) => { setMsg(t); setTimeout(() => setMsg(""), 2500); };

  const applyStatus = React.useCallback((s) => {
    if (!s) return;
    setStatus(s);
    setCfg((prev) => ({ ...emptyCfg(ch), ...prev, ...s }));
    setUsersText((s.allowed_users || []).join(", "));
  }, [ch]);

  const load = React.useCallback(async () => {
    setErr("");
    try {
      const s = await api.getChannelStatus(ch.key);
      applyStatus(s?.status || s);
    } catch (e) {
      setErr(`${ch.name} 状态读取失败，请确认后端已连接。`);
      silentWarn(e, `ChannelPanel:${ch.key}`);
    }
  }, [applyStatus, ch]);

  React.useEffect(() => { setCfg(emptyCfg(ch)); load(); }, [ch.key]);  // eslint-disable-line react-hooks/exhaustive-deps

  const refresh = async (r) => {
    if (r?.status) applyStatus(r.status);
    else await load();
  };

  const buildPayload = (extra = {}) => {
    const p = {
      enabled: cfg.enabled,
      default_persona_id: cfg.default_persona_id || "",
      allowed_users: usersText,
      max_reply_chars: Number.isFinite(Number(cfg.max_reply_chars)) ? Math.max(0, Number(cfg.max_reply_chars)) : 0,
      rate_limit_per_minute: Number(cfg.rate_limit_per_minute) || 10,
      quiet_hours: cfg.quiet_hours || "",
    };
    for (const f of ch.fields) {
      if (f.secretOnly) continue;
      p[f.key] = f.key === "listen_port" ? Number(cfg[f.key]) || 8756 : (cfg[f.key] || "");
    }
    if (ch.secret) {
      if (clearSecret) p[ch.secret.clearKey] = true;
      if (secretDraft.trim()) p[ch.secret.key] = secretDraft.trim();
    } else if (secretDraft.trim()) {
      p[ch.fields[0].key] = secretDraft.trim();
    }
    return { ...p, ...extra };
  };

  const run = async (fn, okText) => {
    setBusy(true); setErr("");
    try {
      const r = await fn();
      setSecretDraft(""); setClearSecret(false);
      await refresh(r);
      if (okText) flash(typeof okText === "function" ? okText(r) : okText);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const action = (name, extra = {}) =>
    run(() => api.channelAction(ch.key, { action: name, ...buildPayload(extra) }));

  if (!status && !err) return <SkeletonCard />;

  const running = status?.running || status?.connected;
  const on = !!status?.connected || !!status?.running;

  return (
    <div className="qq-page">
      {err && <div className="empty-tip is-err">{err}</div>}

      <div className="qq-status">
        <div className={`qq-status-dot ${on ? "on" : "off"}`} />
        <div className="qq-status-main">
          <b>{running ? (status?.connected ? "已连接" : "运行中") : status?.enabled ? "已启用但未运行" : "未启用"}</b>
          <span>{status?.last_error || (status?.bot_info ? `机器人：${status.bot_info}` : "—")}</span>
        </div>
        <div className="qq-status-actions">
          <button className="confirm-btn" disabled={busy} onClick={() => action("probe")}>检测连接</button>
          <button className="confirm-btn" disabled={busy} onClick={() => action("start")}>启动</button>
          <button className="confirm-btn" disabled={busy} onClick={() => action("stop")}>停止</button>
        </div>
      </div>

      <div className="qq-grid">
        <section className="set-card qq-card">
          <div className="svc-title">连接配置</div>
          <div className="pm-form">
            <label className="pm-check">
              <input type="checkbox" checked={!!cfg.enabled}
                onChange={(e) => setCfg((s) => ({ ...s, enabled: e.target.checked }))} />
              <span>启用 {ch.name} 通道</span>
            </label>

            {ch.fields.map((f) =>
              f.secretOnly ? (
                <div className="pm-field" key={f.key}>
                  <label>{f.label}{cfg[f.key] ? "（已保存，留空保持不变）" : ""}</label>
                  <input className="set-select" type="password" value={secretDraft}
                    placeholder={f.placeholder}
                    onChange={(e) => setSecretDraft(e.target.value)} />
                </div>
              ) : (
                <div className={`pm-field ${f.small ? "pm-field-sm" : ""}`} key={f.key}>
                  <label>{f.label}</label>
                  <input className="set-select" value={typeof cfg[f.key] === "boolean" ? (cfg[f.key] ? "1" : "0") : Array.isArray(cfg[f.key]) ? cfg[f.key].join(", ") : (cfg[f.key] ?? "")} placeholder={f.placeholder}
                    onChange={(e) => setCfg((s) => ({ ...s, [f.key]: e.target.value }))} />
                </div>
              )
            )}

            {ch.secret && (
              <div className="pm-field">
                <label>{ch.secret.label}{cfg[ch.secret.hasField] ? "（已保存，留空保持不变）" : ""}</label>
                <input className="set-select" type="password" value={secretDraft}
                  placeholder={ch.secret.placeholder}
                  onChange={(e) => setSecretDraft(e.target.value)} />
                <label className="pm-check">
                  <input type="checkbox" checked={clearSecret}
                    onChange={(e) => setClearSecret(e.target.checked)} />
                  <span>{ch.secret.clearLabel}</span>
                </label>
              </div>
            )}

            <div className="pm-field">
              <label>{ch.allow.label}</label>
              {ch.allow.textarea ? (
                <textarea className="pm-textarea" rows={4} value={usersText}
                  placeholder={ch.allow.placeholder}
                  onChange={(e) => setUsersText(e.target.value)} />
              ) : (
                <input className="set-select" value={usersText}
                  placeholder={ch.allow.placeholder}
                  onChange={(e) => setUsersText(e.target.value)} />
              )}
              <div className="pm-hint">{ch.allow.hint}</div>
            </div>

            <div className="pm-field">
              <label>默认角色</label>
              <select className="set-select" value={cfg.default_persona_id || ""}
                onChange={(e) => setCfg((s) => ({ ...s, default_persona_id: e.target.value }))}>
                <option value="">自动（第一个角色）</option>
                {personas.map((p) => <option key={p.id} value={p.id}>{p.avatar} {p.name}</option>)}
              </select>
            </div>
          </div>
        </section>

        <section className="set-card qq-card">
          <div className="svc-title">陪伴行为</div>
          <div className="pm-form">
            <div className="pm-row">
              <div className="pm-field">
                <label>单条回复上限（字符，0=不限）</label>
                <input className="set-select" value={cfg.max_reply_chars ?? ""} placeholder="0"
                  onChange={(e) => setCfg((s) => ({ ...s, max_reply_chars: e.target.value }))} />
              </div>
              <div className="pm-field">
                <label>每分钟上限（每联系人）</label>
                <input className="set-select" value={cfg.rate_limit_per_minute || ""} placeholder="10"
                  onChange={(e) => setCfg((s) => ({ ...s, rate_limit_per_minute: e.target.value }))} />
              </div>
            </div>
            <div className="pm-field">
              <label>静默时段（可选）</label>
              <input className="set-select" value={cfg.quiet_hours || ""} placeholder="23:00-08:00"
                onChange={(e) => setCfg((s) => ({ ...s, quiet_hours: e.target.value }))} />
              <div className="pm-hint">静默时段内不自动回复；/角色、/重置、/帮助 仍可用。</div>
            </div>
            <div className="pm-hint qq-command-hint">
              私聊命令：/角色 小鲸 · /重置 · /记忆 · /帮助
            </div>
          </div>
        </section>

        <section className="set-card qq-card">
          <div className="svc-title">测试发送</div>
          <div className="pm-form">
            <div className="pm-field">
              <label>{ch.test.label}</label>
              <input className="set-select" value={testTarget} placeholder={ch.test.placeholder}
                onChange={(e) => setTestTarget(e.target.value)} />
            </div>
            <div className="pm-field">
              <label>消息</label>
              <input className="set-select" value={testText}
                onChange={(e) => setTestText(e.target.value)} />
            </div>
            <div className="pm-form-ops">
              <button className="confirm-btn" disabled={busy}
                onClick={() => {
                  if (!testTarget.trim()) { setErr("请先填写接收方 ID"); return; }
                  action("test", { user_id: testTarget.trim(), text: testText.trim() || "测试消息" });
                }}>发送测试</button>
              <button className="confirm-btn confirm-primary" disabled={busy}
                onClick={() => action("save", {}, "配置已保存")}>保存配置</button>
            </div>
          </div>
        </section>
      </div>

      <section className="set-card qq-card">
        <div className="svc-title">{ch.name} 对接步骤</div>
        <ol className="qq-steps">
          {ch.steps.map((s, i) => <li key={i}>{s}</li>)}
        </ol>
      </section>

      <section className="set-card qq-card">
        <div className="svc-title">最近联系人（{status?.contacts?.length || 0}）</div>
        {!status?.contacts?.length ? (
          <div className="empty-tip">还没有联系人。收到第一条私聊后会出现在这里。</div>
        ) : (
          <div className="qq-contacts">
            {status.contacts.map((c) => (
              <div className="qq-contact" key={c.user_id}>
                <div>
                  <b>{c.user_id}</b>
                  <span>{c.persona_name || "未设置角色"}</span>
                </div>
                <div className="qq-contact-meta">
                  <span>{c.last_seen || "—"}</span>
                  <code>{c.session_id || "—"}</code>
                  {c.session_id && onOpenSession && (
                    <button className="msg-op" onClick={() => onOpenSession(c.session_id)}>打开会话</button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {msg && <div className="set-saved-tip">{msg}</div>}
    </div>
  );
}

export default function ChannelsPage({ embedded = false, onOpenSession }) {
  const [active, setActive] = React.useState(CHANNELS[0].key);
  const [personas, setPersonas] = React.useState([]);

  React.useEffect(() => {
    api.listPersonas()
      .then((p) => setPersonas(Array.isArray(p?.personas) ? p.personas : []))
      .catch((e) => silentWarn(e, "ChannelsPage"));
  }, []);

  const ch = CHANNELS.find((c) => c.key === active) || CHANNELS[0];

  return (
    <div className={embedded ? "page-embedded" : "page"}>
      {!embedded && (
        <div className="page-head">
          <h1>接入通道</h1>
          <p>让 AI 角色住进各个平台：每个会话独立角色与记忆，只走对话模式，不启用 Agent 工具。选择一个通道进行配置。</p>
        </div>
      )}

      <div className="channel-tabs">
        {CHANNELS.map((c) => (
          <button
            key={c.key}
            className={`channel-tab ${c.key === active ? "is-active" : ""}`}
            onClick={() => setActive(c.key)}
          >
            <b>{c.name}</b>
            <span>{c.badge}</span>
          </button>
        ))}
      </div>

      <div className="page-head channel-desc">
        <p>{ch.desc}</p>
      </div>

      {ch.kind === "drive"
        ? <DrivePanel key={ch.key} ch={ch} />
        : <ChannelPanel key={ch.key} ch={ch} personas={personas} onOpenSession={onOpenSession} />}
    </div>
  );
}
