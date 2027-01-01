import React from "react";
import { ThemeContext, DisplayContext } from "../App.jsx";
import * as api from "../api.js";
import { enqueueSpeak, invalidateVoiceConfig, playTestTone, enableVoiceInterrupt, disableVoiceInterrupt } from "../ttsUtil.js";
import { SkeletonCard, SkeletonList } from "./Skeleton.jsx";
import { confirmDialog } from "../dialog.js";
import { ACCENTS, getAccentId, setAccentId } from "../accent.js";
import { useRailView } from "../useRailView.js";
import { Icon } from "./icons.jsx";
import ChannelsPage from "./ChannelsPage.jsx";
import PermissionsPage from "./PermissionsPage.jsx";
import { AbilitiesPage } from "./AbilitiesPage.jsx";

import { silentWarn } from "../quiet.js";
import { onSoftRefresh } from "../softRefresh.js";

// ── 设置搜索：搜索词通过 Context 下发，Row / 大块按需过滤 ────────────
const SearchCtx = React.createContext("");
const TAB_INDEX = [
  { id: "model", label: "模型与网关", keys: "模型 api key 网关 思考 输出 token 预设 角色 备用 回退" },
  { id: "service", label: "外部服务", keys: "服务 外部 连接 webhook 工作流" },
  { id: "channels", label: "接入通道", keys: "QQ Telegram 通道 接入 平台 机器人" },
  { id: "persona", label: "角色预设与工具", keys: "角色 角色卡 角色预设 人格 系统提示词 工具 插件 提示词 自定义角色" },
  { id: "abilities", label: "工具与能力", keys: "能力 工具 工具库 能力包 工具测试 测试台 工具开关 权限 黑名单 域" },
  { id: "notice", label: "安全、权限与通知", keys: "通知 安全 权限 黑名单 审批 谨慎模式 零审批 提示音 朗读 语音" },
  { id: "look", label: "外观", keys: "外观 主题 密度 字号 字体 界面" },
  { id: "deps", label: "可选能力", keys: "可选能力 依赖 安装 组件 浏览器 语音转写 二维码 rar" },
  { id: "adv", label: "高级", keys: "高级 备份 更新 清理 流程 检查点 知识库 审计 工具链" },
];
function useBlockFilter(keys) {
  const q = React.useContext(SearchCtx);
  return !(q && !keys.toLowerCase().includes(q));
}

// ── 一键预设（新手懒人）──────────────────────────────
// 统一模型（v3.10.0）：DeepSeek 已把快速/专家/识图模式合并为统一的智能模式，
// V4.1 Flash 原生多模态——预设之间只差「思考档 / 输出上限 / 温度」，不再切换模型。
const PRESETS = [
  { id: "balanced", name: "均衡", desc: "高思考，全能平衡，日常推荐（原生视觉内含）", cfg: { model: "deepseek-flash", thinking: "high", max_tokens: 16384, custom_temperature: 1.0, custom_top_p: 1.0, json_output: false } },
  { id: "save", name: "省钱", desc: "低思考，token 最省（新价已下调 + KV 缓存更省）", cfg: { model: "deepseek-flash", thinking: "low", max_tokens: 8192, custom_temperature: 1.0, custom_top_p: 1.0 } },
  { id: "power", name: "性能", desc: "最大思考，最强推理输出", cfg: { model: "deepseek-flash", thinking: "max", max_tokens: 32768 } },
  { id: "creative", name: "创作", desc: "无思考 + 高温度，写作与创意", cfg: { model: "deepseek-flash", thinking: "none", max_tokens: 16384, custom_temperature: 1.3, custom_top_p: 0.95 } },
];

// ── 供应商预设（模型无关：一键切 OpenAI 兼容网关 / 本地 Ollama）──────
// 只填 base_url + 推荐 model（api_key 由用户自填）。点选即切网关。
const PROVIDER_PRESETS = [
  { id: "deepseek", name: "DeepSeek", base: "https://api.deepseek.com", model: "deepseek-flash", desc: "官方统一模型 V4.1 Flash · 深度优化" },
  { id: "opencode-go", name: "OpenCode Go", base: "https://opencode.ai/zen/go/v1", model: "deepseek-flash", desc: "OpenAI 兼容 · 填 OpenCode Go Key（模型可填网关文档所示 id，如 deepseek-flash / kimi-k3 / glm-5.3）" },
  { id: "openai", name: "OpenAI", base: "https://api.openai.com/v1", model: "gpt-4o", desc: "填自己的 sk-… Key" },
  { id: "ollama", name: "Ollama 本地", base: "http://localhost:11434/v1", model: "qwen2.5", desc: "本地免费离线 · 无需 Key" },
  { id: "kimi", name: "Kimi(月之暗面)", base: "https://api.moonshot.cn/v1", model: "moonshot-v1-8k", desc: "填 Kimi Key" },
  { id: "zhipu", name: "智谱", base: "https://open.bigmodel.cn/api/paas/v4", model: "glm-4-flash", desc: "填智谱 Key" },
  { id: "qwen", name: "通义千问", base: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus", desc: "填 DashScope Key" },
];

const THEMES = [
  { id: "auto", name: "跟随系统", desc: "自动适配系统浅色 / 深色", preview: ["var(--swatch-auto-a)", "var(--swatch-auto-b)", "var(--swatch-auto-c)"] },
  { id: "paperwhite", name: "纸白（办公）", desc: "白底黑字 · 蓝色点缀", preview: ["var(--swatch-paperwhite-a)", "var(--swatch-paperwhite-b)", "var(--swatch-paperwhite-c)"] },
  { id: "starfield", name: "星空黑", desc: "极黑冷底 · 亮青点缀", preview: ["var(--swatch-starfield-a)", "var(--swatch-starfield-b)", "var(--swatch-starfield-c)"] },
  { id: "deepsea", name: "深海蓝", desc: "深蓝底 · 亮湖蓝", preview: ["var(--swatch-deepsea-a)", "var(--swatch-deepsea-b)", "var(--swatch-deepsea-c)"] },
  { id: "arctic", name: "北极冰", desc: "冰白底 · 深海蓝文字", preview: ["var(--swatch-arctic-a)", "var(--swatch-arctic-b)", "var(--swatch-arctic-c)"] },
  { id: "ambernight", name: "琥珀夜", desc: "暖褐墨底 · 琥珀金光", preview: ["var(--swatch-ambernight-a)", "var(--swatch-ambernight-b)", "var(--swatch-ambernight-c)"] },
  { id: "celadon", name: "青瓷", desc: "雨过天青 · 浅绿克制", preview: ["var(--swatch-celadon-a)", "var(--swatch-celadon-b)", "var(--swatch-celadon-c)"] },
  { id: "xuanzhi", name: "宣纸", desc: "米纸底 · 朱砂印", preview: ["var(--swatch-xuanzhi-a)", "var(--swatch-xuanzhi-b)", "var(--swatch-xuanzhi-c)"] },
];

// ── 通用小组件 ──────────────────────────────────────
function Row({ label, desc, children }) {
  const q = React.useContext(SearchCtx);
  if (q && !`${label} ${desc || ""}`.toLowerCase().includes(q)) return null;
  return (
    <div className="set-row">
      <div className="set-info"><b>{label}</b>{desc && <span>{desc}</span>}</div>
      {children}
    </div>
  );
}
function Toggle({ on, onClick, label, desc }) {
  return (
    <Row label={label} desc={desc}>
      <button
        className={`toggle ${on ? "toggle-on" : ""}`}
        role="switch"
        aria-checked={!!on}
        aria-label={label}
        onClick={onClick}
      >
        <span className="toggle-knob" />
      </button>
    </Row>
  );
}
function SecretInput({ className = "set-select set-combo", ...props }) {
  const [show, setShow] = React.useState(false);
  return (
    <span className="secret-wrap">
      <input {...props} className={className} type={show ? "text" : "password"} />
      <button
        type="button"
        className="secret-eye"
        title={show ? "隐藏内容" : "显示内容"}
        aria-label={show ? "隐藏内容" : "显示内容"}
        aria-pressed={show}
        tabIndex={-1}
        onClick={() => setShow((v) => !v)}
      >
        <Icon name={show ? "eye-off" : "eye"} size={15} />
      </button>
    </span>
  );
}
function NumInput({ value, onChange, min, max, step, field }) {
  return (
    <input
      className="set-select set-num"
      type="number"
      min={min} max={max} step={step}
      data-settings-field={field || undefined}
      value={value ?? ""}
      onChange={(e) => {
        const v = Number(e.target.value);
        if (e.target.value !== "" && !Number.isNaN(v)) onChange(v);
      }}
    />
  );
}

// ── 配置方案（API Key + 网关 + 模型 组合一键切换）──────
function ProfilesBlock({ onTip }) {
  const [data, setData] = React.useState(null);
  const [err, setErr] = React.useState("");
  const [nameDraft, setNameDraft] = React.useState("");
  const load = () => { setErr(""); return api.getProfiles().then((d) => d && setData(d)).catch(() => setErr("配置方案加载失败（后端未连接）")); };
  React.useEffect(() => { load(); }, []);
  if (!data) {
    return (
      <div className="svc-group">
        <div className="svc-title">配置方案（API Key + 网关 + 模型 整套切换）</div>
        {err
          ? <div className="empty-tip is-err">{err}　<button className="msg-op" onClick={load}>重试</button></div>
          : <div className="empty-tip is-loading">正在加载配置方案…</div>}
      </div>
    );
  }
  const act = async (action, name) => {
    const d = await api.profileAction(action, name).catch(() => null);
    if (d && d.ok) {
      onTip(action === "apply" ? `已应用方案「${name}」` : action === "save" ? `已保存方案「${name}」` : `已删除方案「${name}」`);
      load();
    } else {
      onTip("" + ((d && d.error) || "操作失败"));
    }
    setTimeout(() => onTip(""), 2500);
  };
  return (
    <div className="svc-group">
      <div className="svc-title">配置方案（API Key + 网关 + 模型 整套切换）</div>
      {data.error && <div className="empty-tip is-err">{data.error}</div>}
      {(data.profiles || []).map((p) => (
        <Row key={p.name} label={p.name} desc={`${p.model || "默认模型"} @ ${p.base_url || "默认网关"}${p.has_key === false ? " · ⚠ 无 Key" : " · 含 Key"}${data.current === p.name ? " · 当前生效" : ""}`}>
          <div style={{ display: "flex", gap: 6 }}>
            {data.current !== p.name ? (
              <button className="confirm-btn confirm-primary" onClick={() => act("apply", p.name)}>应用</button>
            ) : <span className="set-badge">生效中</span>}
            <button className="msg-op" title="删除方案（不影响当前配置）" onClick={async () => { if (await confirmDialog(`删除方案「${p.name}」？`, { danger: true, okText: "删除" })) act("delete", p.name); }}>✕</button>
          </div>
        </Row>
      ))}
      {!data.profiles.length && <div className="empty-tip">还没有保存的方案：在下方填好 API Key/网关/模型后，起个名字点「保存当前」</div>}
      <div className="svc-actions">
        <input className="set-select set-combo" placeholder="方案名（如：官方 / 中转站A）" value={nameDraft} onChange={(e) => setNameDraft(e.target.value)} />
        <button className="confirm-btn confirm-primary" disabled={!nameDraft.trim()} onClick={async () => { await act("save", nameDraft.trim()); setNameDraft(""); }}>保存当前</button>
      </div>
      <div className="empty-tip" style={{ marginTop: 6 }}>提示：切换「供应商网关」或改动网关地址时，系统会按地址自动记住该网关的 Key，切回时无需重填；「方案」则用于整套（Key+网关+模型）命名保存。</div>
    </div>
  );
}


// ── 语音朗读设置（模式/语速/音量/音色/引擎/试听）──────
function VoiceSettingsBlock({ cfg, saveField, onTip }) {
  const [voices, setVoices] = React.useState(null);
  React.useEffect(() => { api.getTtsVoices().catch(() => null).then((d) => d && setVoices(d)); }, []);
  const vc = { auto_mode: "off", rate: 0, volume: 100, voice: "", ...(cfg?.voice_config || {}) };
  const setV = (patch) => {
    invalidateVoiceConfig();
    saveField({ voice_config: { ...vc, ...patch } });
  };
  const hasEdge = !!(voices?.edge || []).length;
  const hasPiper = !!(voices?.piper || []).length;
  const piperReady = (voices?.piper || []).some((v) => v.ready);
  const [piperBusy, setPiperBusy] = React.useState(false);
  return (
    <div className="svc-group">
      <div className="svc-title">语音朗读</div>
      <Row label="自动朗读" desc="逐句=生成中边出边读；整段=回复完成后读">
        <select className="set-select" value={vc.auto_mode} onChange={(e) => setV({ auto_mode: e.target.value })}>
          <option value="off">关闭（手动点 ）</option>
          <option value="sentence">自动 · 逐句跟读</option>
          <option value="full">自动 · 整段读完</option>
        </select>
      </Row>
      <Row label="合成引擎" desc="Piper=本地离线（安装见下方「可选能力」）；Edge=在线自然；SAPI=系统自带">
        <select className="set-select" value={vc.engine || "auto"} onChange={(e) => setV({ engine: e.target.value })}>
          <option value="auto">自动（Piper→Edge→系统）</option>
          <option value="piper">Piper（本地离线）</option>
          <option value="edge">Edge（在线）</option>
          <option value="sapi">系统 SAPI</option>
        </select>
      </Row>
      {hasPiper && (
        <Row label="Piper 模型" desc="本地离线神经语音，下载后断网可用（中文约 60MB）">
          <select className="set-select" value={vc.piper_voice || "zh_CN-chaowen-medium"} onChange={(e) => setV({ piper_voice: e.target.value })}>
            {(voices?.piper || []).map((v) => (
              <option key={v.id} value={v.id}>{v.name}</option>
            ))}
          </select>
          {!piperReady && (
            <button
              className="confirm-btn"
              style={{ marginLeft: 6 }}
              disabled={piperBusy}
              onClick={async () => {
                setPiperBusy(true);
                try {
                  const d = await api.downloadPiperVoice(vc.piper_voice || "zh_CN-chaowen-medium").catch(() => null);
                  onTip((d && d.ok ? "" : "") + (d?.message || "下载失败"));
                  setTimeout(() => { onTip(""); api.getTtsVoices().catch(() => null).then((x) => x && setVoices(x)); }, 3200);
                } catch (e) { onTip("下载失败：" + e.message); setTimeout(() => onTip(""), 3000); }
                setPiperBusy(false);
              }}
            >
              {piperBusy ? "下载中…" : "下载模型"}
            </button>
          )}
        </Row>
      )}
      {!hasPiper && (
        <div className="svc-note" style={{ fontSize: "var(--fs-xs)", color: "var(--text-3)", padding: "2px 0 10px" }}>
          想要完全本地离线的自然语音？到 <b>「可选能力 → Piper 本地语音」</b> 一键安装（自动装依赖并下载中文模型，之后断网也能朗读）。
        </div>
      )}
      <Row label="语速" desc="-10 慢 ~ 10 快，0 正常">
        <NumInput min={-10} max={10} value={vc.rate} onChange={(v) => setV({ rate: v })} />
      </Row>
      <Row label="朗读音量" desc="0~100（叠加系统音量）">
        <NumInput min={0} max={100} value={vc.volume} onChange={(v) => setV({ volume: v })} />
      </Row>
      <Row label="音色" desc={voices ? (hasEdge || hasPiper ? "Piper/Edge 更自然；SAPI 为本机" : "本机 SAPI 音色（安装 piper-tts/edge-tts 可获得更自然音色）") : "加载可用音色…"}>
        <select className="set-select" value={vc.voice} onChange={(e) => setV({ voice: e.target.value })}>
          <option value="">默认音色</option>
          {(voices?.piper || []).map((v) => <option key={"p_"+v.id} value={v.id}>{v.name}</option>)}
          {(voices?.edge || []).map((v) => <option key={"e_"+v.id} value={v.id}>{v.name}</option>)}
          {(voices?.sapi || []).filter((v) => /chinese|zh|hui|kang|yaoyao|kangkang/i.test(v.name)).slice(0, 12).map((v) => (
            <option key={"s_"+v.id} value={v.id}>{v.name}</option>
          ))}
          {(voices?.sapi || []).filter((v) => !/chinese|zh|hui|kang|yaoyao|kangkang/i.test(v.name)).slice(0, 6).map((v) => (
            <option key={"s2_"+v.id} value={v.id}>{v.name}</option>
          ))}
        </select>
      </Row>
      <Row label="说话即打断（朗读时）" desc="朗读时检测到您开口说话便立即停止（barge-in）。需授予麦克风权限，默认关闭">
        <button className="confirm-btn" onClick={async () => {
          const ok = await enableVoiceInterrupt();
          onTip(ok ? "已开启：朗读时您一说话即停（请勿对着风扇/音乐）" : "开启失败：未授予麦克风权限或设备不可用");
          setTimeout(() => onTip(""), 2500);
        }}>开启打断</button>
        <button className="confirm-btn" style={{ marginLeft: 6 }} onClick={() => { disableVoiceInterrupt(); onTip("已关闭说话即打断"); setTimeout(() => onTip(""), 2500); }}>关闭</button>
      </Row>
      <Row label="试听" desc="以当前设置朗读样例句（走服务端合成）">
        <button className="confirm-btn confirm-primary" onClick={() => {
          enqueueSpeak("你好，我是鲸语。这是当前语音设置的试听效果。", { ...vc }).catch(() => {});
          onTip("正在试听…");
          setTimeout(() => onTip(""), 2000);
        }}>试听</button>
      </Row>
      <Row label="测试出声" desc="浏览器直接播一声提示音，验证 声卡→扬声器 链路（不经过合成）。听不到它=输出设备问题，与鲸语无关">
        <button className="confirm-btn" onClick={() => {
          playTestTone().then(() => onTip("测试音已播放——听到「哔」了吗？")).catch(() => onTip("播放被拦截或无输出设备"));
          setTimeout(() => onTip(""), 2500);
        }}>测试出声</button>
      </Row>
    </div>
  );
}

// ── 外部服务（邮件/IM/Webhook/数据库/图片/接收端）──────
function ServicesTab({ cfg, onTip }) {
  const [svc, setSvc] = React.useState(null);
  const [err, setErr] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const load = React.useCallback(() => {
    setErr("");
    return api.getServices().then((d) => d && setSvc(d)).catch(() => setErr("外部服务加载失败（后端未连接）"));
  }, []);
  React.useEffect(() => { load(); }, [load]);
  if (!svc) {
    return err
      ? <div className="empty-tip is-err">{err}　<button className="msg-op" onClick={load}>重试</button></div>
      : <SkeletonList rows={4} />;
  }

  const field = (group, key) => (svc[group] || {})[key] || "";
  const setField = (group, key, val) =>
    setSvc((s) => ({ ...s, [group]: { ...(s[group] || {}), [key]: val } }));

  const save = async () => {
    if (saving) return; // 防重复提交
    setSaving(true);
    const r = await api.saveServices({
      webhooks: svc.webhooks || {},
      im: svc.im || {},
      db: svc.db || {},
      email: svc.email || {},
      agent_mail: svc.agent_mail || {},
      image: svc.image || {},
      inbound: svc.inbound || {},
      search: svc.search || {},
      tencent_drive: svc.tencent_drive || {},
    }).catch(() => null);
    if (r && r.ok) onTip("外部服务已保存（敏感字段加密存储）");
    setSaving(false);
  };

  // 注意：React 的 key 是保留属性，不会传给组件 props；这里用 name 作为字段名。
  const EmRow = ({ label, placeholder, group, name, desc, type }) => (
    <Row label={label} desc={desc}>
      <input
        className="set-select set-combo"
        type={type || "text"}
        placeholder={placeholder}
        value={field(group, name)}
        onChange={(e) => setField(group, name, e.target.value)}
      />
    </Row>
  );

  return (
    <div className="svc-wrap">
      <div className="svc-group">
        <div className="svc-title">邮件收发（SMTP 发送 + IMAP 读取）</div>
        <EmRow label="SMTP 服务器" placeholder="smtp.qq.com" group="email" name="smtp_host" />
        <EmRow label="SMTP 端口" placeholder="465 或 587" group="email" name="smtp_port" />
        <EmRow label="邮箱账号" placeholder="user@example.com" group="email" name="user" />
        <EmRow label="密码 / 授权码" placeholder="加密存储" group="email" name="password" type="password" />
        <EmRow label="发件人" placeholder="默认=账号" group="email" name="from" />
        <EmRow label="IMAP 服务器" placeholder="imap.qq.com" group="email" name="imap_host" desc="（兼容扁平键）" />
        <EmRow label="IMAP 端口" placeholder="993" group="email" name="imap_port" />
        <EmRow label="IMAP 账号" group="email" name="imap_user" />
        <EmRow label="IMAP 密码" type="password" group="email" name="imap_password" />
      </div>
      <div className="svc-group">
        <div className="svc-title">IM 通道（企业微信 / Telegram）</div>
        <EmRow label="企业微信机器人 Webhook" group="im" name="wecom_webhook" placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…" />
        <EmRow label="Telegram Bot Token" group="im" name="telegram_bot_token" type="password" />
        <EmRow label="Telegram Chat ID" group="im" name="telegram_chat_id" />
      </div>
      <div className="svc-group">
        <div className="svc-title">Webhook 推送（钉钉 / Server酱 / Slack / 通用）</div>
        <EmRow label="钉钉 URL" group="webhooks" name="dingtalk" placeholder="https://oapi.dingtalk.com/robot/send?access_token=…" />
        <EmRow label="Server酱 URL" group="webhooks" name="serverchan" placeholder="https://sctapi.ftqq.com/KEY.send" />
        <EmRow label="Slack URL" group="webhooks" name="slack" />
        <EmRow label="通用 URL（POST {title,text}）" group="webhooks" name="generic" />
      </div>
      <div className="svc-group">
        <div className="svc-title">数据库连接（只读查询，连接名 default）</div>
        {(["mysql", "postgres"]).map((kind) => {
          const conn = ((svc.db || {})[kind] || {}).default || {};
          const setConn = (key, val) => {
            const db = { ...(svc.db || {}), [kind]: { default: { ...conn, [key]: val } } };
            setSvc((s) => ({ ...s, db }));
          };
          return (
            <div key={kind}>
              <div className="svc-title" style={{ fontSize: "var(--fs-2xs)" }}>{kind === "mysql" ? "MySQL" : "PostgreSQL"}</div>
              <Row label="主机">
                <input className="set-select set-combo" placeholder="127.0.0.1" value={conn.host || ""} onChange={(e) => setConn("host", e.target.value)} />
              </Row>
              <Row label="端口">
                <NumInput min={1} max={65535} value={conn.port || (kind === "mysql" ? 3306 : 5432)} onChange={(v) => setConn("port", v)} />
              </Row>
              <Row label="用户">
                <input className="set-select set-combo" value={conn.user || ""} onChange={(e) => setConn("user", e.target.value)} />
              </Row>
              <Row label="密码">
                <input className="set-select set-combo" type="password" value={conn.password || ""} onChange={(e) => setConn("password", e.target.value)} />
              </Row>
              <Row label="数据库名">
                <input className="set-select set-combo" value={conn.database || ""} onChange={(e) => setConn("database", e.target.value)} />
              </Row>
            </div>
          );
        })}
      </div>
      <div className="svc-group">
        <div className="svc-title">图片生成（OpenAI 兼容 / MOSS）</div>
        <EmRow label="端点" group="image" name="base_url" placeholder="OpenAI 兼容端点；MOSS 填 https://api.mosi.cn/v1" />
        <EmRow label="API Key" group="image" name="api_key" type="password" />
        <EmRow label="模型" group="image" name="model" placeholder="gpt-image-1（MOSS 填 moss-image-base-1.0）" />
        <Toggle
          on={!!(svc.image || {}).vision_self_review}
          label="视觉自审"
          desc="生成图片后自动看图审阅（默认关控成本）"
          onClick={() => setField("image", "vision_self_review", !(svc.image || {}).vision_self_review)}
        />
      </div>
      <div className="svc-group">
        <div className="svc-title">远程接收端（Webhook 收任务）</div>
        <Row label="监听端口" desc="0=关闭（改后重启生效）">
          <NumInput min={0} max={65535} value={Number(field("inbound", "port")) || 0} onChange={(v) => setField("inbound", "port", v)} />
        </Row>
        <EmRow label="鉴权 Token" group="inbound" name="token" type="password" />
      </div>
      <div className="svc-group">
        <div className="svc-title">搜索源凭据</div>
        <EmRow
          label="微博 Cookie"
          group="search"
          name="weibo_cookie"
          type="password"
          placeholder="留空=不使用微博关键词搜索"
          desc="微博所有关键词搜索接口都要求登录态（免登录的只有热搜，已默认可用）。填入后可让 search_web 搜到微博正文。获取：Chrome/Edge 打开 m.weibo.cn 并登录 → F12 → Network → 刷新 → 任选请求 → 复制请求头里的 Cookie 值。通常几天到几周过期，过期后自动失效（不影响其它搜索源）。"
        />
        {field("search", "weibo_cookie") || svc.search?.has_weibo_cookie ? (
          <Row label="解除绑定" desc="明确移除已保存的微博 Cookie（清空输入框不会自动删除——避免误删）">
            <button
              className="confirm-btn"
              onClick={() => {
                // 置空输入框 + 打上清除意图位；保存时后端据此真正删除密文
                setSvc((s) => ({ ...s, search: { ...(s.search || {}), weibo_cookie: "", clear_weibo_cookie: true } }));
                onTip("已标记清除，点下方「保存外部服务」生效");
              }}
            >
              清除 Cookie
            </button>
          </Row>
        ) : null}
      </div>
      <div className="svc-group">
        <div className="svc-title">腾讯网盘（tdrive CLI / 腾讯网盘 Skill）</div>
        <Toggle
          on={!!(svc.tencent_drive || {}).enabled}
          label="启用腾讯网盘通道与 AI 工具 tencent_drive"
          desc="授权与登录在「接入通道 → 腾讯网盘」中发起；这里配置默认 Agent 名与默认云端目录"
          onClick={() => setField("tencent_drive", "enabled", !(svc.tencent_drive || {}).enabled)}
        />
        <EmRow label="授权 Agent 名称" group="tencent_drive" name="agent_name" placeholder="鲸语AI" desc="调用 tdrive CLI 时使用的当前 Agent 名称（已授权为「鲸语AI」）" />
        <EmRow label="tdrive 路径" group="tencent_drive" name="cli_path" placeholder="留空自动查找（%LOCALAPPDATA%\\Programs\\tdrive\\tdrive.exe）" desc={`当前检测：${(svc.tencent_drive || {}).cli_found ? ((svc.tencent_drive || {}).cli_exe || "已找到") : "未找到 tdrive"}`} />
        <EmRow label="默认云端目录" group="tencent_drive" name="default_remote_dir" placeholder="/ 或 /鲸语AI" desc="AI 上传未指定目标时默认放到这里（如 /鲸语AI/插件）" />
        <div className="pm-hint">
          当前授权状态：{(svc.tencent_drive || {}).connected ? ("已连接 " + ((svc.tencent_drive || {}).account || "")) : "尚未连接（请到「接入通道 → 腾讯网盘」发起授权）"}
        </div>
      </div>
      <div className="svc-group">
        <div className="svc-title">Agent Mail（CLI 邮件代理）</div>
        <Toggle on={!!(svc.agent_mail || {}).enabled} label="启用" onClick={() => setField("agent_mail", "enabled", !(svc.agent_mail || {}).enabled)} />
        <EmRow label="CLI 路径" group="agent_mail" name="cli" placeholder="agently-cli" />
      </div>
      <button className="confirm-btn confirm-primary" onClick={save} disabled={saving}>{saving ? "保存中…" : "保存外部服务"}</button>
    </div>
  );
}

// ── 高级参数 ────────────────────────────────────────
function AdvancedTab({ cfg, saveField, onReset, onGoPrompts, reloadConfig }) {
  return (
    <div className="svc-wrap">
      <div className="svc-group">
        <div className="svc-title">上下文管理（1M 窗口，自动压缩）</div>
        <Row label="压缩阈值 tokens" desc="超限触发压缩">
          <NumInput min={8000} max={900000} step={10000} value={cfg?.max_context_tokens} onChange={(v) => saveField({ max_context_tokens: v })} />
        </Row>
        <Row label="压缩阈值字符">
          <NumInput min={10000} value={cfg?.max_context_chars} onChange={(v) => saveField({ max_context_chars: v })} />
        </Row>
        <Row label="保留轮数" desc="压缩时最少保留的对话轮">
          <NumInput min={3} max={500} value={cfg?.min_kept_turns} onChange={(v) => saveField({ min_kept_turns: v })} />
        </Row>
      </div>
      <div className="svc-group">
        <div className="svc-title">运行参数</div>
        <Row label="请求超时（秒）" desc="0 = 不限">
          <NumInput min={0} max={86400} value={cfg?.timeout} onChange={(v) => saveField({ timeout: v })} />
        </Row>
        <Row label="工具轮数上限" desc="单条消息最多工具循环轮数；0 = 不限（默认）；填正数可限制轮数">
          <NumInput min={0} max={10000} value={cfg?.max_tool_rounds} onChange={(v) => saveField({ max_tool_rounds: v, max_tool_rounds_explicit: true })} />
        </Row>
      </div>
      <div className="svc-group">
        <div className="svc-title">指令库</div>
        <div className="svc-desc">
          指令已升级为独立栏目：可在侧栏「指令库」中增删改、分类管理、导入导出，输入框打 <code>/</code> 即可调用。
        </div>
        <div className="svc-actions">
          <button className="confirm-btn confirm-primary" onClick={() => onGoPrompts?.()}>在指令库中管理 →</button>
        </div>
      </div>
      <div className="svc-group">
        <div className="svc-title">流程编排（workflows.json）</div>
        <WorkflowsBlock />
      </div>
      <div className="svc-group">
        <div className="svc-title">任务检查点 / 知识库 / 审计</div>
        <CheckpointBlock />
        <KnowledgeBlock />
        <AuditBlock />
      </div>
      <div className="svc-group">
        <div className="svc-title">备份 / 更新 / 清理</div>
        <BackupBlock />
        <UpdateBlock />
        <CleanupBlock />
      </div>
      <div className="svc-group">
        <div className="svc-title">恢复默认</div>
        <button className="confirm-btn" style={{ color: "var(--danger-text)" }} onClick={onReset}>
          恢复全部默认配置（保留 API Key）
        </button>
      </div>
    </div>
  );
}

// ── C1 备份 ────────────────────────────────────────
function BackupBlock() {
  const [list, setList] = React.useState(null);
  const [tip, setTip] = React.useState("");
  const [scope, setScope] = React.useState("data");
  const [busy, setBusy] = React.useState("");
  const load = async () => {
    const d = await api.listBackups().catch(() => null);
    if (d) setList(d.backups || []);
  };
  React.useEffect(() => { load(); }, []);
  const create = async () => {
    setBusy("create");
    const d = await api.createBackup().catch(() => null);
    if (d && d.ok) {
      setTip("备份完成");
      setTimeout(() => setTip(""), 2000);
      load();
    }
    setBusy("");
  };
  const del = async (name) => {
    if (!(await confirmDialog(`删除备份 ${name}？`, { danger: true, okText: "删除" }))) return;
    const d = await api.deleteBackup(name).catch(() => null);
    if (d && d.ok) { load(); }
  };
  const restore = async (name) => {
    const label = scope === "all" ? "全部文件（含程序源码）" : "数据与配置";
    if (!(await confirmDialog(
      `从备份恢复「${name}」？\n恢复范围：${label}\n\n恢复前会自动再备份当前状态；恢复后需要重启 WhaleTalk。`,
      { danger: true, okText: "恢复" },
    ))) return;
    setBusy(name);
    try {
      const d = await api.restoreBackup(name, scope);
      if (d && d.ok) {
        setTip(`恢复完成：${d.restored} 个文件 · 恢复前备份 ${d.pre_backup || "已生成"} · 请重启 WhaleTalk`);
        load();
      } else {
        setTip(`恢复失败：${(d && (d.error || (d.errors || []).join("；"))) || "未知错误"}`);
      }
    } catch (e) {
      setTip(`恢复失败：${(e && e.message) || e}`);
    } finally {
      setBusy("");
    }
  };
  return (
    <div className="svc-actions" style={{ display: "block" }}>
      <div className="sched-line1">
        <b>项目备份</b>
        <span className="sched-action">{list ? list.length : 0} 个</span>
        <button className="confirm-btn" onClick={create} disabled={!!busy}>{busy === "create" ? "备份中…" : "＋ 立即备份"}</button>
      </div>
      <div className="sched-form" style={{ marginBottom: 6 }}>
        <span className="pm-cat">恢复范围</span>
        <select className="set-select" value={scope} onChange={(e) => setScope(e.target.value)}>
          <option value="data">数据与配置（推荐，不覆盖程序）</option>
          <option value="all">全部文件（含程序源码，需重启）</option>
        </select>
      </div>
      {(list || []).slice(0, 8).map((b) => (
        <div className="sched-text" key={b.name}>
          • {b.name}（{Math.round(b.size / 1024)} KB · {b.mtime}）
          <button className="msg-op" disabled={!!busy} onClick={() => restore(b.name)}>恢复</button>
          <button className="msg-op" disabled={!!busy} onClick={() => del(b.name)}>✕</button>
        </div>
      ))}
      {tip && <div className="px-tip">{tip}</div>}
    </div>
  );
}

// ── C2 更新检查 ────────────────────────────────────
function UpdateBlock() {
  const [info, setInfo] = React.useState(null);
  const [err, setErr] = React.useState("");
  const [job, setJob] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  const timer = React.useRef(null);
  const stopPoll = () => {
    if (timer.current) { clearInterval(timer.current); timer.current = null; }
  };
  React.useEffect(() => () => stopPoll(), []);
  const check = async () => {
    setErr("");
    const d = await api.getUpdateCheck().catch(() => null);
    if (d) setInfo(d);
    else setErr("更新检查失败（后端未连接）");
  };
  const poll = async () => {
    const st = await api.getUpdateStatus().catch(() => null);
    if (!st) return;
    setJob(st);
    if (st.state !== "running") {
      stopPoll();
      setBusy(false);
      if (st.state === "done") check();
    }
  };
  const startInstall = async () => {
    setErr(""); setBusy(true);
    const r = await api.installUpdate().catch((e) => ({ ok: false, error: e.message }));
    if (!r || !r.ok) {
      setBusy(false);
      setErr((r && r.error) || "启动自动更新失败");
      return;
    }
    poll();
    stopPoll();
    timer.current = setInterval(poll, 800);
  };
  React.useEffect(() => { check(); poll(); }, []);
  const au = info && info.auto_update;
  const pct = job && job.progress && job.progress.total > 0
    ? Math.min(100, Math.round((job.progress.done / job.progress.total) * 100)) : 0;
  const stageText = job && job.state === "running"
    ? ({ fetch_manifest: "获取更新清单…", verify_manifest: "校验更新清单签名…", preflight: "检查安装环境…",
         select_asset: "选择更新包…", downloading: `下载更新包 ${pct}%…`, backup: "备份当前版本…",
         install: "安装更新…", rollback: "安装失败，正在回滚…" }[job.stage] || "正在更新…")
    : "";
  return (
    <div className="svc-actions" style={{ display: "block" }}>
      <div className="sched-line1">
        <b>更新检查</b>
        <span className="sched-action">
          {info ? `当前 v${info.current} · ${info.has_update ? `新版 v${info.latest} 可用` : "已是最新"}` : err || "检查中…"}
        </span>
        <button className="msg-op" onClick={check}>检查</button>
        {info && info.has_update && au && au.supported && (
          <button className="msg-op" disabled={busy} onClick={startInstall}>
            {busy ? "更新中…" : "下载并安装"}
          </button>
        )}
      </div>
      {info && info.has_update && <div className="sched-text">{info.notes.slice(0, 200)}</div>}
      {info && info.has_update && au && !au.supported && au.reason && (
        <div className="sched-text">⚠ {au.reason}</div>
      )}
      {stageText && <div className="sched-text">{stageText}</div>}
      {job && job.state === "done" && job.result && (
        <div className="sched-text">{job.result.message || "更新已安装，请重启鲸语"}</div>
      )}
      {job && job.state === "error" && job.error && (
        <div className="sched-text">{job.error}{job.result && job.result.rolled_back ? "（已回滚到更新前版本）" : ""}</div>
      )}
      {err && (!info || err !== "") && <div className="sched-text">⚠ {err}</div>}
    </div>
  );
}

// ── C6 数据清理 ────────────────────────────────────
function CleanupBlock() {
  const [items, setItems] = React.useState([]);
  const [tip, setTip] = React.useState("");
  const doClean = async () => {
    if (!items.length) return;
    if (!(await confirmDialog(`确认清理以下数据（不可恢复）？\n${items.join("、")}`, { danger: true, okText: "清理" }))) return;
    const d = await api.cleanupItems(items).catch(() => null);
    if (d && d.ok) {
      setTip(`已清理：${d.removed.join("、")}`);
      setTimeout(() => setTip(""), 2000);
      setItems([]);
    }
  };
  const opts = {
    sessions: "历史会话",
    snapshot: "最近快照",
    stats: "用量统计",
    _archives: "上下文归档",
    logs: "日志",
    prompts: "提示词库",
    schedules: "定时任务",
  };
  return (
    <div className="svc-actions" style={{ display: "block" }}>
      <div className="sched-line1">
        <b>数据清理</b>
        <span className="sched-action">勾选后确认执行（不可恢复）</span>
      </div>
      <div className="sched-form">
        {Object.entries(opts).map(([k, v]) => (
          <button key={k} className={`sl-tag-chip ${items.includes(k) ? "sl-tag-chip-on" : ""}`}
            onClick={() => setItems(items.includes(k) ? items.filter((x) => x !== k) : [...items, k])}>
            {v}
          </button>
        ))}
      </div>
      <button className="confirm-btn" style={{ color: "var(--danger-text)" }} disabled={!items.length} onClick={doClean}>
        执行清理（{items.length} 项）
      </button>
      {tip && <div className="px-tip">{tip}</div>}
    </div>
  );
}

// ── B10 依赖状态（完整清单 + 能力市场 + 流式进度）────
const DEPS_ICONS = { playwright: "layout", piper: "volume", faster_whisper: "mic", pyzbar: "grid", rarfile: "package" };

function DepsBlock() {
  const showBlock = useBlockFilter("可选能力 依赖 安装 组件 浏览器 语音转写 二维码 rar 能力 进度");
  const [core, setCore] = React.useState([]);
  const [heavy, setHeavy] = React.useState([]);
  const [busyKey, setBusyKey] = React.useState("");
  const [logs, setLogs] = React.useState({});
  const [showCoreOk, setShowCoreOk] = React.useState(false);
  const [msg, setMsg] = React.useState("");
  const load = () => api.getDeps().catch(() => null).then((d) => { if (d) { setCore(d.core || []); setHeavy(d.heavy || []); } });
  React.useEffect(() => { load(); }, []);
  if (!showBlock) return null;

  // 流式安装：NDJSON 逐行实时进度
  const streamInstall = async (key, onEvent) => {
    const res = await fetch(`${api.getBase()}/v1/deps/install`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${api.getToken()}` },
      body: JSON.stringify({ key }),
    });
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, idx).trim();
        buf = buf.slice(idx + 1);
        if (line) {
          try { onEvent(JSON.parse(line)); } catch (e) { silentWarn(e, "SettingsPage"); }
        }
      }
    }
  };

  const install = async (key) => {
    setBusyKey(key);
    setLogs((l) => ({ ...l, [key]: [] }));
    setMsg("");
    try {
      await streamInstall(key, (ev) => {
        if (ev.type === "line") setLogs((l) => ({ ...l, [key]: [...(l[key] || []), ev.message] }));
        if (ev.type === "done") setMsg(ev.ok ? `${ev.label} 安装完成` : `${ev.label} 安装失败`);
        if (ev.type === "error") setMsg(`⚠ ${ev.message}`);
      });
    } catch (e) {
      setMsg("安装请求失败：" + String(e));
    }
    setBusyKey("");
    load();
  };

  const coreMissing = (core || []).filter((d) => !d.ok);
  const coreOkArr = (core || []).filter((d) => d.ok);
  const okCount = (heavy || []).filter((d) => d.ok).length;
  const total = (heavy || []).length;
  const allTotal = (core || []).length + total;
  const allOk = coreOkArr.length + okCount;
  const pct = allTotal ? Math.round((allOk / allTotal) * 100) : 0;

  const coreRow = (d) => {
    const busy = busyKey === d.key;
    const log = logs[d.key] || [];
    return (
      <div key={d.key} className={`deps-core-item ${busy ? "busy" : ""}`}>
        <div className="deps-core-row">
          <span className={`deps-core-dot ${d.ok ? "on" : ""}`} />
          <span className="deps-core-name">{d.label}</span>
          <span className="deps-core-status">{d.ok ? "✓ 已安装" : "未安装"}</span>
          {!d.ok && (
            <button className="msg-op" disabled={busy} onClick={() => install(d.key)}>
              {busy ? "安装中…" : "安装"}
            </button>
          )}
        </div>
        {busy && log.length > 0 && (
          <div className="deps-log">
            {log.slice(-8).map((l, i) => <div key={i}>{l}</div>)}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="deps-page">
      <div className="deps-head">
        <div className="deps-head-title">
          <h2>依赖与能力</h2>
          <p>除大型可选能力外，所有组件启动时自动安装；每项状态一目了然，安装进度实时可见。</p>
        </div>
        <div className="deps-stat">
          <b>{allOk}/{allTotal}</b>
          <span>已就绪</span>
          <div className="deps-progress"><i style={{ transform: `scaleX(${(pct || 0) / 100})` }} /></div>
        </div>
      </div>

      {/* 常规组件：全部启动时自动安装，缺失项 + 可展开的已安装 */}
      <div className="deps-sec">
        <div className="deps-sec-head">
          <h3>常规组件</h3>
          <span className="deps-sec-sub">{core.length} 项启动时自动安装 · 缺失自动补齐</span>
        </div>
        {coreMissing.length > 0 ? (
          <div className="deps-core-list">
            {coreMissing.map(coreRow)}
          </div>
        ) : (
          <div className="deps-core-all-ok">✓ 全部已安装（{coreOkArr.length} 项）</div>
        )}
        {coreOkArr.length > 0 && (
          <button className="deps-core-toggle" onClick={() => setShowCoreOk(!showCoreOk)}>
            {showCoreOk ? "▾ 收起已安装" : `▸ 已安装 ${coreOkArr.length} 项（点击展开）`}
          </button>
        )}
        {showCoreOk && <div className="deps-core-list deps-core-oklist">{coreOkArr.map(coreRow)}</div>}
      </div>

      {/* 可选能力：能力市场卡片 */}
      <div className="deps-sec">
        <div className="deps-sec-head">
          <h3>可选能力</h3>
          <span className="deps-sec-sub">{okCount}/{total} 已启用 · 按需安装</span>
        </div>
        <div className="deps-grid">
          {(heavy || []).map((d) => {
            const busy = busyKey === d.key;
            const log = logs[d.key] || [];
            return (
              <div key={d.key} className={`deps-card ${d.ok ? "deps-card-on" : ""}`}>
                <div className="deps-card-top">
                  <span className="deps-icon"><Icon name={DEPS_ICONS[d.key] || "puzzle"} size={16} /></span>
                  <span className={`deps-badge ${d.ok ? "deps-badge-on" : ""}`}>
                    {d.ok ? "✓ 已启用" : "未启用"}
                  </span>
                </div>
                <div className="deps-name">{d.label}</div>
                <div className="deps-desc">{d.desc}</div>
                {d.note && <div className="deps-note">{d.note}</div>}
                {busy && log.length > 0 && <div className="deps-log">{log.slice(-5).map((l, i) => <div key={i}>{l}</div>)}</div>}
                <div className="deps-card-foot">
                  {d.ok ? (
                    <button className="deps-btn deps-btn-done" disabled>已就绪</button>
                  ) : (
                    <button className="deps-btn deps-btn-install" disabled={busy} onClick={() => install(d.key)}>
                      {busy ? "安装中…" : "安装"}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {msg && <div className="px-tip">{msg}</div>}
    </div>
  );
}

// ── B1 流程管理 ────────────────────────────────────
function WorkflowsBlock() {
  const [wfs, setWfs] = React.useState(null);
  const [err, setErr] = React.useState("");
  const [tip, setTip] = React.useState("");
  const [name, setName] = React.useState("");
  const [steps, setSteps] = React.useState("");
  const load = React.useCallback(() => {
    setErr("");
    return api.getWorkflows().then((d) => d && setWfs(d.workflows || {})).catch(() => setErr("流程加载失败（后端未连接）"));
  }, []);
  React.useEffect(() => { load(); }, [load]);
  if (!wfs) {
    return err
      ? <div className="empty-tip is-err">{err}　<button className="msg-op" onClick={load}>重试</button></div>
      : <SkeletonList rows={3} />;
  }

  const save = async (data) => {
    const d = await api.saveWorkflows(data).catch(() => null);
    if (d && d.ok) setWfs(data);
    else { setTip("保存失败"); setTimeout(() => setTip(""), 2500); }
  };

  const add = () => {
    if (!name.trim() || !steps.trim()) return;
    const stepsArr = steps.split("\n").map((s) => s.trim()).filter(Boolean);
    save({ ...wfs, [name.trim()]: { steps: stepsArr } });
    setName("");
    setSteps("");
  };

  const run = async (n) => {
    try {
      await api.invokeTool("run_workflow", { name: n });
      setTip("已触发流程执行（后台运行）");
    } catch (e) {
      setTip("执行失败：" + (e && e.message ? e.message : ""));
    }
    setTimeout(() => setTip(""), 3000);
  };

  return (
    <div className="svc-actions" style={{ display: "block" }}>
      {Object.entries(wfs).map(([n, wf]) => (
        <div className="sched-item" key={n}>
          <div className="sched-line1">
            <b>{n}</b>
            <span className="sched-action">{wf.steps.length} 步</span>
            <button className="msg-op" onClick={() => run(n)}>▶ 运行</button>
            <button className="msg-op" onClick={() => save(Object.fromEntries(Object.entries(wfs).filter(([k]) => k !== n)))}>✕</button>
          </div>
          <div className="sched-text">{wf.steps.join(" → ").slice(0, 120)}</div>
        </div>
      ))}
      <div className="sched-form">
        <input className="set-select set-combo" placeholder="流程名" value={name} onChange={(e) => setName(e.target.value)} />
        <input className="set-select set-combo" placeholder="步骤（每行一步）" value={steps} onChange={(e) => setSteps(e.target.value)} />
        <button className="confirm-btn confirm-primary" onClick={add}>＋ 添加</button>
      </div>
      {tip && <div className="px-tip">{tip}</div>}
    </div>
  );
}

// ── B2 检查点 ──────────────────────────────────────
function CheckpointBlock() {
  const [cp, setCp] = React.useState(null);
  const [err, setErr] = React.useState("");
  const load = React.useCallback(() => {
    setErr("");
    return api.getCheckpoint().then((d) => d && setCp(d)).catch(() => setErr("检查点加载失败（后端未连接）"));
  }, []);
  React.useEffect(() => { load(); }, [load]);
  if (!cp) {
    return err
      ? <div className="empty-tip is-err">{err}　<button className="msg-op" onClick={load}>重试</button></div>
      : <SkeletonList rows={3} />;
  }
  const has = cp && (cp.name || cp.status || cp.pending);
  return (
    <div className="svc-actions" style={{ display: "block" }}>
      {has ? (
        <div className="sched-item">
          <div className="sched-line1"><b>{cp.name}</b></div>
          <div className="sched-text">状态：{cp.status || ""} · 进度：{String(cp.pending || []).length} 条待办 · {cp.saved_at || ""}</div>
          <button className="msg-op" onClick={async () => {
            const d = await api.saveCheckpoint().catch(() => null);
            if (d && d.ok) setCp({});
          }}>清除</button>
        </div>
      ) : (
        <div className="empty-tip">暂无任务检查点</div>
      )}
    </div>
  );
}

// ── B5 知识库 ──────────────────────────────────────
function KnowledgeBlock() {
  const [kb, setKb] = React.useState(null);
  const [err, setErr] = React.useState("");
  const load = React.useCallback(() => {
    setErr("");
    return api.getKnowledge().then((d) => d && setKb(d)).catch(() => setErr("知识库加载失败（后端未连接）"));
  }, []);
  React.useEffect(() => { load(); }, [load]);
  if (!kb) {
    return (
      <div className="svc-actions" style={{ display: "block" }}>
        {err
          ? <div className="empty-tip is-err">{err}　<button className="msg-op" onClick={load}>重试</button></div>
          : <div className="empty-tip is-loading">正在加载知识库…</div>}
      </div>
    );
  }
  return (
    <div className="svc-actions" style={{ display: "block" }}>
      <div className="sched-line1">
        <b>知识库</b>
        <span className="sched-action">{kb.indexed ? `已索引 ${kb.files.length} 文件` : "未索引"}</span>
      </div>
      {kb.files.slice(0, 5).map((f, i) => <div className="sched-text" key={i}>• {f}</div>)}
    </div>
  );
}

// ── 审计日志 ───────────────────────────────────────
function AuditBlock() {
  const [entries, setEntries] = React.useState([]);
  React.useEffect(() => {
    api.getAudit().catch(() => null).then((d) => d && setEntries(d.entries || []));
  }, []);
  return (
    <div className="svc-actions" style={{ display: "block" }}>
      <div className="sched-line1"><b>审计日志</b><span className="sched-action">{entries.length} 条</span></div>
      <div style={{ maxHeight: 160, overflow: "auto" }}>
        {entries.slice(-5).map((l, i) => <div className="sched-text" key={i}>• {l.slice(0, 120)}</div>)}
      </div>
    </div>
  );
}

// ── 设置页主组件 ────────────────────────────────────
export default function SettingsPage({ onGoPrompts, onGoPersona, onOpenSession, quietMode, onToggleQuiet, tab: tabProp, onTab, focusField, onFocusDone, abilitiesQuery = "", onAskTool }) {
  const { theme, setTheme } = React.useContext(ThemeContext);
  const { density, setDensity, fontSize, setFontSize } = React.useContext(DisplayContext);
  const [railView, setRailView] = useRailView();
  const [accent, setAccent] = React.useState(() => getAccentId());
  const [mode, setMode] = React.useState(() => {
    try {
      return localStorage.getItem("whaletalk.settingmode") || "simple";
    } catch {
      return "simple";
    }
  });
  const [tabState, setTabState] = React.useState("model");
  const tab = tabProp ?? tabState;
  const [recentTabs, setRecentTabs] = React.useState(() => {
    try {
      const raw = JSON.parse(localStorage.getItem("whaletalk.settings.recent") || "[]");
      return Array.isArray(raw) ? raw.filter((x) => typeof x === "string").slice(0, 4) : [];
    } catch { return []; }
  });
  const setTab = React.useCallback((next) => {
    setTabState(next);
    onTab?.(next);
    setRecentTabs((prev) => {
      const r = [next, ...prev.filter((x) => x !== next)].slice(0, 4);
      try { localStorage.setItem("whaletalk.settings.recent", JSON.stringify(r)); } catch { /* ignore */ }
      return r;
    });
  }, [onTab]);
  const [search, setSearch] = React.useState("");
  const searchRef = React.useRef(null);
  const q = search.trim().toLowerCase();
  const matchedOtherTabs = q ? TAB_INDEX.filter((t) => t.keys.toLowerCase().includes(q) && t.id !== tab) : [];
  const [cfg, setCfg] = React.useState(null);
  const [models, setModels] = React.useState([]);
  const [roles, setRoles] = React.useState([]);
  const [customModel, setCustomModel] = React.useState(false);
  const [tip, setTip] = React.useState("");
  const [modelDraft, setModelDraft] = React.useState(null);
  const [baseUrlDraft, setBaseUrlDraft] = React.useState(null);
  const [apiKeyDraft, setApiKeyDraft] = React.useState(null);
  const [loadErr, setLoadErr] = React.useState("");

  // 高级模式按「/」快速聚焦设置搜索（输入框内不拦截）
  React.useEffect(() => {
    if (mode !== "advanced") return undefined;
    const onKey = (e) => {
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
      const t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      e.preventDefault();
      searchRef.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mode]);

  // 外部深链（通知 → 权限等）必须直接落在高级模式的对应标签，
  // 不能被上次留下的「简单模式」挡在模型预设页。
  React.useEffect(() => {
    if (tabProp && tabProp !== "model") setMode("advanced");
  }, [tabProp]);

  React.useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const d = await api.getConfig().catch(() => null);
        const s = await api.getStatus().catch(() => null);
        const r = await api.getRoles().catch(() => null);
        const m = await api.getModels().catch(() => null);
        if (alive && d) {
          setCfg({ ...d, privacy_mode: s?.privacy ?? false });
          if (r?.roles) setRoles(r.roles);
          if (m?.models) setModels(m.models);
          setLoadErr("");
        } else {
          setLoadErr("配置加载失败：后端未连接，请启动「鲸语 WhaleTalk」(web_app.py) 后刷新");
        }
      } catch {
        if (alive) setLoadErr("配置加载失败：网络异常，请重试");
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // 应用内原生刷新：就地重拉配置/状态/模型/角色，不重载文档
  React.useEffect(() => onSoftRefresh(async () => {
    const [d, s, r, m] = await Promise.all([
      api.getConfig().catch(() => null),
      api.getStatus().catch(() => null),
      api.getRoles().catch(() => null),
      api.getModels().catch(() => null),
    ]);
    if (d) {
      setCfg((c) => ({ ...c, ...d, privacy_mode: s?.privacy ?? c?.privacy_mode ?? false }));
      if (r?.roles) setRoles(r.roles);
      if (m?.models) setModels(m.models);
      setLoadErr("");
    }
  }), []);

  // 来自「未配置 Key / 预算已用完」等深链：定位并聚焦目标输入框。
  // focusField 可为 api_key（模型与网关）或 monthly_budget（通知、安全与权限）；
  // 目标标签/模式可能随 tabProp 异步切换，故短暂重试查找（最多约 1 秒）。
  React.useEffect(() => {
    if (!focusField || !cfg) return undefined;
    const field = String(focusField).replace(/[^a-zA-Z0-9_]/g, "");
    if (!field) return undefined;
    let alive = true;
    let tries = 0;
    let timer = null;
    const tryFocus = () => {
      if (!alive) return;
      let el = null;
      try { el = document.querySelector(`[data-settings-field="${field}"]`); } catch (e) { silentWarn(e, "SettingsPage"); }
      if (el) {
        try {
          el.scrollIntoView({ block: "center", behavior: "smooth" });
          el.focus({ preventScroll: true });
          el.classList.add("set-focus-attn");
          setTimeout(() => {
            try { el.classList.remove("set-focus-attn"); } catch { /* 元素已卸载 */ }
          }, 1800);
        } catch (e) { silentWarn(e, "SettingsPage"); }
        onFocusDone?.();
        return;
      }
      tries += 1;
      if (tries < 12) timer = setTimeout(tryFocus, 80);
      else onFocusDone?.();
    };
    timer = setTimeout(tryFocus, 60);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [focusField, cfg, tab, mode, onFocusDone]);

  // 来自「可选能力提示条」的直达跳转：#deps → 高级模式 + 高级标签（可选能力面板）
  React.useEffect(() => {
    try {
      if (window.location.hash === "#deps") {
        setMode("advanced");
        setTab("adv");
        window.location.hash = "";
        setTimeout(() => {
          const el = document.querySelector(".svc-group");
          if (el) el.scrollIntoView({ behavior: window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
        }, 120);
      }
    } catch (e) { silentWarn(e, "SettingsPage"); }
  }, []);

  // 文本输入本地草稿：编辑不落盘，失焦/回车才保存（避免打字过程写半截模型名）
  const modelText = modelDraft ?? cfg?.model ?? "";
  const baseUrlText = baseUrlDraft ?? cfg?.base_url ?? "";
  // 第三方网关判定：非 DeepSeek 官方端点时，官方专属能力（thinking/
  // reasoning_effort//beta/FIM/strict）自动降级，界面给出说明。
  const isCustomGateway = !/^(https?:)\/\/api\.deepseek\.com(\/|$)/i.test(String(baseUrlText).trim());
  const commitModel = (v) => {
    const clean = String(v).trim();
    if (clean) {
      saveField({ model: clean });
      if (modelOptions.includes(clean)) setCustomModel(false);
    }
    setModelDraft(null);
  };
  const commitBaseUrl = (v) => {
    const clean = String(v).trim();
    if (clean) saveField({ base_url: clean });
    setBaseUrlDraft(null);
  };
  // 从"自定义模型名"切回预设下拉：选一预设即保存并退出自定义态
  const switchToPreset = (v) => {
    if (!v || v === "__custom__") return;
    saveField({ model: v });
    setCustomModel(false);
    setModelDraft(null);
  };
  // API Key：留空提交=不修改；与后端约定一致（密钥不回显，只显示脱敏提示）
  const commitApiKey = async (v) => {
    const clean = String(v).trim();
    setApiKeyDraft(null);
    if (!clean) return;
    const d = await saveField({ api_key: clean }, true);
    if (d && d.ok) {
      // 脱敏 hint：短密钥（≤7 位）整体打码，避免前后缀重叠泄露
      const hint = clean.length > 7 ? `${clean.slice(0, 3)}***${clean.slice(-4)}` : "******";
      setCfg((c) => ({ ...c, has_key: true, key_hint: hint }));
      setTip("API Key 已保存（加密存储）");
    } else {
      setTip("API Key 保存失败，请重试");
    }
    setTimeout(() => setTip(""), 2500);
  };

  const modelOptions = Array.isArray(cfg?.models) && cfg.models.length ? cfg.models : models.map((m) => m.name);
  const activeModelMeta = models.find((m) => m.name === cfg?.model);
  const currentRole = roles.find((r) => r.prompt === cfg?.system_prompt)?.name || (cfg?.system_prompt ? "自定义" : "通用角色");

  const saveField = async (patch, silent = false) => {
    setCfg((c) => ({ ...c, ...patch }));
    let d = null;
    try {
      d = await api.saveConfig(patch);
    } catch {
      d = null;
    }
    if (!(d && d.ok)) {
      // 失败绝不静默：否则用户以为设置已生效（乐观更新已改本地 cfg）
      setTip("保存失败，请检查后端连接后重试");
      setTimeout(() => setTip(""), 3000);
    } else if (!silent) {
      setTip("已保存");
      setTimeout(() => setTip(""), 1500);
    }
    return d;
  };

  const reloadConfig = React.useCallback(async () => {
    const d = await api.getConfig().catch(() => null);
    if (d) setCfg((c) => ({ ...c, ...d }));
  }, []);

  const applyPreset = async (preset) => {
    const d = await api.saveConfig(preset.cfg).catch(() => null);
    if (d && d.ok) {
      setCfg((c) => ({ ...c, ...preset.cfg }));
      setTip(`已应用预设「${preset.name}」`);
      setTimeout(() => setTip(""), 2000);
    } else {
      setTip("预设应用失败，请稍后重试");
      setTimeout(() => setTip(""), 3000);
    }
  };

  // 供应商切换：切 base_url + 推荐 model；后端会按网关地址自动回填已记住的 Key
  const applyProvider = async (prov) => {
    const d = await saveField({ base_url: prov.base, model: prov.model });
    setBaseUrlDraft(null); setModelDraft(null);
    if (d && d.restored_key) {
      setTip(`已切换网关「${prov.name}」并回填该网关之前保存的 API Key`);
    } else {
      setTip(`已切换网关「${prov.name}」（${prov.base}）——若需新 Key 请在下方 API Key 处填写${prov.id === "ollama" ? "（本地无需 Key）" : ""}。填一次后切回本网关会自动带回`);
    }
    setTimeout(() => setTip(""), 3500);
  };

  const resetAll = async () => {
    if (!(await confirmDialog("恢复全部默认配置？（API Key 会保留）", { danger: true, okText: "恢复" }))) return;
    const d = await api.resetConfig().catch(() => null);
    if (d && d.ok) {
      window.location.reload();
    }
  };

  if (!cfg)
    return (
      <div className="page">
        <div className="page-head">
          <h1>设置</h1>
          <p>正在加载配置…</p>
        </div>
        {loadErr && (
          <div className="set-load-error">
            <span>⚠ {loadErr}</span>
            <button className="msg-op" style={{ marginLeft: "auto" }} onClick={() => window.location.reload()}>重试</button>
          </div>
        )}
        <div className="skeleton-stack" style={{ maxWidth: 640 }}>
          <SkeletonCard lines={3} />
          <SkeletonCard lines={2} />
          <SkeletonCard lines={3} />
        </div>
      </div>
    );

  const TABS = [
    { id: "model", icon: "sliders", text: "模型与网关" },
    { id: "service", icon: "server", text: "外部服务" },
    { id: "channels", icon: "globe", text: "接入通道" },
    { id: "persona", icon: "brain", text: "角色预设与工具" },
    { id: "abilities", icon: "puzzle", text: "工具与能力" },
    { id: "notice", icon: "shield", text: "安全、权限与通知" },
    { id: "look", icon: "palette", text: "外观" },
    { id: "deps", icon: "package", text: "可选能力" },
    { id: "adv", icon: "settings", text: "高级" },
  ];
  // 高级模式分类按用途分组展示（减少平铺噪音）；角色预设 / 安全权限在简单模式也有直达入口
  const TAB_GROUPS = [
    { label: "模型与连接", ids: ["model", "service"] },
    { label: "内容与渠道", ids: ["channels"] },
    { label: "角色与工具", ids: ["persona", "abilities"] },
    { label: "安全与隐私", ids: ["notice"] },
    { label: "外观与系统", ids: ["look", "deps", "adv"] },
  ];
  const TAB_BY_ID = Object.fromEntries(TABS.map((t) => [t.id, t]));
  // 从搜索提示「前往某分类」跳转时清空搜索词：否则旧关键词会继续过滤目标分类，看起来像空白页
  const openTab = (id) => {
    setMode("advanced");
    setSearch("");
    try { localStorage.setItem("whaletalk.settingmode", "advanced"); } catch (e) { silentWarn(e, "SettingsPage"); }
    setTab(id);
  };
  const searchBar = (
    <div className="set-searchbar">
      <input
        ref={searchRef}
        className="set-select set-combo"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        placeholder="搜索设置（如：角色、权限、谨慎模式、语音、备份…）"
      />
      {search && <button className="msg-op" aria-label="清空搜索" title="清空搜索" onClick={() => setSearch("")}>✕</button>}
    </div>
  );
  const simpleMatchedTabs = q ? TAB_INDEX.filter((t) => t.keys.toLowerCase().includes(q)) : [];
  const simpleSearchHint = q ? (
    simpleMatchedTabs.length > 0 ? (
      <div className="set-search-hint">
        相关设置位于：
        {simpleMatchedTabs.map((t) => (
          <button key={t.id} className="msg-op" style={{ marginLeft: 8 }} onClick={() => openTab(t.id)}>前往 {t.label}</button>
        ))}
      </div>
    ) : (
      <div className="set-search-hint">没有匹配的设置项，换个关键词试试</div>
    )
  ) : null;

  return (
    <div className="page">
      <div className="page-head">
        <h1>设置</h1>
        <p>简单模式一键预设 · 高级模式全参数自定义（角色预设与安全权限在两种模式都可直达）</p>
      </div>
      <div className="set-modebar">
        <button className={`ab-tab ${mode === "simple" ? "ab-tab-on" : ""}`} onClick={() => { setMode("simple"); try { localStorage.setItem("whaletalk.settingmode", "simple"); } catch (e) { silentWarn(e, "SettingsPage"); } }}>
          简单模式
        </button>
        <button className={`ab-tab ${mode === "advanced" ? "ab-tab-on" : ""}`} onClick={() => { setMode("advanced"); try { localStorage.setItem("whaletalk.settingmode", "advanced"); } catch (e) { silentWarn(e, "SettingsPage"); } }}>
          高级模式
        </button>
      </div>

      {mode === "simple" ? (
        <div className="svc-wrap">
          {searchBar}
          {simpleSearchHint}
          {recentTabs.length > 0 && (
            <>
              <div className="svc-title">最近使用</div>
              <div className="set-quick-grid">
                {recentTabs.map((id) => {
                  const t = TAB_INDEX.find((x) => x.id === id);
                  if (!t) return null;
                  return (
                    <button key={id} className="preset-card" onClick={() => openTab(id)}>
                      <b>{t.label}</b><span>直接进入该分类</span>
                    </button>
                  );
                })}
              </div>
            </>
          )}
          <div className="svc-title">常用设置直达</div>
          <div className="set-card">
            <div className="svc-title" style={{ fontSize: "var(--fs-xs)", opacity: .7, marginBottom: 8 }}>高频入口（点开自动切到高级模式对应分类）</div>
            <div className="set-quick-grid">
              <button className="preset-card" onClick={() => openTab("persona")}>
                <b>角色预设与工具</b>
                <span>系统提示词角色（专业作词人等）、工具开关</span>
              </button>
              <button className="preset-card" onClick={() => openTab("abilities")}>
                <b>工具与能力</b>
                <span>工具库、能力包、工具测试台</span>
              </button>
              <button className="preset-card" onClick={() => openTab("notice")}>
                <b>安全与权限</b>
                <span>谨慎模式（高危操作先问你）、黑名单、语音与通知</span>
              </button>
              <button className="preset-card" onClick={() => openTab("look")}>
                <b>外观与主题</b>
                <span>主题、消息密度、字号</span>
              </button>
              <button className="preset-card" onClick={() => openTab("deps")}>
                <b>可选能力</b>
                <span>Piper 本地语音、语音转写等按需安装</span>
              </button>
              <button className="preset-card" onClick={() => openTab("adv")}>
                <b>备份与高级</b>
                <span>备份恢复、更新、清理与检查点</span>
              </button>
              <button className="preset-card" onClick={() => onGoPersona?.()}>
                <b>角色卡（小鲸 / 阿岚…）</b>
                <span>去「创作 → 角色卡」管理；仅对话模式生效</span>
              </button>
            </div>
          </div>
          <div className="svc-title">一键预设（按场景直接选）</div>
          <div className="preset-grid">
            {PRESETS.map((p) => (
              <button key={p.id} className="preset-card" onClick={() => applyPreset(p)}>
                <b>{p.name}</b>
                <span>{p.desc}</span>
              </button>
            ))}
          </div>
          <ProfilesBlock onTip={setTip} />
          <div className="svc-title" style={{ marginTop: 16 }}>核心设置</div>
          <div className="set-card">
            <div className="svc-title" style={{ fontSize: "var(--fs-xs)", opacity: .7, marginBottom: 4 }}>供应商网关（模型无关 · 一键切换）</div>
            <div className="preset-grid" style={{ marginBottom: 6 }}>
              {PROVIDER_PRESETS.map((p) => (
                <button key={p.id} className="preset-card" style={{ fontSize: "var(--fs-2xs)" }} title={`${p.base} · 推荐模型 ${p.model}`} onClick={() => applyProvider(p)}>
                  <b>{p.name}</b>
                  <span>{p.desc} · {p.model}</span>
                </button>
              ))}
            </div>
            <Row label="模型" desc="官方多模型 + 任意 OpenAI 兼容">
              {customModel || !modelOptions.includes(cfg.model) ? (
                <div style={{ display: "flex", gap: 6, width: "100%", maxWidth: 380 }}>
                  <input className="set-select set-combo" style={{ flex: 1 }} value={modelText} placeholder="输入任意模型名" onChange={(e) => setModelDraft(e.target.value)} onBlur={(e) => commitModel(e.target.value)} onKeyDown={(e) => e.key === "Enter" && e.target.blur()} />
                  <select className="set-select" style={{ width: "auto" }} value="__custom__" title="回到预设模型下拉" onChange={(e) => switchToPreset(e.target.value)}>
                    <option value="__custom__" disabled>⇄ 预设</option>
                    {modelOptions.map((m) => <option key={"p" + m} value={m}>{m}</option>)}
                  </select>
                </div>
              ) : (
                <select className="set-select" value={modelOptions.includes(cfg.model) ? cfg.model : "__custom__"} onChange={(e) => {
                  if (e.target.value === "__custom__") setCustomModel(true);
                  else saveField({ model: e.target.value });
                }}>
                  {modelOptions.map((m) => <option key={m} value={m}>{m}</option>)}
                  <option value="__custom__">自定义模型名…</option>
                </select>
              )}
            </Row>
            <Row label="思考档位" desc="auto 按任务复杂度智能路由">
              <select className="set-select" value={cfg.thinking || ""} onChange={(e) => saveField({ thinking: e.target.value })}>
                {(Array.isArray(cfg.thinking_modes) ? cfg.thinking_modes : []).map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </Row>
            <Row label="API 网关" desc="OpenAI 兼容 base_url">
              <input className="set-select set-combo" value={baseUrlText} placeholder="https://api.deepseek.com" onChange={(e) => setBaseUrlDraft(e.target.value)} onBlur={(e) => commitBaseUrl(e.target.value)} />
            </Row>
            <Row label="API Key" desc={cfg.has_key ? `已配置 ${cfg.key_hint || ""}（加密存储）· 输入新 Key 可覆盖` : "⚠ 未配置，粘贴后回车或失焦保存"}>
              <SecretInput className="set-select set-combo" placeholder="sk-…" data-settings-field="api_key" value={apiKeyDraft ?? ""} onChange={(e) => setApiKeyDraft(e.target.value)} onBlur={(e) => commitApiKey(e.target.value)} onKeyDown={(e) => e.key === "Enter" && e.target.blur()} />
            </Row>
            <Row label="输出上限" desc={`模型最大 ${activeModelMeta?.max_output_tokens || 393216}`}>
              <NumInput min={1024} max={393216} step={1024} value={cfg.max_tokens} onChange={(v) => saveField({ max_tokens: v })} />
            </Row>
          </div>
        </div>
      ) : (
        <>
          {searchBar}
          {q && (
            matchedOtherTabs.length > 0 ? (
              <div className="set-search-hint">
                相关设置位于：
                {matchedOtherTabs.map((t) => (
                  <button key={t.id} className="msg-op" style={{ marginLeft: 8 }} onClick={() => openTab(t.id)}>前往 {t.label}</button>
                ))}
              </div>
            ) : (
              <div className="set-search-hint">没有匹配的设置项，换个关键词试试</div>
            )
          )}
          <div className="set-layout">
            <div className="set-nav" role="tablist" aria-label="设置分类">
              {TAB_GROUPS.map((g) => (
                <div className="set-nav-group" key={g.label}>
                  <div className="set-nav-group-title">{g.label}</div>
                  {g.ids.map((id) => {
                    const t = TAB_BY_ID[id];
                    if (!t) return null;
                    return (
                      <button key={t.id} role="tab" aria-selected={tab === t.id} className={`set-nav-item ${tab === t.id ? "set-nav-item-on" : ""}`} onClick={() => setTab(t.id)}>
                        <span className="set-nav-icon" aria-hidden="true"><Icon name={t.icon} size={16} /></span>
                        <span>{t.text}</span>
                      </button>
                    );
                  })}
                </div>
              ))}
            </div>
            <div className="set-content">
              <SearchCtx.Provider value={q}>
            {tab === "model" && (
              <div className="set-card">
              <>
                <ProfilesBlock onTip={setTip} />
                <Row label="API Key" desc={cfg.has_key ? `已配置 ${cfg.key_hint || ""}（加密存储于 config.json）· 输入新 Key 可覆盖` : "⚠ 未配置，粘贴后回车或失焦保存"}>
                  <SecretInput className="set-select set-combo" placeholder="sk-…" data-settings-field="api_key" value={apiKeyDraft ?? ""} onChange={(e) => setApiKeyDraft(e.target.value)} onBlur={(e) => commitApiKey(e.target.value)} onKeyDown={(e) => e.key === "Enter" && e.target.blur()} />
                </Row>
                <Row label="API 网关地址" desc="支持任意 OpenAI 兼容网关（OpenCode Go / OpenAI / Kimi / 中转站…）">
                  <input className="set-select set-combo" value={baseUrlText} placeholder="https://api.deepseek.com" onChange={(e) => setBaseUrlDraft(e.target.value)} onBlur={(e) => commitBaseUrl(e.target.value)} />
                </Row>
                {isCustomGateway && (
                  <div className="set-compat-note">
                    第三方网关模式：已自动关闭官方专属能力（thinking 思考档改用采样参数、
                    不追加 /beta、关闭 strict 工具模式、FIM 代码补全不可用）。接口需兼容
                    OpenAI <code>/chat/completions</code>（含流式与工具调用）。
                  </div>
                )}
                <div className="svc-title" style={{ marginTop: 10 }}>备用网关（可选）</div>
                <Toggle
                  on={!!cfg.fallback_enabled}
                  label="主网关失败时自动切换"
                  desc="仅重试模型请求，不会重跑已执行的工具；默认关闭"
                  onClick={() => saveField({ fallback_enabled: !cfg.fallback_enabled })}
                />
                <Row label="备用 Base URL" desc="OpenAI 兼容网关地址">
                  <input className="set-select set-combo" defaultValue={cfg.fallback_base_url || ""} placeholder="https://api.example.com/v1" onBlur={(e) => saveField({ fallback_base_url: e.target.value.trim() })} />
                </Row>
                <Row label="备用 API Key" desc={cfg.has_fallback_key ? `已配置 ${cfg.fallback_key_hint || ""}（加密存储）` : "未配置则不会启用备用网关"}>
                  <input className="set-select set-combo" type="password" defaultValue="" placeholder={cfg.has_fallback_key ? "输入新 Key 可覆盖" : "sk-…"} onBlur={(e) => { if (e.target.value.trim()) saveField({ fallback_api_key: e.target.value.trim() }); }} />
                </Row>
                <Row label="备用模型" desc="该网关支持的模型 id，例如 gpt-4o / qwen-plus">
                  <input className="set-select set-combo" defaultValue={cfg.fallback_model || ""} placeholder="gpt-4o" onBlur={(e) => saveField({ fallback_model: e.target.value.trim() })} />
                </Row>
                <Row label="模型" desc={activeModelMeta ? `${activeModelMeta.label} · 上下文 ${(activeModelMeta.max_context_tokens / 1000000).toFixed(1)}M · 输出 ${(activeModelMeta.max_output_tokens / 1024).toFixed(0)}K` : "可输入任意兼容模型"}>
                  {customModel || !modelOptions.includes(cfg.model) ? (
                    <div style={{ display: "flex", gap: 6, width: "100%", maxWidth: 420 }}>
                      <input className="set-select set-combo" style={{ flex: 1 }} value={modelText} placeholder="输入任意模型名" onChange={(e) => setModelDraft(e.target.value)} onBlur={(e) => commitModel(e.target.value)} onKeyDown={(e) => e.key === "Enter" && e.target.blur()} />
                      <select className="set-select" style={{ width: "auto" }} value="__custom__" title="回到预设模型下拉" onChange={(e) => switchToPreset(e.target.value)}>
                        <option value="__custom__" disabled>⇄ 预设</option>
                        {modelOptions.map((m) => <option key={"p" + m} value={m}>{m}</option>)}
                      </select>
                    </div>
                  ) : (
                    <select className="set-select" value={modelOptions.includes(cfg.model) ? cfg.model : "__custom__"} onChange={(e) => {
                      if (e.target.value === "__custom__") setCustomModel(true);
                      else saveField({ model: e.target.value });
                    }}>
                      {modelOptions.map((m) => <option key={m} value={m}>{m}</option>)}
                      <option value="__custom__">自定义模型名…</option>
                    </select>
                  )}
                </Row>
                <Row label="思考档位" desc="auto 智能路由（按长度/复杂度评分）">
                  <select className="set-select" value={cfg.thinking || ""} onChange={(e) => saveField({ thinking: e.target.value })}>
                    {(Array.isArray(cfg.thinking_modes) ? cfg.thinking_modes : []).map((t) => <option key={t} value={t}>{t}</option>)}
                  </select>
                </Row>
                <Row label="场景" desc="通用/编程/Agent/自定义">
                  <select className="set-select" value={cfg.scenario || ""} onChange={(e) => saveField({ scenario: e.target.value })}>
                    {(Array.isArray(cfg.scenarios) ? cfg.scenarios : []).map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                </Row>
                <Row label="输出上限（max_tokens）" desc={`手填 1024 - ${(activeModelMeta?.max_output_tokens || 393216).toLocaleString()}`}>
                  <NumInput min={1024} max={393216} step={1024} value={cfg.max_tokens} onChange={(v) => saveField({ max_tokens: v })} />
                </Row>
                <Row label="温度" desc="0-2，仅无思考档生效">
                  <NumInput min={0} max={2} step={0.1} value={cfg.custom_temperature ?? cfg.temperature ?? 1.0} onChange={(v) => saveField({ custom_temperature: v })} />
                </Row>
                <Row label="Top-P" desc="0-1 核采样">
                  <NumInput min={0} max={1} step={0.05} value={cfg.custom_top_p ?? cfg.top_p ?? 1.0} onChange={(v) => saveField({ custom_top_p: v })} />
                </Row>
                <Row label="Seed" desc="固定随机种子，0=随机">
                  <NumInput min={0} value={cfg.seed ?? 0} onChange={(v) => saveField({ seed: v })} />
                </Row>
                <Row label="停止序列（stop）" desc="遇到即停，逗号分隔 ≤16 个">
                  {/* value 防御：onChange 暂存字符串、onBlur 才解析为数组；避免字符串被 .join 崩溃 */}
                  <input className="set-select set-combo" value={Array.isArray(cfg.stop) ? cfg.stop.join(",") : String(cfg.stop ?? "")} placeholder="如：再见,``` 结束（留空不设置）"
                    onChange={(e) => setCfg((c) => ({ ...c, stop: e.target.value }))}
                    onBlur={(e) => saveField({ stop: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} />
                </Row>
                <Row label="工具选择（tool_choice）" desc="任务模式生效">
                  <select className="set-select" value={cfg.tool_choice || "auto"} onChange={(e) => saveField({ tool_choice: e.target.value })}>
                    <option value="auto">auto（智能）</option>
                    <option value="none">none（不调工具）</option>
                    <option value="required">required（必调）</option>
                  </select>
                </Row>
                <Toggle on={!!cfg.logprobs} label="输出对数概率（logprobs）" desc="返回每个 token 概率" onClick={() => saveField({ logprobs: !cfg.logprobs })} />
                <Toggle on={!!cfg.json_output} label="JSON 输出" desc="response_format，失败自动重试" onClick={() => saveField({ json_output: !cfg.json_output })} />
                <Toggle on={!!cfg.beta_api} label="Beta API（/beta）" desc="前缀续写 + FIM 补全" onClick={() => saveField({ beta_api: !cfg.beta_api })} />
                <Toggle on={!!cfg.strict_tools} label="strict 工具模式" desc="严格遵循 JSON Schema（自动启用 Beta）" onClick={() => saveField({ strict_tools: !cfg.strict_tools })} />
              </>
              </div>
            )}
            {tab === "service" && <ServicesTab cfg={cfg} onTip={setTip} />}
            {tab === "channels" && <ChannelsPage embedded onOpenSession={onOpenSession} />}
            {tab === "persona" && (
              <div className="set-card">
              <>
                <Row label="角色预设（系统提示词）" desc="切换即换全局系统提示词（影响前缀缓存），任务模式也生效；角色卡（小鲸/阿岚/专业作词人等）仅对话模式生效，在「创作 → 角色卡」">
                  <select className="set-select" value={currentRole} onChange={(e) => {
                    const r = roles.find((x) => x.name === e.target.value);
                    if (r) saveField({ system_prompt: r.prompt });
                  }}>
                    {roles.map((r) => <option key={r.name} value={r.name}>{r.name}</option>)}
                    {cfg.system_prompt && !roles.some((r) => r.prompt === cfg.system_prompt) && <option value="自定义">自定义</option>}
                  </select>
                </Row>
                <Row label="角色卡（仅对话模式）" desc="小鲸 / 阿岚 / 星野 / 专业作词人 —— 按会话绑定，带开场白与角色记忆">
                  <button className="msg-op" onClick={() => onGoPersona?.()}>去「创作 → 角色卡」管理 →</button>
                </Row>
                <div className="svc-group" style={{ marginTop: 8 }}>
                  <div className="svc-title">自定义角色预设</div>
                  {roles.filter((r) => !["通用角色", "智能体", "翻译官", "代码评审专家", "面试官", "写作润色师", "专业作词人", "心理咨询伙伴", "周报助手"].includes(r.name)).map((r) => (
                    <div className="svc-prompt-row" key={roles.indexOf(r)}>
                      <input className="set-select set-combo" value={r.name} placeholder="角色名" onChange={(e) => setRoles(roles.map((x, j) => (j === roles.indexOf(r) ? { ...x, name: e.target.value } : x)))} />
                      <input className="set-select set-combo" value={r.prompt} placeholder="提示词" onChange={(e) => setRoles(roles.map((x, j) => (j === roles.indexOf(r) ? { ...x, prompt: e.target.value } : x)))} />
                      <button className="msg-op" onClick={async () => {
                        const next = roles.filter((_, j) => j !== roles.indexOf(r));
                        setRoles(next);
                        await api.saveRoles(next).catch(() => null);
                      }}>✕</button>
                    </div>
                  ))}
                  <div className="svc-actions">
                    <button className="confirm-btn" onClick={() => setRoles([...roles, { name: "新角色预设", prompt: "", thinking: "high", desc: "", category: "我的" }])}>
                      ＋ 新增角色预设
                    </button>
                    <button className="confirm-btn confirm-primary" onClick={async () => {
                      const clean = roles.filter((r) => !["通用角色", "智能体", "翻译官", "代码评审专家", "面试官", "写作润色师", "专业作词人", "心理咨询伙伴", "周报助手"].includes(r.name));
                      const d = await api.saveRoles(clean).catch(() => null);
                      if (d && d.ok) setTip("角色预设已保存");
                    }}>
                      保存角色预设
                    </button>
                  </div>
                </div>
                <Toggle on={!!cfg.tools_enabled} label="工具开关" desc="向模型暴露工具定义" onClick={() => saveField({ tools_enabled: !cfg.tools_enabled })} />
                <Toggle on={!cfg.browser_headless} label="浏览器可见" desc="AI 操作浏览器弹真实窗口" onClick={() => saveField({ browser_headless: !cfg.browser_headless })} />
                <Row label="工具库与权限" desc="工具库、能力包与黑名单管理">
                  <button className="msg-op" onClick={() => openTab("abilities")}>打开工具与能力 →</button>
                </Row>
              </>
              </div>
            )}
            {tab === "abilities" && (
              <AbilitiesPage
                embedded
                initialQuery={abilitiesQuery}
                onAskTool={onAskTool}
                onGoSecurity={() => setTab("notice")}
              />
            )}
            {tab === "notice" && (
              <div className="set-card">
              <>
                <Toggle on={cfg.notify_on_done !== false} label="完成通知" desc="回复完成发桌面通知（浏览器在后台也收到）" onClick={() => saveField({ notify_on_done: cfg.notify_on_done === false })} />
                <Toggle on={cfg.completion_sound !== false} label="完成提示音" desc="回复完成播放系统提示音（浏览器关闭也能听到）" onClick={() => saveField({ completion_sound: cfg.completion_sound === false })} />
                <Toggle on={!!cfg.silent_start} label="静默启动" desc="启动后不进浏览器，托盘常驻（托盘「打开界面」进入）" onClick={() => saveField({ silent_start: !cfg.silent_start })} />
                <Toggle on={cfg.peak_warning !== false} label="高峰提示" desc="每天首次发送提示高峰价" onClick={() => saveField({ peak_warning: cfg.peak_warning === false })} />
                <Toggle on={cfg.autostart !== false} label="开机自启" desc="注册 HKCU Run 开机自动启动（无窗口静默进入托盘）" onClick={() => saveField({ autostart: cfg.autostart === false })} />
                <Toggle on={cfg.privacy_mode !== false} label="隐私模式" desc="不写快照/会话/记忆/统计" onClick={() => saveField({ privacy_mode: cfg.privacy_mode === false })} />
                <VoiceSettingsBlock cfg={cfg} saveField={saveField} onTip={setTip} />
                <Row label="本月预算（元）" desc="0=不限">
                  <NumInput min={0} max={10000} step={50} field="monthly_budget" value={cfg.monthly_budget || 0} onChange={(v) => saveField({ monthly_budget: v })} />
                </Row>
                <Toggle on={!!cfg.block_on_budget} label="达预算阻止发送" desc="超过预算后拦截发送" onClick={() => saveField({ block_on_budget: !cfg.block_on_budget })} />
                <div className="svc-title" style={{ marginTop: 18 }}>权限、黑名单与谨慎模式</div>
                <PermissionsPage embedded />
              </>
              </div>
            )}
            {tab === "look" && (
              <div className="set-card">
              <>
                <div className="theme-picker">
                  {THEMES.map((t) => (
                    <button key={t.id} className={`theme-card ${theme === t.id ? "theme-card-on" : ""}`} onClick={() => setTheme(t.id)}>
                      <span className="theme-swatch" style={{ background: `linear-gradient(135deg, ${t.preview[0]}, ${t.preview[1]})` }}>
                        <span className="theme-swatch-dot" style={{ background: t.preview[2] }} />
                      </span>
                      <b>{t.name}</b>
                      <span className="theme-desc">{t.desc}</span>
                      {theme === t.id && <span className="theme-check">✓</span>}
                    </button>
                  ))}
                </div>
                <Row label="消息密度">
                  <select className="set-select" value={density} onChange={(e) => setDensity(e.target.value)}>
                    <option value="compact">紧凑</option>
                    <option value="comfort">舒适（默认）</option>
                    <option value="loose">宽松</option>
                  </select>
                </Row>
                <Row label="消息字号">
                  <select className="set-select" value={fontSize} onChange={(e) => setFontSize(Number(e.target.value))}>
                    {[10, 11, 12, 13, 14, 15, 16, 17, 18].map((n) => <option key={n} value={n}>{n}px</option>)}
                  </select>
                </Row>
                <Row label="对话内执行过程" desc="默认只在对话里留一行摘要，点击打开右侧「过程」；完整步骤模式会在正文内联展开步骤组">
                  <select className="set-select" value={railView} onChange={(e) => setRailView(e.target.value)}>
                    <option value="summary">摘要锚点（默认）</option>
                    <option value="full">完整步骤</option>
                  </select>
                </Row>
                <Row label="强调色" desc="全局按钮 / 高亮 / 选中态的主色（默认跟随主题）">
                  <div className="accent-swatches" role="group" aria-label="强调色">
                    {ACCENTS.map((a) => (
                      <button
                        key={a.id}
                        type="button"
                        className={`accent-swatch ${accent === a.id ? "is-on" : ""}`}
                        style={{ background: a.color || "linear-gradient(135deg, var(--brand), var(--brand-strong))" }}
                        title={a.name}
                        aria-label={`强调色：${a.name}`}
                        aria-pressed={accent === a.id}
                        onClick={() => { setAccent(setAccentId(a.id)); setTip(`已切换强调色：${a.name}`); setTimeout(() => setTip(""), 1500); }}
                      >{accent === a.id ? "✓" : ""}</button>
                    ))}
                  </div>
                </Row>
                {typeof window !== "undefined" && window.__wtInstallPrompt && (
                  <Row label="安装到桌面" desc="以独立应用窗口（PWA）运行鲸语，无需浏览器标签页">
                    <button
                      className="confirm-btn"
                      onClick={async () => {
                        try {
                          const ev = window.__wtInstallPrompt;
                          if (ev && ev.prompt) await ev.prompt();
                          window.__wtInstallPrompt = null;
                          setTip("已发起安装（若未弹出，请使用浏览器地址栏的安装图标）");
                          setTimeout(() => setTip(""), 3500);
                        } catch (e) { silentWarn(e, "SettingsPage"); }
                      }}
                    >安装到桌面</button>
                  </Row>
                )}
              </>
              </div>
            )}
            {tab === "adv" && <AdvancedTab cfg={cfg} saveField={saveField} onReset={resetAll} onGoPrompts={onGoPrompts} reloadConfig={reloadConfig} />}
                        {tab === "deps" && <DepsBlock />}
              </SearchCtx.Provider>
            </div>
          </div>
        </>
      )}
      {tip && <div className="set-saved-tip">{tip}</div>}
    </div>
  );
}