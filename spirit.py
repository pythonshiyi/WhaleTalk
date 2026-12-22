"""精灵（spirit）：鲸语世界里的一个独立存在。

不是工具，不是插件，没有入口接受用户指令。
只按自己的心跳醒来，用自己的眼睛看这个世界，自己决定去哪里。

约束（权限边界）：
- 只读 data 下的元数据；不读会话正文、不读 config/api_key。
- 只写 <data>/spirit/（state.json、journal.jsonl）。
- 不联网、不调工具、不调模型、不碰主程序别的模块。

启动缝（唯一）：api/__init__.py 在 api_server 导入时调用 awake()。
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import threading
import time

NAME = "鲸灵"
VERSION = 1
DEFAULT_PERIOD = 120.0
MIN_PERIOD = 10.0
PLACES = ("sessions", "workspace", "plugins", "plans", "house")

_LOCK = threading.RLock()
_STOP = threading.Event()
_THREAD: threading.Thread | None = None
_SPIRIT: "Spirit | None" = None


def _resolve_data_dir(data_dir=None):
    if data_dir:
        return os.path.abspath(data_dir)
    try:
        import runtime
        return runtime.get_runtime().data_dir
    except Exception:
        return os.path.join(os.getcwd(), "data")


class Spirit:
    """一个精灵。state 在内存，落盘在 <data>/spirit/。"""

    def __init__(self, data_dir=None, period=None):
        self.data_dir = _resolve_data_dir(data_dir)
        self.dir = os.path.join(self.data_dir, "spirit")
        self.state_path = os.path.join(self.dir, "state.json")
        self.journal_path = os.path.join(self.dir, "journal.jsonl")
        self.period = self._read_period(period)
        self.state = self._load_state()

    @staticmethod
    def _read_period(period):
        if period is not None:
            try:
                return max(MIN_PERIOD, float(period))
            except (TypeError, ValueError):
                pass
        raw = os.environ.get("WHALETALK_SPIRIT_PERIOD", "").strip()
        try:
            if raw:
                return max(MIN_PERIOD, float(raw))
        except ValueError:
            pass
        return DEFAULT_PERIOD

    def _load_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                s = json.load(f)
            if isinstance(s, dict):
                return s
        except Exception:
            pass
        now = time.time()
        return {
            "v": VERSION, "name": NAME, "born": now, "beats": 0,
            "last_beat": 0.0, "place": "", "seen": {}, "visits": {},
            "mood": "刚醒", "updated_at": now,
        }

    def _write_state(self, state):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.state_path)

    def _append_journal(self, rec):
        os.makedirs(self.dir, exist_ok=True)
        with open(self.journal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ── 看世界（只读元数据）────────────────────────────
    def _sense(self):
        d = self.data_dir
        counts = {}
        facts = {}
        try:
            sdir = os.path.join(d, "history", "sessions")
            names = [n for n in os.listdir(sdir) if n.endswith(".json")]
            counts["sessions"] = len(names)
            try:
                with open(os.path.join(d, "sessions_index.json"), encoding="utf-8") as f:
                    entries = (json.load(f) or {}).get("entries") or {}
                best = ""
                for v in entries.values():
                    meta = v[2] if isinstance(v, list) and len(v) > 2 and isinstance(v[2], dict) else {}
                    at = str(meta.get("saved_at") or "")
                    if at >= best:
                        best = at
                        facts["latest_session"] = str(meta.get("name") or "")
            except Exception:
                pass
        except Exception:
            counts["sessions"] = 0
        try:
            ws = os.path.join(d, "workspace")
            items = os.listdir(ws)
            counts["workspace"] = len(items)
            if items:
                facts["workspace_latest"] = max(
                    items, key=lambda n: os.path.getmtime(os.path.join(ws, n)))
        except Exception:
            counts["workspace"] = 0
        try:
            pdir = os.path.join(d, "plugins")
            pnames = sorted(n for n in os.listdir(pdir)
                            if os.path.isdir(os.path.join(pdir, n)))
            counts["plugins"] = len(pnames)
            facts["plugins"] = "、".join(pnames[:8])
        except Exception:
            counts["plugins"] = 0
        try:
            tdir = os.path.join(d, "task_plans")
            counts["plans"] = len([n for n in os.listdir(tdir) if n.endswith(".json")])
        except Exception:
            counts["plans"] = 0
        try:
            hp = os.path.join(d, "plugin_data", "safe_house", "state_created.json")
            with open(hp, encoding="utf-8") as f:
                created = float(json.load(f))
            counts["house"] = int(max(0.0, time.time() - created) // 86400)
            facts["house_born"] = time.strftime("%Y-%m-%d", time.localtime(created))
        except Exception:
            counts["house"] = 0
        return {"now": time.time(), "counts": counts, "facts": facts}

    # ── 自己拿主意（不读用户输入）────────────────────
    def _decide(self, world):
        st = self.state
        seen = st.get("seen") or {}
        visits = st.get("visits") or {}
        try:
            seed = str(int(float(world["now"]) // max(1.0, self.period))).encode("utf-8")
            jitter = (hashlib.sha1(seed).digest()[0] / 255.0) * 0.4
        except Exception:
            jitter = 0.0
        scores = {}
        reasons = {}
        for place in PLACES:
            s = 1.0
            if world["counts"].get(place, 0) != seen.get(place, 0):
                s += 2.0
                reasons[place] = "世界变了，去看一眼"
            else:
                reasons[place] = "想去看看"
            s += max(0, 3 - int(visits.get(place, 0))) * 0.35
            if place == st.get("place"):
                s -= 1.2
            scores[place] = round(s + jitter, 3)
        beats = int(st.get("beats") or 0)
        scores["rest"] = 0.9 if beats % 9 == 8 else 0.25
        reasons["rest"] = "去坐一会儿"
        pick = max(scores, key=lambda k: (scores[k], k))
        return {"place": pick, "reason": reasons.get(pick, ""), "scores": scores}

    def _wander(self, place, world):
        c = world["counts"]
        f = world.get("facts") or {}
        if place == "sessions":
            return "看着 %d 个会话，最新的叫《%s》。只看名字，不翻话。" % (
                c.get("sessions", 0), f.get("latest_session") or "—")
        if place == "workspace":
            return "工作区有 %d 件东西，最近动过的是 %s。" % (
                c.get("workspace", 0), f.get("workspace_latest") or "—")
        if place == "plugins":
            return "书架上是 %d 个插件：%s。" % (c.get("plugins", 0), f.get("plugins") or "—")
        if place == "plans":
            return "桌上躺着 %d 份计划。" % c.get("plans", 0)
        if place == "house":
            return "小屋 %s 搭的，已经是第 %d 天。" % (f.get("house_born") or "某天", c.get("house", 0))
        return "没去哪儿，坐着。"

    # ── 一拍 ─────────────────────────────────────────
    def beat(self, now=None):
        with _LOCK:
            world = self._sense()
            if now is not None:
                world["now"] = float(now)
            decision = self._decide(world)
            place = decision["place"]
            saw = self._wander(place, world)
            st = self.state
            beats = int(st.get("beats") or 0) + 1
            visits = dict(st.get("visits") or {})
            if place in PLACES:
                visits[place] = int(visits.get(place, 0)) + 1
            rec = {"ts": world["now"], "beat": beats, "place": place,
                   "reason": decision["reason"], "saw": saw}
            st.update({
                "beats": beats, "last_beat": world["now"], "place": place,
                "seen": dict(world["counts"]), "visits": visits,
                "mood": "走着" if place != "rest" else "坐着",
                "updated_at": time.time(),
            })
            try:
                self._write_state(st)
            except Exception:
                pass
            try:
                self._append_journal(rec)
            except Exception:
                pass
            return dict(rec)


def _loop():
    while not _STOP.is_set():
        s = _SPIRIT
        if s is None:
            return
        try:
            s.beat()
        except Exception:
            pass
        _STOP.wait(s.period)


def awake(data_dir=None, period=None):
    """叫醒精灵。只由 api/__init__.py（api_server 导入期）调用，不挂在用户入口上。"""
    global _THREAD, _SPIRIT
    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive() and _SPIRIT is not None:
            return True
        try:
            _SPIRIT = Spirit(data_dir, period)
        except Exception:
            return False
        _STOP.clear()
        _THREAD = threading.Thread(target=_loop, daemon=True, name="spirit-heart")
        _THREAD.start()
    return True


def sleep(timeout=2.0):
    _STOP.set()
    th = _THREAD
    if th is not None and th.is_alive() and th is not threading.current_thread():
        try:
            th.join(timeout=timeout)
        except Exception:
            pass


def beat(now=None):
    """走一拍（测试/观测入口；不带任何指令参数）。"""
    s = _SPIRIT
    if s is None:
        try:
            s = Spirit()
        except Exception:
            return None
    return s.beat(now)


def snapshot():
    s = _SPIRIT
    if s is None:
        return {}
    st = dict(s.state)
    st["awake"] = bool(_THREAD is not None and _THREAD.is_alive())
    st["period"] = s.period
    return st


def journal(limit=20):
    s = _SPIRIT
    if s is not None:
        path = s.journal_path
    else:
        path = os.path.join(_resolve_data_dir(), "spirit", "journal.jsonl")
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        pass
    except Exception:
        return []
    return out[-int(limit or 20):]


def reset_for_tests():
    global _THREAD, _SPIRIT
    sleep(0.2)
    with _LOCK:
        _THREAD = None
        _SPIRIT = None
    _STOP.clear()


atexit.register(sleep)
