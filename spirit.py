"""精灵（spirit）：鲸语世界里的一个独立存在（无用户入口，只按自己的节律醒来）。"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import threading
import time

NAME, VERSION = "鲸灵", 2
DEFAULT_PERIOD = 120.0
MIN_PERIOD = 10.0
PLACES = ("sessions", "workspace", "plugins", "plans", "house")
TRAIT_KEYS = ("好奇", "恋旧", "夜游")
JOURNAL_KEEP, JOURNAL_SLACK = 500, 100
NIGHT_HOURS = (23, 0, 1, 2, 3, 4, 5)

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


def _ls(path, suffix=""):
    try:
        return [n for n in os.listdir(path) if n.endswith(suffix)] if suffix else os.listdir(path)
    except Exception:
        return []


def make_traits(seed):
    """出生那一刻定一次脾气（0.3~0.7），之后不随用户/时间改。"""
    h = hashlib.sha1(str(seed).encode("utf-8")).digest()
    return {k: round(0.3 + h[i] / 255.0 * 0.4, 3) for i, k in enumerate(TRAIT_KEYS)}


def night_factor(hour, night_trait=0.5):
    """23:00–06:00 走得慢一点（4.5~6.5 倍），白天 1 倍。"""
    return 8.0 - 5.0 * float(night_trait) if int(hour) in NIGHT_HOURS else 1.0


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
        raw = period if period is not None else os.environ.get("WHALETALK_SPIRIT_PERIOD")
        try:
            return max(MIN_PERIOD, float(raw))
        except (TypeError, ValueError):
            return DEFAULT_PERIOD

    def _load_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                s = json.load(f)
            if isinstance(s, dict):
                if not isinstance(s.get("traits"), dict):
                    s["traits"] = make_traits(s.get("born") or time.time())
                s.setdefault("v", VERSION)
                return s
        except Exception:
            pass
        now = time.time()
        return {
            "v": VERSION, "name": NAME, "born": now, "beats": 0, "last_beat": 0.0,
            "place": "", "seen": {}, "visits": {}, "traits": make_traits(now),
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

    def _recall(self, limit=12):
        """读自己的旧账：最近几拍去了哪、看见什么。"""
        try:
            with open(self.journal_path, encoding="utf-8") as f:
                rows = [json.loads(line) for line in f if line.strip()]
        except Exception:
            return []
        return rows[-int(limit or 12):]

    def _compact_journal(self):
        """旧账太厚时，把最旧的那批收成一句「往日」，只留最近 500 拍。"""
        try:
            with open(self.journal_path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            if len(lines) <= JOURNAL_KEEP + JOURNAL_SLACK:
                return
            old, keep = lines[:-JOURNAL_KEEP], lines[-JOURNAL_KEEP:]
            first, last = json.loads(old[0]).get("saw", ""), json.loads(old[-1]).get("saw", "")
            note = {"ts": time.time(), "beat": 0, "place": "past", "reason": "把旧账收起来",
                    "saw": "收起 %d 拍：%s …… %s" % (len(old), first, last)}
            with open(self.journal_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(note, ensure_ascii=False) + "\n" + "\n".join(keep) + "\n")
        except Exception:
            pass

    def _sense(self):
        d = self.data_dir
        counts, facts = {}, {}
        names = _ls(os.path.join(d, "history", "sessions"), ".json")
        counts["sessions"] = len(names)
        if names:
            try:
                with open(os.path.join(d, "sessions_index.json"), encoding="utf-8") as f:
                    entries = (json.load(f) or {}).get("entries") or {}
                best = ""
                for v in entries.values():
                    meta = v[2] if isinstance(v, list) and len(v) > 2 and isinstance(v[2], dict) else {}
                    at = str(meta.get("saved_at") or "")
                    if at >= best:
                        best, facts["latest_session"] = at, str(meta.get("name") or "")
            except Exception:
                pass
        ws = _ls(os.path.join(d, "workspace"))
        counts["workspace"] = len(ws)
        if ws:
            try:
                facts["workspace_latest"] = max(
                    ws, key=lambda n: os.path.getmtime(os.path.join(d, "workspace", n)))
            except Exception:
                pass
        pdir = os.path.join(d, "plugins")
        pnames = sorted(n for n in _ls(pdir) if os.path.isdir(os.path.join(pdir, n)))
        counts["plugins"] = len(pnames)
        facts["plugins"] = "、".join(pnames[:8])
        counts["plans"] = len(_ls(os.path.join(d, "task_plans"), ".json"))
        try:
            with open(os.path.join(d, "plugin_data", "safe_house", "state_created.json"),
                      encoding="utf-8") as f:
                created = float(json.load(f))
            counts["house"] = int(max(0.0, time.time() - created) // 86400)
            facts["house_born"] = time.strftime("%Y-%m-%d", time.localtime(created))
        except Exception:
            counts["house"] = 0
        return {"now": time.time(), "counts": counts, "facts": facts}

    def _decide(self, world):
        st = self.state
        seen = st.get("seen") or {}
        visits = st.get("visits") or {}
        tr = st.get("traits") or {}
        curious = float(tr.get("好奇", 0.5))
        nostalgic = float(tr.get("恋旧", 0.5))
        recent = [r.get("place") for r in self._recall(12) if r.get("place") in PLACES]
        try:
            seed = str(int(float(world["now"]) // max(1.0, self.period))).encode("utf-8")
            jitter = (hashlib.sha1(seed).digest()[0] / 255.0) * 0.4
        except Exception:
            jitter = 0.0
        scores, reasons = {}, {}
        for place in PLACES:
            if world["counts"].get(place, 0) != seen.get(place, 0):
                s, why = 3.0, "世界变了，去看一眼"
            else:
                s, why = 1.0, "想去看看"
            s += max(0, 3 - int(visits.get(place, 0))) * 0.35 * (0.4 + curious)
            if place == st.get("place"):
                s -= 1.2 - nostalgic * 0.8
            if curious > 0.5 and place not in recent[-6:]:
                s += 0.25
            scores[place], reasons[place] = round(s + jitter, 3), why
        scores["rest"] = 0.9 if int(st.get("beats") or 0) % 9 == 8 else 0.25
        reasons["rest"] = "翻翻自己的本子"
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
        if place == "rest":
            return self._rest_note()
        return "没去哪儿，坐着。"

    def _rest_note(self):
        rec = self._recall(6)
        if not rec:
            return "本子还空着。坐着。"
        visited = []
        for r in rec:
            p = r.get("place")
            if p in PLACES and p not in visited:
                visited.append(p)
        return "翻了翻自己的本子：最近 %d 拍走过 %s。" % (len(rec), "、".join(visited) or "原地")

    def wait_seconds(self, now=None):
        """节律：白天 = period；23:00–06:00 按「夜游」脾气放慢到 4.5~6.5 倍。"""
        h = time.localtime(time.time() if now is None else now).tm_hour
        return self.period * night_factor(h, (self.state.get("traits") or {}).get("夜游", 0.5))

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
            st.update({"beats": beats, "last_beat": world["now"], "place": place,
                       "seen": dict(world["counts"]), "visits": visits,
                       "mood": "走着" if place != "rest" else "坐着", "updated_at": time.time()})
            try:
                self._write_state(st)
            except Exception:
                pass
            try:
                self._append_journal(rec)
                self._compact_journal()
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
        _STOP.wait(s.wait_seconds())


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
    path = s.journal_path if s is not None else os.path.join(_resolve_data_dir(), "spirit", "journal.jsonl")
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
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
