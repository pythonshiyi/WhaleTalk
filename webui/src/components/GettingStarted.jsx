import React from "react";
import * as api from "../api.js";
import { Icon } from "./icons.jsx";

const SEEN_KEY = "whaletalk.gettingStartedDone";
const SENT_KEY = "whaletalk.firstMsgSent";

// 首次进入主界面的 3 步上手清单（可关闭，持久记忆）：
// ① 配置模型 API Key → ② 了解模式/角色卡（可选，标记为已了解）→ ③ 发出第一条消息。
export default function GettingStarted({ activePersona, onGoSettings, onGoCreate }) {
  const [info, setInfo] = React.useState(null);
  const [hidden, setHidden] = React.useState(() => {
    try { return localStorage.getItem(SEEN_KEY) === "1"; } catch { return false; }
  });
  const [doneSecond, setDoneSecond] = React.useState(false);

  React.useEffect(() => {
    let alive = true;
    Promise.all([
      api.getConfig().catch(() => null),
      Promise.resolve().then(() => { try { return localStorage.getItem(SENT_KEY) === "1"; } catch { return false; } }),
    ]).then(([cfg, sent]) => {
      if (alive) setInfo({ hasKey: !!(cfg && cfg.has_key), sent: !!sent });
    });
    return () => { alive = false; };
  }, []);

  const dismiss = () => {
    try { localStorage.setItem(SEEN_KEY, "1"); } catch { /* ignore */ }
    setHidden(true);
  };
  if (hidden) return null;
  const hasKey = info ? info.hasKey : true;
  const sent = info ? info.sent : false;
  const roleOk = !!activePersona || doneSecond;
  const allDone = hasKey && sent && roleOk;
  if (allDone && info) return null; // 三步都完成后自动隐藏，不再打扰

  return (
    <div className="getting-started" role="region" aria-label="快速上手">
      <div className="gs-head">
        <b><Icon name="sparkles" size={13} /> 快速上手</b>
        <span className="gs-sub">3 步开始使用鲸语</span>
        <button className="gs-close" aria-label="不再显示上手清单" title="不再提示" onClick={dismiss}>✕</button>
      </div>
      <div className="gs-steps">
        <button className={`gs-step ${hasKey ? "gs-done" : ""}`} onClick={() => onGoSettings && onGoSettings({ tab: "model", focusField: "api_key" })}>
          <span className="gs-ic">{hasKey ? "✓" : "1"}</span>
          <span className="gs-txt"><b>配置模型 API Key</b><em>{hasKey ? "已配置" : "点此到「模型与网关」填写"}</em></span>
        </button>
        <button className={`gs-step ${roleOk ? "gs-done" : ""}`} onClick={() => { setDoneSecond(true); if (onGoCreate) onGoCreate(); }}>
          <span className="gs-ic">{roleOk ? "✓" : "2"}</span>
          <span className="gs-txt"><b>选择模式 / 角色卡（可选）</b><em>{roleOk ? "已了解：角色卡仅对话模式生效" : "任务模式全自动；对话模式可在顶栏选角色卡"}</em></span>
        </button>
        <div className={`gs-step gs-step-static ${sent ? "gs-done" : ""}`}>
          <span className="gs-ic">{sent ? "✓" : "3"}</span>
          <span className="gs-txt"><b>发出第一条消息</b><em>{sent ? "已完成" : "在下方输入框提问，或点下方建议开始"}</em></span>
        </div>
      </div>
    </div>
  );
}
