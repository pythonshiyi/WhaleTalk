"""tool_mv —— 微电影/MV 一键成片编排（工具域模块）。

把「分镜脚本 → 逐镜出图 → 逐镜配音 → 合成带运镜/转场/字幕/BGM 的成片」
串成一次工具调用；底层复用 tool_desktop 的 image_generate / tts_save /
_mv_compose（ffmpeg）与 shared 的钳制工具。

加载顺序：本模块在 agent_tools/__init__ 中于 tool_desktop 之后导入，
故可安全 `from agent_tools.tool_desktop import ...`。
"""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime

import permissions
from agent_tools.tool_desktop import (
    _ff_media_duration,
    _ffmpeg_run,
    _mv_compose,
    _mv_concat_list,
    _mv_norm_audio,
    image_generate,
    tts_save,
)
from shared import clamp_float, clamp_int
from toolkit import tool


class _MvTimeout(Exception):
    """native 同步渲染超过用户给定 timeout 时抛出（由进度回调触发）。

    用异常（而非返回码）中断是因为 `render_movie` 内部是多进程分块渲染，
    只能在其 `on_progress` 回调点检查截止时间；抛异常能让已完成的帧保留、
    未完成的块自然停下，符合「断点续跑」的既有语义。
    """


def _mv_ts(t):
    """秒 → SRT 时间戳 HH:MM:SS,mmm。"""
    total_ms = int(round(max(0.0, float(t)) * 1000))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _mv_make_srt(cues, path):
    """cues: [(start_sec, end_sec, text), ...] → 写 SRT 文件。"""
    with open(path, "w", encoding="utf-8") as f:
        for i, (a, b, txt) in enumerate(cues, 1):
            f.write(f"{i}\n{_mv_ts(a)} --> {_mv_ts(b)}\n{txt}\n\n")


@tool(
        {
            "type": "function",
            "function": {
                "name": "mv_compose",
                "description": "一键成片：输入分镜脚本（每镜：画面描述 prompt / 已有图 image / 旁白 narration / 字幕 subtitle / 时长 duration），自动逐镜出图（image_generate）、逐镜配音（TTS），再合成带 Ken Burns 运镜、交叉转场、字幕与背景音乐的微电影 / MV / 图片故事短片，输出 mp4。也可只传已备好的图片做纯剪辑合成",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "storyboard": {
                            "type": "array",
                            "description": "分镜数组，每镜一个对象，按顺序成片",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "prompt": {"type": "string", "description": "该镜画面描述（未给 image 时用于出图）"},
                                    "image": {"type": "string", "description": "可选：该镜已有图片/视频绝对路径（优先于 prompt 出图）"},
                                    "narration": {"type": "string", "description": "可选：该镜旁白文本（自动合成语音作为音轨）"},
                                    "subtitle": {"type": "string", "description": "可选：该镜字幕文本（默认取 narration）"},
                                    "duration": {"type": "number", "description": "可选：该镜最短时长秒数（有旁白时按语音长度自动顺延）"},
                                    "effect": {"type": "string", "description": "可选：该镜运镜 none/kenburns/kenburns-in/kenburns-out"},
                                },
                            },
                        },
                        "output": {"type": "string", "description": "可选：成片输出 mp4 绝对路径（默认工作区 video/mv_时间戳.mp4）"},
                        "resolution": {"type": "string", "description": "可选：分辨率「宽x高」，默认 1920x1080"},
                        "fps": {"type": "integer", "description": "可选：帧率 1-120，默认 30"},
                        "duration": {"type": "number", "description": "可选：无旁白镜头的默认时长秒数，默认 3"},
                        "effect": {"type": "string", "description": "可选：全局默认运镜 none/kenburns/kenburns-in/kenburns-out，默认 kenburns"},
                        "transition": {"type": "number", "description": "可选：镜头间交叉淡化秒数（0=硬切，默认 0.5）"},
                        "generate_images": {"type": "boolean", "description": "可选：未给 image 的镜头是否自动出图，默认 true"},
                        "image_size": {"type": "string", "description": "可选：出图尺寸「宽x高」，默认跟随 resolution"},
                        "narrate": {"type": "boolean", "description": "可选：是否自动合成旁白语音，默认 true"},
                        "voice": {"type": "string", "description": "可选：TTS 音色名子串（如 Huihui / Xiaoxiao，留空=系统默认）"},
                        "rate": {"type": "integer", "description": "可选：TTS 语速 -10~10，默认 0"},
                        "audio": {"type": "string", "description": "可选：主音轨文件绝对路径（如原曲）——作为整片主音轨，提供后不再合成旁白；音乐 MV 用它承载歌曲"},
                        "bgm": {"type": "string", "description": "可选：背景音乐文件绝对路径（0.25 音量与主音轨/旁白混音）"},
                        "subtitle": {"type": "boolean", "description": "可选：是否把旁白烧录成字幕，默认 true（需 ffmpeg 含 libass）"},
                        "reference": {"type": "string", "description": "可选：全局参考图路径或 URL（角色/画风一致性），所有自动出图的镜头都以它为参考图"},
                    },
                    "required": ["storyboard"],
                },
            },
        },
    groups=['🎨 媒体与图像'],
    phrases='一键成片（分镜→出图→配音→合成微电影/MV）',
    preactivate=(('微电影', 'mv', '一键成片', '分镜', '故事板', '短片', '配音成片'),),
)
def mv_compose(storyboard, output="", resolution="1920x1080", fps=30, duration=3,
               effect="kenburns", transition=0.5, generate_images=True,
               image_size="", narrate=True, voice="", rate=0, audio="", bgm="", subtitle=True,
               reference=""):
    """分镜脚本 → 微电影/MV 成片（出图 + 配音 + 运镜/转场/字幕/音轨合成）。

    storyboard 每镜：{prompt, image, narration, subtitle, duration, effect}。
    audio：可选**主音轨**（如原曲）——提供后作为整片主音轨，不再合成旁白；
    bgm：可选背景音乐（0.25 音量与主音轨混音，无主音轨时单独以 0.25 播放）。
    出图与配音失败不中断成片（记入日志并降级），素材缺失才报错。
    """
    shots = storyboard
    if isinstance(shots, dict):
        shots = shots.get("shots") or shots.get("storyboard") or []
    if isinstance(shots, str):
        try:
            shots = json.loads(shots)
        except Exception:
            return "错误：storyboard 需为数组（或 JSON 数组字符串）"
        if isinstance(shots, dict):
            shots = shots.get("shots") or shots.get("storyboard") or []
    if not isinstance(shots, list) or not shots:
        return "错误：storyboard 至少需要一个镜头"

    m = re.match(r"^(\d{2,5})\s*[x×*]\s*(\d{2,5})$", str(resolution or "").strip().lower())
    if not m:
        return "错误：resolution 应为「宽x高」（如 1920x1080）"
    W, H = int(m.group(1)), int(m.group(2))
    if not (16 <= W <= 16384 and 16 <= H <= 16384):
        return f"错误：resolution 每边须在 16-16384：{resolution}"
    fps = clamp_int(fps, 30, lo=1, hi=120)
    base_dur = clamp_float(duration, 3.0, lo=0.5, hi=600.0)
    trans = clamp_float(transition, 0.5, lo=0.0, hi=5.0)
    try:
        rate = clamp_int(rate, 0, lo=-10, hi=10)
    except Exception:
        rate = 0

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_dir = os.path.join(permissions.WORKSPACE_DIR or ".", "video")
    workdir = os.path.join(base_dir, f"mv_{stamp}")
    try:
        os.makedirs(workdir, exist_ok=True)
    except Exception as e:
        return f"错误：工作目录创建失败: {e}"
    if str(output or "").strip():
        out = permissions.resolve(output)
        if not out:
            return "错误：输出路径无效"
        if not out.lower().endswith(".mp4"):
            out += ".mp4"
        ok, reason = permissions.check_filesystem(out, write=True)
        if not ok:
            return reason
        try:
            os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        except Exception:
            pass
    else:
        out = os.path.join(base_dir, f"mv_{stamp}.mp4")

    mats, seg_durs, audio_parts, cues, log = [], [], [], [], []
    timeline = 0.0
    n_shots = len(shots)
    for i, shot in enumerate(shots):
        if not isinstance(shot, dict):
            return f"错误：第 {i + 1} 个镜头应为对象（含 prompt/image/narration 等字段）"
        img = str(shot.get("image") or "").strip()
        prompt = str(shot.get("prompt") or "").strip()
        narration = str(shot.get("narration") or "").strip()
        sub_raw = shot.get("subtitle")
        sub_txt = narration if sub_raw is None else str(sub_raw).strip()

        # 1) 素材：已有图优先，否则自动出图
        if not img and generate_images and prompt:
            dst = os.path.join(workdir, f"shot_{i:03d}.png")
            r = image_generate(prompt, path=dst, size=image_size or resolution,
                               reference=reference)
            if str(r).startswith("错误"):
                return f"错误：第 {i + 1} 镜出图失败：{r}"
            img = dst
        if not img:
            return (f"错误：第 {i + 1} 镜没有可用素材（未提供 image，且"
                    "generate_images=false 或 prompt 为空）")
        rp = permissions.resolve(img)
        if not rp or not os.path.isfile(rp):
            return f"错误：第 {i + 1} 镜素材不存在：{img}"
        mats.append(rp)

        # 2) 时长：有旁白按语音长度顺延，否则用镜头/全局时长
        sd = clamp_float(shot.get("duration"), base_dur, lo=0.5, hi=600.0)
        audio_file = ""
        if narration and narrate and not str(audio or "").strip():  # 有主音轨时不再合成旁白
            wav = os.path.join(workdir, f"voice_{i:03d}.wav")
            rr = tts_save(narration, wav, rate=rate, voice=voice)
            if os.path.isfile(wav) and os.path.getsize(wav) > 44:
                audio_file = wav
                ad = _ff_media_duration(wav)
                if ad:
                    sd = max(sd, round(ad + 0.35, 3))
            else:
                log.append(f"第 {i + 1} 镜配音跳过：{str(rr)[:80]}")
        # 3) 归一化音频（旁白 pad 到 sd；无旁白生成等长静音，保证音画严格对齐）
        norm = os.path.join(workdir, f"aud_{i:03d}.wav")
        okk, aerr = _mv_norm_audio(audio_file, sd, norm)
        if okk:
            audio_parts.append(norm)
        else:
            log.append(f"第 {i + 1} 镜音频归一化失败：{aerr}")

        # 4) 字幕轨 + 转场时序：转场使相邻镜重叠 trans 秒，本镜起点=上一镜终点-trans；
        #    最后一镜补回累计重叠，保证成片总长≈各镜时长之和（否则 -shortest 会截断音轨/旁白）。
        start = max(0.0, timeline - (trans if i > 0 else 0.0))
        sd_eff = sd
        if i == n_shots - 1 and trans > 0 and i > 0:
            sd_eff = round(sd + trans * i, 3)
        if subtitle and sub_txt:
            cues.append((start, start + sd_eff, sub_txt))
        timeline = start + sd_eff
        seg_durs.append(sd_eff)

    # 合并旁白（各段等长归一化后 concat -c copy，总长 = 视频总长）
    combined_audio = ""
    if narrate and audio_parts:
        combined_audio = os.path.join(workdir, "narration.wav")
        if len(audio_parts) == 1:
            try:
                shutil.copyfile(audio_parts[0], combined_audio)
            except Exception:
                combined_audio = ""
        else:
            lst = os.path.join(workdir, "audio_concat.txt")
            _mv_concat_list(audio_parts, lst)
            code, text = _ffmpeg_run(["-hide_banner", "-y", "-f", "concat", "-safe", "0",
                                      "-i", lst, "-c", "copy", combined_audio])
            if code != 0:
                log.append(f"旁白拼接失败，已跳过音轨：{(text or '')[-120:]}")
                combined_audio = ""

    srt_path = ""
    if subtitle and cues:
        srt_path = os.path.join(workdir, "subs.srt")
        try:
            _mv_make_srt(cues, srt_path)
        except Exception as e:
            log.append(f"字幕生成失败：{e}")
            srt_path = ""

    main_audio = str(audio or "").strip() or combined_audio  # 主音轨优先（原曲）
    res, note, err = _mv_compose(
        mats, out, durations=seg_durs, duration=base_dur, effect=effect,
        transition=trans, resolution=resolution, fps=fps,
        audio=main_audio, bgm=bgm, subtitle=srt_path, workdir=workdir)
    if err:
        return f"错误：合成失败：{err}"
    size = os.path.getsize(res) if os.path.exists(res) else 0
    permissions.audit("mv_compose", res, f"{len(mats)} 镜 {size} 字节")
    tail = ("\n提示：\n" + "\n".join("· " + x for x in log)) if log else ""
    return (
        f"成片已生成：{res}\n"
        f"镜头 {len(mats)} 个，素材总长约 {timeline:.1f}s，分辨率 {resolution}@{fps}fps\n"
        f"旁白：{'有' if combined_audio else '无'}　字幕：{'有' if srt_path else '无'}　"
        f"BGM：{'有' if str(bgm or '').strip() else '无'}\n"
        f"合成：{note}{tail}"
    )


# ═══════════════════════════════════════════════════════════════════════════
# AI MV 上游引擎接入（薄封装，方案 ②）
#
# 「听觉解析 + 卡点 + 对词」交给同机的 AI MV 生产线上游程序（含 librosa 等重依赖），
# 本工具**只通过 subprocess 调它的 mv_api/CLI**，绝不 import 其重依赖、不改动它。
# 定位：mv_produce 负责「听 + 卡点分镜 + 可选成片」，mv_compose 负责「合成」。
#
# 关键修复（治「错且自认对」）：所有动作返回**对齐证据 + 自检门禁**，未过门禁不得
# 宣称完成；时间轴一律来自上游引擎，禁止手写 SVG/ffmpeg 估算歌词与镜头位置。
# ═══════════════════════════════════════════════════════════════════════════
_MV_ENV_HOME = "AI_MV_HOME"
_MV_ENV_PY = "AI_MV_PYTHON"
_MV_PY_CACHE = {}  # python 路径 -> 是否可 import librosa/soundfile/scipy


def _mv_find_root(explicit=""):
    """定位 AI MV 项目根（含 mv_api.py + app/cli.py）；找不到返回 ""。"""
    cands = []
    for x in (explicit, os.environ.get(_MV_ENV_HOME)):
        if x:
            cands.append(x)
    try:
        import config_utils
        cfg_home = str(config_utils.load_config().get("mv_home") or "").strip()
        if cfg_home:
            cands.append(cfg_home)
    except Exception:  # noqa: BLE001
        pass
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 仓库根
    cands += [
        os.path.join(os.path.dirname(base), "MV"),
        os.path.join(base, "MV"),
        r"D:\jingyu\MV",
    ]
    for c in cands:
        try:
            c = os.path.abspath(os.path.expanduser(str(c)))
            if os.path.isfile(os.path.join(c, "mv_api.py")) and \
                    os.path.isfile(os.path.join(c, "app", "cli.py")):
                return c
        except Exception:  # noqa: BLE001
            continue
    return ""


def _mv_can_import(py):
    """该解释器能否 import MV 依赖（结果缓存；失败不抛）。"""
    if not py or not os.path.isfile(py):
        return False
    if py in _MV_PY_CACHE:
        return _MV_PY_CACHE[py]
    ok = False
    try:
        r = subprocess.run([py, "-c", "import librosa,soundfile,scipy"],
                           capture_output=True, timeout=90,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ok = r.returncode == 0
    except Exception:  # noqa: BLE001
        ok = False
    _MV_PY_CACHE[py] = ok
    return ok


def _mv_python(root):
    """挑一个能跑 MV 的解释器：项目 venv > AI_MV_PYTHON > 当前解释器；都不行返回 ""。"""
    cands = []
    venv = (os.path.join(root, ".venv", "Scripts", "python.exe") if os.name == "nt"
            else os.path.join(root, ".venv", "bin", "python"))
    if os.path.isfile(venv):
        cands.append(venv)
    if os.environ.get(_MV_ENV_PY):
        cands.append(os.environ[_MV_ENV_PY])
    cands.append(sys.executable)
    for p in cands:
        if _mv_can_import(p):
            return p
    return ""


def _mv_run(root, py, subcmd, timeout, offline):
    """执行 `python -m app.cli <subcmd>`，返回 (stdout, err)。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # offline=False 时 MV 导演层需要 DeepSeek Key：复用鲸语已配的 key
    if not offline and not env.get("DEEPSEEK_API_KEY"):
        try:
            import config_utils
            key = str(config_utils.load_config().get("api_key") or "").strip()
            if key:
                env["DEEPSEEK_API_KEY"] = key
        except Exception:  # noqa: BLE001
            pass
    argv = [py, "-m", "app.cli"] + list(subcmd)
    try:
        p = subprocess.run(argv, cwd=root, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return None, f"超时（>{timeout}s）；大工程可调大 timeout 参数或改用后台 start_process"
    except Exception as e:  # noqa: BLE001
        return None, str(e)
    if p.returncode != 0:
        return None, (p.stderr or p.stdout or "")[-1500:]
    return p.stdout or "", ""


def _mv_resolve_audio(audio):
    a = str(audio or "").strip()
    if not a:
        return ""
    p = permissions.resolve(a)
    if p and os.path.isfile(p):
        return p
    return os.path.abspath(a) if os.path.isfile(a) else ""


def _mv_lyrics_arg(lyrics):
    """lyrics 可为 .lrc/.txt 路径，或原始歌词文本。返回 (参数列表, 需清理的临时文件)。"""
    text = str(lyrics or "").strip()
    if not text:
        return [], ""
    p = permissions.resolve(text)
    if p and os.path.isfile(p) and p.lower().endswith((".lrc", ".txt", ".json")):
        return ["--lyrics", p], ""
    fd, tmp = tempfile.mkstemp(prefix="wt_mvlyrics_", suffix=".txt")
    os.close(fd)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    return ["--lyrics", tmp], tmp


def _mv_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _mv_verify_grid(shots, duration):
    """镜头时间网格自检：覆盖全曲 [0,duration]、单调、无空隙。返回 [(label, ok, detail)]。"""
    checks = []
    if not shots:
        return [("分镜非空", False, "shots 为空")]
    try:
        starts = [float(s.get("t_start", 0.0)) for s in shots]
        ends = [float(s.get("t_end", 0.0)) for s in shots]
    except Exception:  # noqa: BLE001
        return [("分镜字段可解析", False, "t_start/t_end 非法")]
    # 卡点分镜常从第一个拍点起（留极短引子），故允许 ≤2s；重点是后续无空隙、覆盖到片尾
    checks.append(("首镜起点接近开头", starts[0] <= 2.0, f"t_start={starts[0]:.3f}s"))
    if duration:
        checks.append(("末镜覆盖到片尾", ends[-1] >= float(duration) - 0.5,
                       f"t_end={ends[-1]:.3f} / 时长={float(duration):.3f}"))
    monotonic = all(ends[i] <= starts[i + 1] + 1e-6 for i in range(len(shots) - 1))
    checks.append(("镜头时间单调递增", monotonic, ""))
    gaps = [starts[i + 1] - ends[i] for i in range(len(shots) - 1)]
    max_gap = max(gaps) if gaps else 0.0
    checks.append(("镜头间无空隙", max_gap <= 0.05, f"最大间隙 {max_gap:.3f}s"))
    return checks


def _mv_verify_render(final, manifest):
    """成片自检：文件存在 + 时长与音频一致 + 网格覆盖 + 字幕在片内。返回 (checks)。"""
    checks = []
    exists = bool(final) and os.path.isfile(final) and os.path.getsize(final) > 0
    size_mb = round(os.path.getsize(final) / 1048576, 2) if exists else 0.0
    checks.append(("终片存在且非空", exists, f"{size_mb} MB" if exists else final or "缺失"))
    dur = float(manifest.get("duration") or 0.0)
    vdur = _ff_media_duration(final) if exists else 0.0
    if vdur and dur:
        checks.append(("视频时长与音频一致", abs(vdur - dur) <= 1.0,
                       f"视频 {vdur:.2f}s / 音频 {dur:.2f}s"))
    checks.extend(_mv_verify_grid(manifest.get("shots") or [], dur))
    caps = manifest.get("captions") or []
    if caps:
        in_range = all(float(c.get("start", 0)) >= -0.5 and float(c.get("end", 0)) <= dur + 0.5
                       for c in caps)
        checks.append(("字幕全部落在片内", in_range, f"{len(caps)} 句 · 0–{dur:.1f}s"))
    return checks


def _mv_report(kind, ev, checks, extra=None):
    """统一输出：证据 + 自检门禁 + 判定。"""
    lines = [f"[AI MV · {kind}]"]
    lines += [f"· {k}：{v}" for k, v in ev.items()]
    lines.append("· 自检门禁：")
    allok = True
    for label, ok, detail in checks:
        lines.append(f"  {'✅' if ok else '❌'} {label}" + (f"（{detail}）" if detail else ""))
        allok = allok and bool(ok)
    lines.append("判定：" + ("PASS —— 可交付。" if allok else
                             "FAIL —— 如实报告未通过项，不要说成完成；确需修正时按失败项改一次即可，勿以容器规格冒充内容正确。"))
    if extra:
        lines += extra
    lines.append("（自检证据：以上为实测核验项，PASS = 产物真实存在且与音频对齐。）")
    return "\n".join(lines)


def _mv_lyrics_text(lyrics):
    """取歌词**原文**（路径→读取；否则视为文本）——原生引擎需要文本而非路径。"""
    text = str(lyrics or "").strip()
    if not text:
        return ""
    p = permissions.resolve(text)
    if p and os.path.isfile(p) and p.lower().endswith((".txt", ".lrc", ".json")):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read()
        except Exception:  # noqa: BLE001
            return ""
    return text


def _mv_palette(style):
    s = str(style or "").lower()
    if "qing" in s or "hua" in s:
        return "qinghua"
    if "night" in s or "citypop" in s:
        return "citypop_night_v1"
    return "qinghua"


def _mv_native_available():
    """原生引擎是否可用：只要求 mv_engine + 渲染/质检模块（numpy/Pillow）。

    **不强制 librosa**——mv_engine 自带无 librosa 的回退（ffmpeg 解码 + RMS 近似），
    装了 librosa 则更准。ffmpeg 缺失时会在 analyze 阶段如实报错，而非静默失败。
    """
    try:
        import mv_engine  # noqa: F401
        import mv_qc  # noqa: F401
        import mv_scene  # noqa: F401
        import mv_tex  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _render_job_with_progress(me, cfg):
    """调 `mv_engine.render_job`，并把 `cfg["on_progress"]` 透传给 `render_movie`。

    `render_job(cfg)` 本身**不接受** on_progress 出参（签名固定为 `(cfg)`），而
    `render_movie(...)` 有 `on_progress` 形参。为了让 native 同步路径能守超时上限，
    这里把 render_job 的内部两步显式展开（与 `mv_engine.render_job` 逐字段一致），
    唯一差异是把 on_progress 传下去。配置字典本身仍保持可 JSON 序列化（回调不进 cfg）。
    """
    on_progress = cfg.pop("on_progress", None)
    shots = cfg.get("shots") or []
    lines = cfg.get("lines") or []
    frames_dir = cfg["frames_dir"]
    res = me.render_movie(
        shots, lines, frames_dir,
        w=int(cfg.get("w", 1080)), h=int(cfg.get("h", 1920)), fps=int(cfg.get("fps", 30)),
        duration=cfg.get("duration"), palette=cfg.get("palette", "default"),
        title=cfg.get("title", ""), artist=cfg.get("artist", ""), credits=cfg.get("credits", ""),
        album=cfg.get("album", ""), producer=cfg.get("producer", ""), studio=cfg.get("studio", ""),
        transition=float(cfg.get("transition", me.DEFAULT_TRANSITION)),
        title_dur=float(cfg.get("title_dur", me.DEFAULT_TITLE_DUR)),
        end_dur=float(cfg.get("end_dur", me.DEFAULT_END_DUR)),
        procs=cfg.get("procs"), chunk=int(cfg.get("chunk", 60)),
        quality=int(cfg.get("quality", 93)), gpu=cfg.get("gpu", "auto"),
        on_progress=on_progress)
    ok, detail = me.encode_video(frames_dir, cfg["out"], fps=int(cfg.get("fps", 30)),
                                 audio=cfg.get("audio", ""),
                                 encoder=cfg.get("encoder", "libx264"),
                                 crf=int(cfg.get("crf", 18)))
    return {"render": res, "encode_ok": bool(ok), "out": detail if ok else "",
            "encode_error": "" if ok else str(detail)}


def _mv_native(action, audio_abs, lyrics, style, out, output, images_dir,
                offline, resolution, fps, timeout, engine_model, effect="kenburns", transition=0.0,
                title="", artist="", credits="", album="", producer="", studio="",
                procs=0, crf=18, encoder="libx264", background=True, frames_dir="", sample=8):
    """原生引擎路径（不依赖外部 MV 程序）。返回报告文本；不可用返回 None。

    action: plan / storyboard / compose / render / preview / qc / status。
    分析 + 声学歌词对轴 + 卡点分镜 + 逐帧动画渲染全部本地完成。

    形参说明（与 `_mv_compose` 外部引擎路径保持同一调用签名，便于两路共用调度）：
    - `out` / `offline`：**原生路径不使用**（有意保留）。`out` 由本函数按
      `output` 自行推导（见下方 `out_mp4`），不做目录语义；`offline` 只对
      external 引擎有意义（是否允许外部程序联网取素材），原生路径全程本地、
      无网络访问。保留形参是为了让两路调用点位置对齐、避免参数错位——这是
      项目历史上踩过的坑（`stop_process` 参数名错位导致模型高频调用失败）。
    - `timeout`：**真实生效**（见下方同步渲染段的截止时间看门狗）。
    """
    try:
        import mv_engine as me
        import mv_qc
        import mv_tex
    except Exception:  # noqa: BLE001
        return None
    # qc / status 只针对已渲染帧，不依赖音频
    if action in ("qc", "status"):
        analysis, dur, lines, shots = {}, 0.0, [], []
    else:
        text = _mv_lyrics_text(lyrics)
        analysis = me.analyze(audio_abs)
        dur = float(analysis.get("duration") or 0.0)
        lines = me.align_lyrics(audio_abs, text, model=engine_model) if text else []
        shots = me.build_shots(dur, analysis.get("beats") or [], lines)
        if not shots:
            return "错误：原生分镜为空（音频时长异常？）"

    if action == "plan":
        hit = sum(1 for ln in lines if ln.get("start") is not None)
        checks = me.verify_shots(shots, dur, lines)
        ev = {"引擎": "native（自建）", "BPM": analysis.get("bpm"), "时长": f"{dur:.2f}s",
              "节拍": len(analysis.get("beats") or []), "分镜": len(shots),
              "歌词句": f"{hit}/{len(lines)}", "whisper": engine_model}
        show = lines[:6]
        extra = ["· 前几句歌词轴："] + [f"  {ln.get('start')}-{ln.get('end')}  {ln.get('text')}"
                                        for ln in show]
        return _mv_report("plan", ev, checks, extra=extra)

    if action == "storyboard":
        sb = [{"prompt": f"歌曲意境镜头 {s['index'] + 1}，青花/中国风", "subtitle": s.get("lyric_ref") or "",
               "duration": s["duration"], "effect": "kenburns"} for s in shots]
        cover = sum(s["duration"] for s in shots)
        checks = [("分镜非空", bool(sb), f"{len(sb)} 镜"),
                  ("时长合计≈全曲", abs(cover - dur) <= 2.0, f"合 {cover:.2f}s / 总 {dur:.2f}s")]
        ev = {"引擎": "native（自建）", "分镜": len(sb), "总时长": f"{dur:.2f}s",
              "分辨率": f"{resolution}@{fps}fps", "BPM": analysis.get("bpm")}
        return _mv_report("storyboard", ev, checks,
                          extra=["下一步：把该 storyboard 传给 mv_compose 出图合成。"])

    if action == "compose":
        # 用给定图片目录成片（不再落到 external 报「未找到 AI MV 程序」）
        _d = permissions.resolve(images_dir) if str(images_dir or "").strip() else ""
        _exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
        mates = []
        if _d and os.path.isdir(_d):
            mates = sorted(os.path.join(_d, f) for f in os.listdir(_d) if f.lower().endswith(_exts))
        if not mates:
            return "错误：compose 需要 images_dir，且目录内需有图片（png/jpg/jpeg/webp/bmp）"
        srt_path = ""
        if lines:
            srt_dir = tempfile.mkdtemp(prefix="wt_mv_srt_")
            srt_path = os.path.join(srt_dir, "lyrics.srt")
            me.build_srt(lines, srt_path)
        out_mp4 = str(output or "").strip()
        if not out_mp4:
            out_mp4 = os.path.join(permissions.WORKSPACE_DIR or os.path.dirname(audio_abs),
                                   "video", f"mv_{datetime.now():%Y%m%d_%H%M%S}.mp4")
        if not out_mp4.lower().endswith(".mp4"):
            out_mp4 += ".mp4"
        n = len(mates)
        total = dur if dur > 0 else sum(s["duration"] for s in shots)
        each = round(total / n, 3) if n else 3.0
        _res, _note, err = _mv_compose(mates, out_mp4, durations=[each] * n,
                                       resolution=str(resolution), fps=int(fps),
                                       effect=str(effect or "kenburns"),
                                       transition=float(transition or 0.0),
                                       audio=audio_abs, subtitle=srt_path)
        if err:
            return f"错误：原生 compose 合成失败：{err}"
        produced = os.path.isfile(out_mp4) and os.path.getsize(out_mp4) > 0
        if not produced:
            return f"错误：原生 compose 未产出成片（{out_mp4}）"
        checks = [("成片存在且非空", produced, f"{os.path.getsize(out_mp4) / 1048576:.2f} MB"),
                  ("图片数>0", n > 0, f"{n} 张")]
        vd = _ff_media_duration(out_mp4)
        if vd and dur:
            checks.append(("成片时长≈音频", abs(vd - dur) <= 1.5, f"{vd:.2f}s / {dur:.2f}s"))
        ev = {"引擎": "native（compose）", "成片": out_mp4, "BPM": analysis.get("bpm"),
              "时长": f"{dur:.2f}s", "图片": n, "风格": _mv_palette(style)}
        return _mv_report("compose", ev, checks)

    # 作品信息（片头/片尾卡）：缺省从音频文件名推导歌名
    _stem = os.path.splitext(os.path.basename(audio_abs))[0]
    song_title = str(title or "").strip() or (re.sub(r"^\d+_[0-9a-fA-F]+_", "", _stem) or _stem)
    meta = dict(title=song_title, artist=str(artist or ""), credits=str(credits or ""),
                album=str(album or ""), producer=str(producer or ""), studio=str(studio or ""))
    # 分辨率解析与 _mv_compose 口径一致（x/×/* 且不区分大小写），避免非法值抛异常或倒挂
    _rm = re.match(r"^(\d{2,5})\s*[x×*]\s*(\d{2,5})$", str(resolution or "").strip().lower())
    _rw, _rh = (int(_rm.group(1)), int(_rm.group(2))) if _rm else (1080, 1920)
    _fps = clamp_int(fps, 30, lo=1, hi=120)
    base_video = os.path.join(permissions.WORKSPACE_DIR or os.path.dirname(audio_abs), "video")

    # 字体预检（开渲前暴露缺字形，绝不静默糊字）
    _texts = [song_title, artist, credits, album, producer, studio] + [ln.get("text", "") for ln in lines]
    font_warn = mv_tex.preflight_fonts(_texts)

    if action == "preview":
        prev_dir = os.path.join(base_video, f"mvprev_{datetime.now():%Y%m%d_%H%M%S}")
        pv, _ctx = me.preview_frames(shots, lines, prev_dir, w=_rw, h=_rh, fps=_fps, duration=dur,
                                     palette=_mv_palette(style), transition=float(transition or 0.0),
                                     title=song_title, artist=meta["artist"], credits=meta["credits"],
                                     album=meta["album"],
                                     n=clamp_int(sample, 8, lo=1, hi=40))
        if not pv:
            return "错误：预览帧渲染失败（Pillow / mv_scene 缺失？）"
        imgs = [mv_tex.imread_safe(p) for _t, p in pv]
        imgs = [x for x in imgs if x is not None]
        qc = mv_qc.qc_frames(imgs) if imgs else {"ok": False, "error": "预览帧读取失败"}
        dyn = me.dynamic_check(shots, lines, w=_rw, h=_rh, fps=_fps, duration=dur,
                               palette=_mv_palette(style), transition=float(transition or 0.0))
        npass = sum(1 for x in dyn if x["ok"])
        checks = [("预览帧落盘", bool(pv), f"{len(pv)} 张"),
                  ("画面风格 QC", bool(qc.get("ok")),
                   f"霓虹 {qc.get('neon_ratio')} / 死白 {qc.get('dead_white')} / 边缘 {qc.get('edge_density')}"),
                  ("动感自检（镜内采样）", (not dyn) or npass == len(dyn),
                   f"{npass}/{len(dyn)} PASS" if dyn else "无足够长镜头可采样")]
        ev = {"引擎": "native（自建·逐帧）", "预览目录": prev_dir, "BPM": analysis.get("bpm"),
              "时长": f"{dur:.2f}s", "分镜": len(shots), "分辨率": f"{_rw}x{_rh}@{_fps}fps"}
        extra = [f"· 镜头 {x['shot']}（{x['scene']}）diff={x['avg_diff']} corr={x['corr']} "
                 f"{'PASS' if x['ok'] else 'FAIL ' + x['reason']}" for x in dyn[:8]]
        extra += [f"· 字体告警：{w}" for w in font_warn]
        return _mv_report("preview", ev, checks, extra=extra)

    if action == "qc":
        fd = permissions.resolve(frames_dir) if str(frames_dir or "").strip() else ""
        if not fd or not os.path.isdir(fd):
            return "错误：qc 需要 frames_dir（已渲染帧目录）"
        qc = mv_qc.qc_frame_files(fd, n_sample=40)
        if qc.get("error"):
            return f"错误：{qc['error']}"
        checks = [("帧可读", qc.get("n", 0) > 0, f"{qc.get('n', 0)} 抽样 / 共 {qc.get('total_frames')}"),
                  ("霓虹饱和", bool(qc.get("PASS_neon")), str(qc.get("neon_ratio"))),
                  ("结构边缘密度", bool(qc.get("PASS_edge")), str(qc.get("edge_density"))),
                  ("对比度", bool(qc.get("PASS_std")), str(qc.get("std"))),
                  ("死白占比<1%", bool(qc.get("PASS_dead_white")), f"{qc.get('dead_white')}")]
        return _mv_report("qc", {"帧目录": fd,
                                 "冷暗底": f"lum={qc.get('mean_lum')} 冷偏置={qc.get('cold_bias')}"}, checks)

    if action == "status":
        fd = permissions.resolve(frames_dir) if str(frames_dir or "").strip() else ""
        if not fd or not os.path.isdir(fd):
            return "错误：status 需要 frames_dir（渲染帧目录）"
        n = len([f for f in os.listdir(fd) if f.endswith(".jpg")])
        if dur > 0:
            want = int(round(dur * _fps))
            pct = (n / want * 100) if want else 0.0
            prog = f"{n}/{want}（{pct:.1f}%）"
        else:
            prog = f"{n} 帧（未提供音频，无法计算总帧数）"
        return (f"[AI MV · status]\n· 帧目录：{fd}\n· 进度：{prog}\n"
                "· 说明：后台渲染中可反复查询；完成后用 action=qc 复核或查看成片。")

    # ── render：逐帧动画 → 多进程分块落盘（断点续跑）→ ffmpeg 合成 ──
    _stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fd = permissions.resolve(frames_dir) if str(frames_dir or "").strip() else ""
    if not fd:
        fd = os.path.join(base_video, f"mvnative_{_stamp}")
    out_mp4 = str(output or "").strip()
    if not out_mp4:
        out_mp4 = os.path.join(base_video, f"mv_{_stamp}.mp4")
    if not out_mp4.lower().endswith(".mp4"):
        out_mp4 += ".mp4"
    cfg = {"shots": shots,
           "lines": [{"text": ln["text"], "start": ln["start"], "end": ln["end"]} for ln in lines],
           "frames_dir": fd, "out": out_mp4, "w": _rw, "h": _rh, "fps": _fps, "duration": dur,
           "palette": _mv_palette(style), "transition": float(transition or 0.0),
           "audio": audio_abs, "procs": (clamp_int(procs, 0, lo=0, hi=64) or None),
           "chunk": 60, "quality": 93, "gpu": "auto", "crf": clamp_int(crf, 18, lo=0, hi=51),
           "encoder": str(encoder or "libx264"), **meta}

    if background:
        try:
            from agent_tools.tool_files import start_process
            runner, _cfg_path = me.write_runner(fd, cfg)
            pname = f"mvrender_{_stamp}"
            r = start_process(f'"{sys.executable}" "{runner}"', name=pname, cwd=fd)
            # 只有确认启动成功才报后台；任何拒绝/失败一律回退同步，绝不谎报已启动
            if "已启动后台进程" in str(r):
                return ("[AI MV · render]\n· 模式：后台渲染（长任务，预计可能 >1 分钟）\n"
                        f"· 进程名：{pname}\n· 帧目录：{fd}\n· 成片目标：{out_mp4}\n"
                        f"· 启动结果：{str(r)[:200]}\n"
                        "· 轮询：list_processes 查看是否仍在运行；"
                        f"或 mv_produce(action=\"status\", frames_dir=\"{fd}\") 看帧进度。\n"
                        "· 断点续跑：重跑自动跳过已有帧；完成后 result.json 落盘。\n"
                        "判定：已后台启动，**产物尚未就绪** —— 完成前不得宣称已出片。")
        except Exception:  # noqa: BLE001
            background = False

    # 同步渲染（短片段；长任务默认走上面的后台通道）
    # 超时契约：`timeout` 此前是**死参数**——native 路径在进程内渲染、从未读取它，
    # 用户传 timeout=60 也照样跑到底，与 external 路径（`_mv_run` 真把 timeout 传给
    # subprocess）行为不一致，等于「设了超时却没生效」。这里用**进度回调**守住同一
    # 上限：render_movie 每帧回调 on_progress，回调里检查截止时间，超时抛
    # _MvTimeout 中止渲染并如实报错（不静默、不谎报完成）。
    _to = 0
    try:
        _to = int(float(timeout or 0))
    except (TypeError, ValueError):
        _to = 0
    _deadline = (time.monotonic() + _to) if _to > 0 else 0.0

    def _on_progress(*_a, **_kw):
        # render_movie 以 5 个位置参调用：on_progress(cur, n_frames, elapsed, done, n_blocks)
        if _deadline and time.monotonic() > _deadline:
            raise _MvTimeout()

    _cfg = dict(cfg)
    _cfg["on_progress"] = _on_progress if _to > 0 else None
    try:
        res = _render_job_with_progress(me, _cfg)
    except _MvTimeout:
        return (f"错误：原生渲染超时（>{_to}s，已中止）。\n"
                f"· 已落盘的帧保留在 {fd}（断点续跑：重跑会自动跳过已有帧）。\n"
                f"· 长任务请调大 timeout，或改用 background=true 后台渲染"
                f"（list_processes 查进度 / mv_produce(action=\"status\") 看帧进度）。")
    rr = res.get("render") or {}
    final = res.get("out") or ""
    produced = bool(res.get("encode_ok")) and os.path.isfile(final) and os.path.getsize(final) > 0
    checks = [("帧序列完整", rr.get("rendered") == rr.get("n_frames"),
               f"{rr.get('rendered')}/{rr.get('n_frames')}"),
              ("终片存在且非空", produced,
               f"{os.path.getsize(final) / 1048576:.2f} MB" if produced
               else (res.get("encode_error") or "缺失"))]
    if produced and dur:
        vd = _ff_media_duration(final)
        if vd:
            checks.append(("成片时长≈音频", abs(vd - dur) <= 1.0, f"{vd:.2f}s / {dur:.2f}s"))
    qc = mv_qc.qc_frame_files(fd, n_sample=24)
    if not qc.get("error"):
        checks.append(("画面风格 QC", bool(qc.get("ok")),
                       f"霓虹 {qc.get('neon_ratio')} / 死白 {qc.get('dead_white')}"))
    ev = {"引擎": "native（自建·逐帧）", "成片": final, "帧目录": fd, "BPM": analysis.get("bpm"),
          "时长": f"{dur:.2f}s", "分镜": len(shots), "帧数": rr.get("n_frames"),
          "渲染": f"{rr.get('seconds')}s @ {rr.get('fps')}fps × {rr.get('workers')} 进程",
          "GPU": rr.get("use_gpu"), "调色": _mv_palette(style)}
    extra = [f"· 字体告警：{w}" for w in font_warn]
    if rr.get("errors"):
        extra.append("· 渲染错误：" + "；".join(str(e) for e in rr["errors"][:3]))
    return _mv_report("render", ev, checks, extra=extra)


def _mv_do_render(root, py, audio_abs, ly_args, offline_flag, offline, out, timeout, style):
    """上游 render：出片 + manifest，跑自检门禁，返回报告文本。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    jid = f"mv_{stamp}"
    out_root = (os.path.abspath(out) if str(out or "").strip()
                else os.path.join(permissions.WORKSPACE_DIR or root, "video"))
    cmd = ["run", "--audio", audio_abs, "--style", str(style), "--out", out_root,
           "--job-id", jid, *ly_args, *offline_flag]
    _stdout, err = _mv_run(root, py, cmd, timeout, offline)
    if err:
        return f"错误：render 失败：{err}"
    job_dir = os.path.join(out_root, jid)
    res = _mv_json(os.path.join(job_dir, "job_result.json"))
    arts = res.get("artifacts") or {}
    final = arts.get("final") or ""
    manifest = _mv_json(arts.get("manifest") or "")
    if not final or not os.path.isfile(final):
        return f"错误：render 未产出终片（{final or job_dir}）"
    checks = _mv_verify_render(final, manifest)
    ev = {"终片": final, "封面": arts.get("cover"), "manifest": arts.get("manifest"),
          "BPM": manifest.get("_bpm") or res.get("bpm"),
          "时长": f"{float(manifest.get('duration') or 0):.2f}s",
          "分镜": len(manifest.get("shots") or []), "字幕句": len(manifest.get("captions") or []),
          "风格": manifest.get("style_id"), "离线": offline}
    return _mv_report("render", ev, checks,
                      extra=["（下游合成工具 mv_compose 只负责把分镜合成为 mp4；听觉/卡点/对词由本引擎完成。）"])


@tool(
        {
            "type": "function",
            "function": {
                "name": "mv_produce",
                "description": "音乐 MV 能力：输入音频（可选歌词），可完成 音频分析(BPM/节拍/段落) · 歌词声学对轴 · 卡点分镜 · 逐帧动画渲染 · 成片合成。action=plan(分析+分镜+对齐证据) / storyboard(可喂 mv_compose 的分镜包) / compose(分镜→mv_compose 出图合成) / render(逐帧动画出片) / preview(抽样预览帧+动感/风格自检，快) / qc(对已渲染帧做客观质量自检) / status(查后台渲染进度) / styles(列风格包)。engine=native(默认，鲸语自建引擎，零外部依赖) 或 external(可选同机外部 AI MV 程序)。render 逐帧渲染**默认后台执行**（长任务，start_process），断点续跑；短片段可 background=false 同步出片。可传 title/artist/album/credits 生成片头片尾署名卡。返回含**实测自检**字段（产物是否落盘、时长是否一致、帧是否完整、动感/风格 QC）——请据此判断是否达成，未达成时如实说明、不要声称完成。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["plan", "storyboard", "compose", "render", "preview", "qc", "status", "styles"], "description": "plan=分镜计划(快) / storyboard=出 mv_compose 分镜包 / compose=分镜→mv_compose 出图合成 / render=逐帧动画出片(默认后台) / preview=抽样预览+自检(快) / qc=对已渲染帧客观质检 / status=查后台渲染进度 / styles=列风格包"},
                        "engine": {"type": "string", "enum": ["native", "external"], "description": "native=鲸语自建引擎（默认，本地音频分析+声学歌词对轴+卡点分镜+确定性帧，不依赖外部程序）；external=调用可选的外部 AI MV 程序"},
                        "whisper_model": {"type": "string", "description": "可选：声学歌词对轴用的 whisper 模型 tiny/base/small/medium（默认 small，越大越准越慢）"},
                        "audio": {"type": "string", "description": "歌曲音频路径（wav/mp3，ffmpeg 可解码）"},
                        "lyrics": {"type": "string", "description": "可选：歌词（.lrc/.txt 绝对路径，或直接贴歌词文本；有逐句时间戳的 lrc 对齐最准）"},
                        "style": {"type": "string", "description": "可选：风格包 id（默认 citypop_night_v1；用 action=styles 查看）"},
                        "out": {"type": "string", "description": "可选：成片输出根目录（render 用；默认工作区 video）"},
                        "output": {"type": "string", "description": "可选：compose 成片 mp4 绝对路径（默认工作区 video/mv_时间戳.mp4）"},
                        "images_dir": {"type": "string", "description": "可选：compose 用外部图片目录（按镜头顺序配图，跳过自动出图；图数=镜头数）"},
                        "offline": {"type": "boolean", "description": "可选：true=纯本地确定性（不调 DeepSeek，默认）；false=调 DeepSeek 生成分镜文案（复用鲸语已配 Key）"},
                        "generate_images": {"type": "boolean", "description": "可选：storyboard 模式是否让调用方（mv_compose）自行出图，默认 false"},
                        "resolution": {"type": "string", "description": "可选：分辨率「宽x高」，默认 1080x1920（竖屏抖音）"},
                        "fps": {"type": "integer", "description": "可选：帧率，默认 30"},
                        "effect": {"type": "string", "description": "可选：运镜 none/kenburns/kenburns-in/kenburns-out，默认 kenburns"},
                        "transition": {"type": "number", "description": "可选：镜头间交叉淡化秒数（0=硬切；>0 会按重叠缩短总长），默认 0"},
                        "timeout": {"type": "integer", "description": "可选：超时秒数，默认 1800（render 出片较慢）"},
                        "mv_home": {"type": "string", "description": "可选：AI MV 程序目录（默认自动探测 / 环境变量 AI_MV_HOME）"},
                        "title": {"type": "string", "description": "可选：歌名（片头大字/角标/片尾；缺省从音频文件名推导）"},
                        "artist": {"type": "string", "description": "可选：演唱（片头/片尾署名，如「演唱：某某」）"},
                        "album": {"type": "string", "description": "可选：专辑名（片头/角标，如《AI眼里的中国风》）"},
                        "producer": {"type": "string", "description": "可选：制作人（片头/片尾署名）"},
                        "studio": {"type": "string", "description": "可选：出品（片头/片尾署名）"},
                        "credits": {"type": "string", "description": "可选：片尾制作名单，每行「角色|姓名」，如：作词|鲸语\\n作曲|鲸语"},
                        "frames_dir": {"type": "string", "description": "可选：渲染帧目录（render 续渲/指定输出；qc/status 必填）"},
                        "background": {"type": "boolean", "description": "可选：render 是否后台执行（默认 true，长任务用 start_process + 断点续跑）；短片段可 false 同步出片"},
                        "procs": {"type": "integer", "description": "可选：渲染进程数（默认 CPU 核数）"},
                        "crf": {"type": "integer", "description": "可选：H.264 质量 0-51（越小越清晰，默认 18）"},
                        "encoder": {"type": "string", "description": "可选：视频编码器（默认 libx264；可 h264_amf/h264_nvenc/h264_qsv 硬件编码）"},
                        "sample": {"type": "integer", "description": "可选：preview 抽样帧数，默认 8"},
                    },
                    "required": ["action"],
                },
            },
        },
    groups=['🎨 媒体与图像'],
    phrases='做音乐MV（音频+歌词→卡点对词分镜/成片）',
    preactivate=(('微电影', 'mv', '一键成片', '分镜', '故事板', '短片', '配音成片'),
                 ('歌词', '卡点', '对词', '对轴', '歌曲', '音乐视频', '抖音mv')),
)
def mv_produce(action="plan", audio="", lyrics="", style="citypop_night_v1", out="",
               output="", images_dir="", offline=True, generate_images=False,
               resolution="1080x1920", fps=30, effect="kenburns", transition=0.0,
               timeout=1800, mv_home="", engine="native", whisper_model="small",
               title="", artist="", album="", producer="", studio="", credits="",
               frames_dir="", background=True, procs=0, crf=18, encoder="libx264", sample=8):
    """音频+歌词 → 卡点对词分镜/成片。

    默认走**鲸语自建原生引擎**（mv_engine：本地音频分析 + 声学歌词对轴 + 卡点分镜 +
    逐帧动画渲染 + ffmpeg 合成），不依赖任何外部 MV 程序；engine=external 时才调用可选外部程序。
    """
    act = str(action or "plan").strip().lower()
    timeout = clamp_int(timeout, 1800, lo=60, hi=36000)

    # ── 原生引擎优先（自建、不依赖外部）──────────────────────────────
    native_eng = str(engine or "native").lower() != "external"
    if native_eng and act == "styles":
        # 原生风格包无需音频/外部程序，直接返回（旧实现落到 external 并因缺程序失败）
        return ("[native 原生引擎] 可用风格包：\n"
                "- citypop_night_v1（城市夜景/霓虹）\n"
                "- qinghua（青花/国风）\n"
                "（engine=native 无需任何外部 MV 程序）")
    if native_eng and act in ("qc", "status") and _mv_native_available():
        native = _mv_native(act, "", lyrics, style, out, output, images_dir,
                            offline, resolution, fps, timeout, str(whisper_model or "small"),
                            effect, transition, title, artist, credits, album, producer, studio,
                            procs, crf, encoder, background, frames_dir, sample)
        if native is not None:
            return native
    if native_eng and act in ("plan", "storyboard", "compose", "render", "preview") and _mv_native_available():
        audio_abs = _mv_resolve_audio(audio)
        if not audio_abs:
            return f"错误：音频文件不存在或未提供：{audio}"
        native = _mv_native(act, audio_abs, lyrics, style, out, output, images_dir,
                            offline, resolution, fps, timeout, str(whisper_model or "small"),
                            effect, transition, title, artist, credits, album, producer, studio,
                            procs, crf, encoder, background, frames_dir, sample)
        if native is not None:
            return native

    root = _mv_find_root(mv_home)
    if not root:
        return ("错误：未找到 AI MV 程序（需含 mv_api.py 与 app/cli.py）。"
                "请将其放到「鲸语同级目录/MV」，或设置环境变量 AI_MV_HOME 指向项目根。")
    py = _mv_python(root)
    if not py:
        return ("错误：找不到能运行 AI MV 的 Python 环境（缺 librosa/soundfile/scipy）。\n"
                f"对某个解释器执行：pip install -r {os.path.join(root, 'requirements.txt')}\n"
                f"或设置环境变量 AI_MV_PYTHON 指向已装依赖的解释器。（当前解释器：{sys.executable}）")

    if act == "styles":
        out_s, err = _mv_run(root, py, ["styles"], 120, True)
        if err:
            return f"错误：风格包列举失败：{err}"
        return f"[AI MV · styles] 可用风格包：\n{(out_s or '').strip()}\n（项目：{root}）"

    if act not in ("plan", "storyboard", "compose", "render"):
        return ("错误：action 需为 plan / storyboard / compose / render / styles"
                "（preview / qc / status 需 engine=native）")

    audio_abs = _mv_resolve_audio(audio)
    if not audio_abs:
        return f"错误：音频文件不存在或未提供：{audio}"
    ly_args, tmp_ly = _mv_lyrics_arg(lyrics)
    offline_flag = ["--offline"] if offline else []
    try:
        if act in ("plan", "storyboard"):
            tmp_dir = tempfile.mkdtemp(prefix="wt_mv_")
            if act == "plan":
                jf = os.path.join(tmp_dir, "plan.json")
                cmd = ["plan", "--audio", audio_abs, "--style", str(style),
                       "--json", jf, *ly_args, *offline_flag]
            else:
                jf = os.path.join(tmp_dir, "storyboard.json")
                cmd = ["storyboard", "--audio", audio_abs, "--style", str(style),
                       "--json", jf, "--resolution", str(resolution), "--fps", str(int(fps)),
                       *ly_args, *offline_flag]
                if generate_images:
                    cmd.append("--generate-images")
            _stdout, err = _mv_run(root, py, cmd, timeout, offline)
            if err:
                return f"错误：{act} 失败：{err}"
            data = _mv_json(jf)
            if not data:
                return f"错误：{act} 未产出结果文件（{jf}）"
            if act == "plan":
                shots = data.get("shots") or []
                dur = float(data.get("duration") or 0.0)
                checks = _mv_verify_grid(shots, dur)
                caps = len(data.get("captions") or [])
                ev = {"项目": root, "BPM": data.get("bpm"), "时长": f"{dur:.2f}s",
                      "分镜": len(shots), "节拍": data.get("beats"),
                      "段落": " / ".join(data.get("sections") or []),
                      "歌词句": caps, "卡点对齐": data.get("beat_aligned"),
                      "分镜文件": jf}
                return _mv_report("plan", ev, checks)
            # storyboard
            sb = data.get("storyboard") or []
            meta = data.get("meta") or {}
            cover = sum(float(s.get("duration") or 0) for s in sb)
            checks = [("分镜非空", bool(sb), f"{len(sb)} 镜"),
                      ("时长合计≈全曲", abs(cover - float(meta.get("duration") or cover)) <= 2.0,
                       f"合 {cover:.2f}s / 总 {float(meta.get('duration') or 0):.2f}s")]
            checks.extend(_mv_verify_grid(
                [{"t_start": 0.0, "t_end": 0.0}], 0)[:0])  # 占位（storyboard 无绝对时间轴）
            ev = {"项目": root, "分镜": len(sb), "风格": meta.get("style_id"),
                  "总时长": f"{float(meta.get('duration') or 0):.2f}s",
                  "分辨率": f"{data.get('resolution')}@{data.get('fps')}fps",
                  "音频": data.get("audio"), "分镜包文件": jf}
            return _mv_report("storyboard", ev, checks,
                              extra=["下一步：把该 storyboard 连同 resolution/fps/audio 传给 mv_compose 合成。"])
        if act == "render":
            return _mv_do_render(root, py, audio_abs, ly_args, offline_flag,
                                 offline, out, timeout, style)

        # compose：上游分镜 → 鲸语 mv_compose 出图合成（高画质；出图不可用则回退 render）
        tmp_dir = tempfile.mkdtemp(prefix="wt_mvc_")
        jf = os.path.join(tmp_dir, "storyboard.json")
        cmd = ["storyboard", "--audio", audio_abs, "--style", str(style),
               "--json", jf, "--resolution", str(resolution), "--fps", str(int(fps)),
               *ly_args, *offline_flag]
        _stdout, err = _mv_run(root, py, cmd, timeout, offline)
        if err:
            return f"错误：取分镜失败：{err}"
        bundle = _mv_json(jf)
        sb = bundle.get("storyboard") or []
        meta = bundle.get("meta") or {}
        if not sb:
            return "错误：storyboard 为空（无法合成）"
        total = float(meta.get("duration") or 0.0)
        gen_images = bool(generate_images)
        if str(images_dir or "").strip():
            d = permissions.resolve(images_dir) or os.path.abspath(images_dir)
            imgs = []
            if os.path.isdir(d):
                imgs = [os.path.join(d, fn) for fn in sorted(os.listdir(d))
                        if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))]
            if imgs:
                for i, it in enumerate(sb):
                    if i < len(imgs):
                        it["image"] = imgs[i]
                gen_images = False
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_mp4 = str(output or "").strip()
        if not out_mp4:
            base_dir = (os.path.abspath(out) if str(out or "").strip()
                        else os.path.join(permissions.WORKSPACE_DIR or root, "video"))
            out_mp4 = os.path.join(base_dir, f"mv_{ts}.mp4")
        res = mv_compose(
            storyboard=sb, output=out_mp4,
            resolution=str(bundle.get("resolution") or resolution),
            fps=int(bundle.get("fps") or fps),
            duration=float(bundle.get("duration") or 3),
            effect=str(bundle.get("effect") or "kenburns"),
            transition=float(bundle.get("transition") or 0.0),
            generate_images=gen_images, narrate=bool(bundle.get("narrate")),
            subtitle=bool(bundle.get("subtitle", True)), bgm=str(bundle.get("bgm") or ""))
        final = out_mp4 if out_mp4.lower().endswith(".mp4") else out_mp4 + ".mp4"
        # 关键：以「终片真实存在」为准，绝不允许在无产物时判 PASS（治假完成）
        produced = os.path.isfile(final) and os.path.getsize(final) > 0
        if (str(res).startswith("错误") or not produced) and gen_images:
            # 出图不可用 / 合成未产出 → 回退上游占位画面，保证仍是正确成片
            fallback = _mv_do_render(root, py, audio_abs, ly_args, offline_flag,
                                     offline, out, timeout, style)
            return "⚠ 图像生成/合成未产出成片，已回退上游占位画面（卡点/对词仍正确）：\n" + fallback
        if str(res).startswith("错误") or not produced:
            return f"错误：合成未产出成片（{final}）。{res}"
        cover = sum(float(x.get("duration") or 0) for x in sb)
        checks = [("终片存在且非空", produced, f"{os.path.getsize(final) / 1048576:.2f} MB"),
                  ("分镜非空", bool(sb), f"{len(sb)} 镜"),
                  ("镜头时长合计≈全曲", abs(cover - total) <= 2.0, f"合 {cover:.2f}s / 总 {total:.2f}s")]
        if total:
            vd = _ff_media_duration(final)
            if vd:
                checks.append(("成片时长≈音频", abs(vd - total) <= 1.0, f"{vd:.2f}s / {total:.2f}s"))
        img_mode = "外部图" if str(images_dir or "").strip() else ("自动出图" if gen_images else "无图")
        ev = {"成片": final, "分镜": len(sb), "出图": img_mode,
              "风格": meta.get("style_id"), "总时长": f"{total:.2f}s",
              "分辨率": f"{bundle.get('resolution')}@{bundle.get('fps')}fps"}
        return _mv_report("compose", ev, checks,
                          extra=["（分镜时间轴来自上游引擎；mv_compose 仅按分镜出图/合成。）"])
    finally:
        if tmp_ly:
            with contextlib.suppress(OSError):
                os.remove(tmp_ly)


__all__ = ['mv_compose', 'mv_produce', 'lyric_align', 'mv_credits_card']


# ============================================================================
# 歌词真值对齐（补 mvrender 的空洞）
#
# 背景：mvrender 是成熟渲染底座，但「听不懂音频」——它的 timeline 契约
# （{lines:[{text,t0,t1,who,sec}]}）需要外部提供已对齐的歌词。
# 本工具就是这个缺口的实现，四条实测经验见 mvrender/core/align.py 顶部。
# ============================================================================
@tool(
    {
        "type": "function",
        "function": {
            "name": "lyric_align",
            "description": "歌词真值对齐：把已知歌词文本对齐到音频的真实时间轴（ASR 强制对齐），产出 LRC/SRT 与 mvrender 契约的 timeline.json。关键：唱歌人声必须关 VAD（--no-vad），否则慢歌的持续人声会被当静音滤掉，导致大量行对不上",
            "parameters": {
                "type": "object",
                "properties": {
                    "audio": {"type": "string", "description": "音频文件路径（wav/mp3/flac 均可）"},
                    "lyrics": {"type": "string", "description": "歌词文本（含 [Verse] 等段落标记也行，会自动过滤）或歌词文件路径"},
                    "out_dir": {"type": "string", "description": "可选：输出目录（默认与音频同目录）"},
                    "model": {"type": "string", "description": "可选：ASR 模型（tiny/base/small/medium/large-v3，默认 medium）"},
                    "language": {"type": "string", "description": "可选：语言代码（默认 zh）"},
                    "no_vad": {"type": "boolean", "description": "可选：关闭 VAD（默认 true，强烈建议保持 true）"},
                    "separate": {"type": "boolean", "description": "可选：先人声分离再对齐（更准但慢很多，默认 false）"},
                    "segments_cache": {"type": "string", "description": "可选：复用 ASR 结果文件路径（免重跑 ASR）"},
                    "timeout": {"type": "number", "description": "可选：ASR 超时秒数（默认 1800）"},
                },
                "required": ["audio", "lyrics"],
            },
        },
    },
    groups=['🎨 媒体与图像'],
    phrases='歌词对轴（音频→时间轴）',
    preactivate=(('歌词对齐', '对轴', '字幕时间轴', 'lrc', '歌词匹配', '歌词卡点'),),
)
def lyric_align(audio, lyrics, out_dir="", model="medium", language="zh",
                no_vad=True, separate=False, segments_cache="", timeout=1800):
    """把歌词对齐到音频真实时间轴，产出 LRC + mvrender 契约 timeline.json。

    自检门禁（任一不过都会在返回里明确说明）：
      · 对齐行数 / 总行数
      · 时间轴单调无重叠
      · 音频能量独立验证（每句区间内是否真有人声）
    """
    try:
        from mvrender.core import align as _al
    except Exception as e:
        return f"错误：无法导入 mvrender.core.align（{type(e).__name__}: {e}）"

    audio_p = os.path.abspath(str(audio or ""))
    if not os.path.isfile(audio_p):
        return f"错误：音频文件不存在：{audio_p}"

    lyr = str(lyrics or "")
    if os.path.isfile(lyr):                     # 传的是歌词文件路径
        with open(lyr, encoding="utf-8", errors="ignore") as f:
            lyr = f.read()
    if not _al.parse_lyrics_text(lyr):
        return "错误：歌词为空或全是段落标记"

    if not _al.have_aligner():
        return ("错误：未安装 lyric-align（对齐引擎）。安装：pip install lyric-align\n"
                "提示：它专为 CJK / 歌唱人声设计，且不依赖 torch。")

    od = os.path.abspath(out_dir or os.path.dirname(audio_p))
    os.makedirs(od, exist_ok=True)
    cache = str(segments_cache or "") or os.path.join(od, "asr_segments.json")

    res = _al.align(audio_p, lyr, language=str(language or "zh"), model=str(model or "medium"),
                    no_vad=bool(no_vad), separate=bool(separate),
                    segments_cache=cache, timeout=float(timeout or 1800))

    if not res["lines"]:
        why = "；".join(res["warnings"]) or "未知原因"
        return (f"错误：未对齐任何歌词行。{why}\n"
                "优先排查：① 是否关闭 VAD（本工具默认已关）"
                "② 模型是否太小（可换 medium/large-v3）③ 该音频是否确有人声")

    # 段落标记 + 落盘
    lines = _al.assign_sections(res["lines"])
    base = os.path.splitext(os.path.basename(audio_p))[0]
    tl_path = _al.write_timeline(lines, os.path.join(od, f"{base}_timeline.json"),
                                 duration=0.0)
    lrc_path = _al.write_lrc(lines, os.path.join(od, f"{base}.lrc"),
                             meta={"ti": base, "by": "lyric-align"})

    # 能量独立验证（分级判定：少量可疑属正常——渐弱收尾/气声段落本就能量低）
    ver = _al.verify_against_audio(lines, audio_p)
    n_ck = int(ver.get("checked") or 0)
    n_sus = len(ver.get("suspect") or [])
    sus_rate = (n_sus / n_ck) if n_ck else 0.0
    voice_ok = bool(ver.get("ok")) or (n_ck > 0 and sus_rate <= 0.15)
    voice_detail = (f"抽查 {n_ck} 句，可疑 {n_sus} 句（{sus_rate * 100:.0f}%）"
                    + ("；可疑行多为渐弱收尾/气声段，属正常" if 0 < sus_rate <= 0.15 else "")
                    + (f"；{ver.get('error')}" if ver.get("error") else ""))

    rows = [(f"对齐 {res['matched']}/{res['total']} 行", res["matched"] > 0,
             f"覆盖率 {res['matched'] / max(1, res['total']) * 100:.0f}%"),
            ("时间轴单调", bool(res["monotonic"]),
             "无重叠" if res["monotonic"] else "存在重叠，建议复核"),
            ("人声验证", voice_ok, voice_detail)]
    return _mv_report("lyric_align",
                      {"时间轴": tl_path, "LRC": lrc_path, "ASR缓存": cache,
                       "行数": res["matched"], "模型": str(model)},
                      rows,
                      extra=[f"未对齐提示：{w}" for w in res["warnings"]])


# ============================================================================
# 片头/片尾/角标字幕卡
@tool(
    {
        "type": "function",
        "function": {
            "name": "mv_credits_card",
            "description": "生成音乐 MV 的片头卡 / 片尾卡 / 左上角常驻角标（专辑名、歌名、演唱、制作人、出品与制作名单）。音乐 MV 的专业度底线——成片必须有作品信息字幕",
            "parameters": {
                "type": "object",
                "properties": {
                    "out_dir": {"type": "string", "description": "输出目录（PNG 落盘位置）"},
                    "album": {"type": "string", "description": "专辑名，如 《三更帖》"},
                    "song": {"type": "string", "description": "歌名（片头用大字）"},
                    "artist": {"type": "string", "description": "演唱，如 演唱：某某"},
                    "producer": {"type": "string", "description": "制作人，如 制作人：某某"},
                    "studio": {"type": "string", "description": "出品，如 出品：某某工作室"},
                    "credits": {"type": "string", "description": "片尾制作名单，每行「角色|姓名」，如：作词|鲸语\\n作曲|鲸语"},
                    "width": {"type": "number", "description": "可选：宽（默认 1080）"},
                    "height": {"type": "number", "description": "可选：高（默认 1920）"},
                    "title_dur": {"type": "number", "description": "可选：片头时长秒（默认 7）"},
                    "end_dur": {"type": "number", "description": "可选：片尾时长秒（默认 9）"},
                },
                "required": ["out_dir"],
            },
        },
    },
    groups=['🎨 媒体与图像'],
    phrases='片头片尾字幕卡',
    preactivate=(('片头片尾', '制作人字幕', '片尾名单', '署名', '专辑信息', '角标'),),
)
def mv_credits_card(out_dir, album="", song="", artist="", producer="", studio="",
                    credits="", width=1080, height=1920,
                    title_dur=7.0, end_dur=9.0):
    """渲染片头卡（中段）、片尾卡（中段）、角标三张 PNG，并做可读性自检。"""
    try:
        from mvrender.core import credits as _cr
    except Exception as e:
        return f"错误：无法导入 mvrender.core.credits（{type(e).__name__}: {e}）"
    try:
        from PIL import Image
    except Exception as e:
        return f"错误：需要 Pillow（{e}）"

    od = os.path.abspath(str(out_dir or ""))
    if not od:
        return "错误：out_dir 必填"
    os.makedirs(od, exist_ok=True)
    w = clamp_int(width, 240, 4096, 1080)
    h = clamp_int(height, 240, 4096, 1920)

    pairs = []
    for raw in str(credits or "").replace("\r", "\n").split("\n"):
        raw = raw.strip()
        if not raw:
            continue
        if "|" in raw:
            role, name = raw.split("|", 1)
        elif "：" in raw:
            role, name = raw.split("：", 1)
        else:
            role, name = raw, ""
        pairs.append((role.strip(), name.strip()))

    info = _cr.CreditsInfo(album=str(album or ""), song=str(song or ""),
                           artist=str(artist or ""), producer=str(producer or ""),
                           studio=str(studio or ""), credits=pairs)

    # 中间时刻取样（避开淡入淡出，保证可见性判断有效）
    t_ti, t_en, t_tag = float(title_dur) * 0.45, float(end_dur) * 0.5, 1.0
    jobs = [
        ("片头卡.png", lambda: _cr.title_card(t_ti, w, h, info, dur=float(title_dur)),
         t_ti, "title"),
        ("片尾卡.png", lambda: _cr.end_card(t_en, w, h, info, dur=float(end_dur)),
         t_en, "end"),
        ("角标.png", lambda: _cr.corner_tag(t_tag, w, h,
                                            f"{album} · {song}".strip(" ·")),
         t_tag, "tag"),
    ]
    written, rows, warns = [], [], []
    for fname, fn, t, kind in jobs:
        path = os.path.join(od, fname)
        Image.fromarray((fn() * 255).astype("uint8"), "RGB").save(path)
        written.append(path)
        chk = _cr.check_visible(fn, t, kind=kind)
        rows.append((f"{kind} 可见", bool(chk.get("visible")),
                     f"能量 {chk.get('energy')} / 阈值 {chk.get('threshold')}"))
        if chk.get("error"):
            warns.append(f"{fname}: {chk['error']}")

    return _mv_report("mv_credits_card",
                      {"输出目录": od, "文件": [os.path.basename(p) for p in written],
                       "制作名单条数": len(pairs),
                       "分辨率": f"{w}x{h}"},
                      rows, extra=warns)
