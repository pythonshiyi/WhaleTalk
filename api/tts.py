"""语音合成域：SAPI / Edge / Piper 合成、Piper 下载与安装引导、音色枚举

P1-1 迁出：原 api_server.py 第 5274-5751 行；api_server 端显式 re-export，
外部仍可经 api_server.<name> / api_server._Handler 访问。本模块内对 api_server 模块级
全局（路径、开关、日志器、其它 helper）一律经 `_s.<NAME>` 在调用期读取——测试
monkeypatch api_server.X 依然生效；区域内部互相引用的名保持本地。
"""
from __future__ import annotations

import api_server as _s


_TTS_SEM = _s.threading.Semaphore(2)  # 合成并发上限：短句高频场景防线程风暴
_TTS_SENTENCE_MAX = 200            # 单次合成文本上限（分句后超长再切）


def _voice_cfg():
    """读取规范化 voice_config（缺失字段用默认值兜底）。"""
    import config_utils
    try:
        vc = config_utils.load_config().get("voice_config") or {}
    except Exception:
        vc = {}
    if not isinstance(vc, dict):
        vc = {}
    mode = str(vc.get("auto_mode") or "off")
    eng = str(vc.get("engine") or "auto").strip().lower()
    out = {
        "auto_mode": mode if mode in ("off", "sentence", "full") else "off",
        "rate": max(-10, min(10, int(vc.get("rate") or 0))) if str(vc.get("rate") or 0).lstrip("-").isdigit() else 0,
        "volume": max(0, min(100, int(vc.get("volume") or 100))),
        "voice": str(vc.get("voice") or "").strip()[:80],
        "engine": eng if eng in ("auto", "sapi", "edge", "piper") else "auto",
        "piper_voice": str(vc.get("piper_voice") or "zh_CN-chaowen-medium").strip()[:80],
    }
    return out


_MD_STRIP_PATTERNS = [
    (_s.re.compile(r"```.*?```", _s.re.S), " "),           # 代码块整段跳过
    (_s.re.compile(r"`([^`]*)`"), r"\1"),               # 行内代码留内容
    (_s.re.compile(r"!\[[^\]]*\]\([^)]*\)"), " "),      # 图片
    (_s.re.compile(r"\[([^\]]*)\]\([^)]*\)"), r"\1"),   # 链接留文字
    (_s.re.compile(r"[#*_~>|]+"), " "),                 # 标题/强调/表格符号
    (_s.re.compile(r"^\s*[-+*]\s+", _s.re.M), ""),         # 列表符
    (_s.re.compile(r"\s{2,}"), " "),
]


def _tts_clean_text(t):
    """朗读前清洗 Markdown：代码块跳过、链接只读文字、去掉强调与表格符号。"""
    s = str(t or "")
    for pat, rep in _s._MD_STRIP_PATTERNS:
        s = pat.sub(rep, s)
    return _s.re.sub(r"\n{2,}", "\n", s).strip()


def _split_sentences(t, limit=_TTS_SENTENCE_MAX):
    """按中英句末标点切句，短句合并、超长硬切，供逐句流式朗读。"""
    raw = _s.re.split(r"(?<=[。！？；!?\n])\s*", str(t or ""))
    out = []
    buf = ""
    for seg in raw:
        seg = seg.strip()
        if not seg:
            continue
        cand = f"{buf}{seg}"
        if len(cand) <= limit:
            buf = cand
            continue
        if buf:
            out.append(buf)
        while len(seg) > limit:  # 无标点超长句硬切
            cut = seg.rfind("，", 0, limit)
            cut = cut + 1 if cut > 20 else limit
            out.append(seg[:cut].strip())
            seg = seg[cut:]
        buf = seg.strip()
    if buf.strip():
        out.append(buf.strip())
    return [s for s in out if s]


def _synthesize_sapi(text, path, rate=0, volume=100, voice=""):
    """SAPI 合成 WAV 文件（独立实现：带音量/音色，不进播放注册表）。"""
    import pythoncom
    import win32com.client

    result = {"err": None}

    def _go():
        pythoncom.CoInitialize()
        stream = None
        try:
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            speaker.Rate = max(-10, min(10, int(rate)))
            speaker.Volume = max(0, min(100, int(volume)))
            import deepseek_client as _dc

            _dc._sapi_pick_voice(speaker, voice)
            stream = win32com.client.Dispatch("SAPI.SpFileStream")
            stream.Open(path, 3)  # SSFMCreateForWrite
            speaker.AudioOutputStream = stream
            speaker.Speak(str(text)[:4000])
        except Exception as e:
            result["err"] = e
        finally:
            if stream is not None:
                try:
                    stream.Close()
                except Exception:
                    pass
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass

    thd = _s.threading.Thread(target=_go, daemon=True)
    thd.start()
    thd.join(timeout=max(30.0, len(text) * 0.12))
    if thd.is_alive():
        return "合成超时"
    if result["err"]:
        return str(result["err"])
    try:
        if _s.os.path.getsize(path) < 200:
            return "合成结果为空（系统可能缺少语音包）"
    except OSError:
        return "合成输出缺失"
    return ""


def _synthesize_edge(text, path_mp3, rate=0, volume=100, voice=""):
    """edge-tts 合成 MP3（直接调用 edge_tts 库，避免 pythonw/打包 exe 子进程与超时问题）。"""
    v = str(voice or "").strip() or "zh-CN-XiaoxiaoNeural"
    try:
        import edge_tts
    except Exception as e:
        return f"edge-tts 不可用: {e}"
    try:
        comm = edge_tts.Communicate(
            text,
            v,
            rate=f"{int(rate) * 10:+d}%",
            volume=f"{max(0, min(100, int(volume) - 100)):+d}%",
        )
        # save 是协程；请求线程内无运行中的事件循环，可安全 asyncio.run。
        # 超时随文本长度放宽（短句秒回；长文不因 25s 固定阈值误判而回退 SAPI）。
        _s.asyncio.run(_s.asyncio.wait_for(comm.save(path_mp3), timeout=max(30, len(text) * 0.05)))
    except Exception as e:
        try:
            _s.os.remove(path_mp3)
        except OSError:
            pass
        return f"edge-tts 调用失败: {e}"
    try:
        if _s.os.path.getsize(path_mp3) > 500:
            return ""
    except OSError:
        pass
    return "edge-tts 无输出"


_EDGE_STATE = {"checked": False, "ok": False}


def _edge_available():
    """探测 edge-tts 是否可用（import edge_tts，结果缓存；失败则走 SAPI 兜底）。"""
    if _s._EDGE_STATE["checked"]:
        return _s._EDGE_STATE["ok"]
    try:
        import edge_tts  # noqa: F401
        _s._EDGE_STATE["ok"] = True
    except Exception:
        _s._EDGE_STATE["ok"] = False
    _s._EDGE_STATE["checked"] = True
    return _s._EDGE_STATE["ok"]


# ── Piper 本地 TTS 引擎（v3.5 P3：离线神经语音，中文模型 20-60MB）──
# https://github.com/OHF-Voice/piper1-gpl · pip install piper-tts
# 完全本地推理（VITS+ONNX，CPU 可实时），无网络依赖；模型首次使用自动下载后离线可用。
_PIPER_VOICES_RECOMMENDED = [
    {"id": "zh_CN-chaowen-medium", "name": "中文·朝闻（本地离线·推荐）"},
    {"id": "zh_CN-huayan-medium", "name": "中文·华言（本地离线）"},
]
_PIPER_STATE = {"checked": False, "ok": False}


def _piper_dir():
    """Piper 模型缓存目录：DATA_DIR/voice/piper/models。"""
    return _s.os.path.join(_s.DATA_DIR, "voice", "piper", "models")


def _g2pw_dir():
    """g2pW 中文音素模型目录：DATA_DIR/voice/piper/g2pW。"""
    return _s.os.path.join(_s.DATA_DIR, "voice", "piper", "g2pW")


# g2pW 中文音素模型（tar.gz）：官方源 + hf-mirror 镜像（国内网络回退）
_G2PW_URLS = [
    "https://huggingface.co/datasets/rhasspy/piper-checkpoints/resolve/main/zh/zh_CN/_resources/g2pw.tar.gz?download=true",
    "https://hf-mirror.com/datasets/rhasspy/piper-checkpoints/resolve/main/zh/zh_CN/_resources/g2pw.tar.gz?download=true",
]


def _g2pw_ensure(on_line=None):
    """确保中文音素模型 g2pW 就绪（g2pw.onnx 存在即 OK；否则镜像下载 tar.gz 自动解压）。"""
    model_file = _s.os.path.join(_s._g2pw_dir(), "g2pw.onnx")
    if _s.os.path.isfile(model_file):
        return True, "g2pW 音素模型已就绪"
    try:
        _s.os.makedirs(_s._g2pw_dir(), exist_ok=True)
        tar_path = _s.os.path.join(_s._g2pw_dir(), "g2pw.tar.gz")
        last_err = ""
        for url in _s._G2PW_URLS:
            try:
                if on_line:
                    on_line(f"下载 g2pW 中文音素模型（{url.split('/')[2]}，约 110MB）…")
                req = _s.urllib.request.Request(url, headers={"User-Agent": "WhaleTalk/3.5"})
                with _s.urllib.request.urlopen(req, timeout=600) as r:
                    data = r.read()
                with open(tar_path, "wb") as f:
                    f.write(data)
                import tarfile
                with tarfile.open(tar_path, "r:gz") as tar:
                    tar.extractall(path=_s._g2pw_dir())
                try:
                    _s.os.remove(tar_path)
                except OSError:
                    pass
                if _s.os.path.isfile(model_file):
                    return True, "g2pW 音素模型就绪（约 160MB）"
                last_err = "解压后未找到 g2pw.onnx"
            except Exception as e:
                last_err = f"{str(e)[:100]}（{url.split('/')[2]}）"
        return False, f"g2pW 下载失败：{last_err}"
    except Exception as e:
        return False, f"g2pW 部署失败：{e}"


def _piper_model_path(voice):
    """按模型名定位本地 .onnx 路径（不存在返回 None）。"""
    v = str(voice or "").strip() or "zh_CN-chaowen-medium"
    base = _s.os.path.join(_s._piper_dir(), v)
    for ext in (".onnx", ".onnx.json"):
        if _s.os.path.isfile(base + ext):
            return base
    return None


def _piper_available(voice=""):
    """探测 piper-tts 可用性（import + 模型存在，结果缓存；模型名不同时按需探测）。"""
    if not _s._PIPER_STATE["checked"]:
        try:
            import piper  # noqa: F401
            _s._PIPER_STATE["ok"] = True
        except Exception:
            _s._PIPER_STATE["ok"] = False
        _s._PIPER_STATE["checked"] = True
    if not _s._PIPER_STATE["ok"]:
        return False, "piper-tts 未安装（设置 → 可选能力 → Piper 本地语音，或 pip install piper-tts）"
    if voice and not _s._piper_model_path(voice):
        return False, f"Piper 模型 {voice} 未下载（设置页可一键下载，或 python -m piper.download_voices {voice}）"
    return True, ""


def _piper_download(voice=""):
    """下载 Piper 语音模型（一次性联网，之后完全离线）。

    官方源 huggingface.co 直连在国内常超时，自动回退 hf-mirror.com 镜像；
    中文模型下载后自动补齐 g2pW 音素模型。返回 (ok, message)。
    """
    v = str(voice or "").strip() or "zh_CN-chaowen-medium"
    if _s._piper_model_path(v):
        return True, f"模型 {v} 已就绪"
    # 仅检查 piper-tts 是否已安装（传空 voice：不检查模型，避免"未下载"误判为"未安装"）
    ok_av, err = _s._piper_available("")
    if not ok_av:
        return False, err
    # 解析模型名：zh_CN-chaowen-medium → lang=zh_CN / speaker=chaowen / quality=medium
    parts = v.split("-")
    if len(parts) >= 3:
        lang, quality, speaker = parts[0], parts[-1], "-".join(parts[1:-1])
    else:
        lang, speaker, quality = "zh_CN", "chaowen", "medium"
    iso = lang.split("_")[0]
    rel = f"{iso}/{lang}/{speaker}/{quality}/{v}"
    hosts = [
        "https://huggingface.co/rhasspy/piper-voices/resolve/main/",
        "https://hf-mirror.com/rhasspy/piper-voices/resolve/main/",
    ]
    try:
        _s.os.makedirs(_s._piper_dir(), exist_ok=True)
    except Exception:
        pass
    for ext in (".onnx", ".onnx.json"):
        got = False
        last_err = ""
        for host in hosts:
            url = host + rel + ext
            try:
                req = _s.urllib.request.Request(url, headers={"User-Agent": "WhaleTalk/3.5"})
                with _s.urllib.request.urlopen(req, timeout=180) as r:
                    data = r.read()
                with open(_s.os.path.join(_s._piper_dir(), v + ext), "wb") as f:
                    f.write(data)
                # piper 的 PiperVoice.load 期待配置为 {name}.json，而仓库文件名是 .onnx.json：
                # 下载后补一份 .json 兼容（若两文件都已存在则跳过）
                if ext == ".onnx.json":
                    compat = _s.os.path.join(_s._piper_dir(), v + ".json")
                    if not _s.os.path.exists(compat):
                        try:
                            _s.shutil.copy(_s.os.path.join(_s._piper_dir(), v + ext), compat)
                        except Exception:
                            pass
                got = True
                break
            except Exception as e:
                last_err = f"{str(e)[:100]}（{host.split('/')[2]}）"
        if not got:
            return False, f"模型 {v} 下载失败（官方与镜像均不可达）：{last_err}"
    try:
        size = _s.os.path.getsize(_s.os.path.join(_s._piper_dir(), v + ".onnx")) // 1024 // 1024
    except OSError:
        size = 0
    # 中文模型额外需要 g2pW 音素模型：语音模型就绪后自动补齐（一键部署体验）
    g2pw_note = ""
    if v.lower().startswith("zh"):
        ok_g, msg_g = _s._g2pw_ensure()
        g2pw_note = "；" + msg_g if ok_g else "；⚠ " + msg_g
    return True, f"模型 {v} 下载完成（约 {size}MB，此后完全离线可用）{g2pw_note}"


# Piper 一键部署所需 pip 依赖（import 名, pip 包名, 显示名）
_PIPER_DEPS = [
    ("piper", "piper-tts[zh]", "piper-tts"),
    ("g2pw", "g2pW", "g2pW"),
    ("sentence_stream", "sentence_stream", "sentence_stream"),
    ("unicode_rbnf", "unicode_rbnf", "unicode_rbnf"),
]


def _piper_setup(emit):
    """Piper 一键部署：装依赖 → 下语音模型 → 下 g2pW → 合成验证。

    emit(obj) 回调推送进度（NDJSON 行）。clone 仓库的用户无需折腾，一键完成。
    """
    import importlib.util
    try:
        import deps as deps_mod
    except Exception:
        deps_mod = None
    # 1. pip 依赖（逐个检查安装；清华源）
    emit({"type": "line", "message": "① 检查 Piper 依赖…"})
    for imp, pkg, label in _s._PIPER_DEPS:
        try:
            if importlib.util.find_spec(imp) is not None:
                emit({"type": "line", "message": f"  ✓ {label} 已安装"})
                continue
        except (ImportError, ValueError):
            pass
        emit({"type": "line", "message": f"  ⏳ 安装 {label}（{pkg}）…"})
        if deps_mod is not None:
            ok = deps_mod.pip_install(pkg, on_line=lambda s: emit({"type": "line", "message": "    " + s[-200:]}))
        else:
            ok = False
        emit({"type": "line", "message": ("  ✓ " if ok else "  ✗ ") + f"{label} 安装{'完成' if ok else '失败'}"})
    # 2. 语音模型（默认中文模型）
    v = "zh_CN-chaowen-medium"
    if not _s._piper_model_path(v):
        emit({"type": "line", "message": f"② 下载语音模型 {v}（约 60MB，官方/镜像自动选择）…"})
        ok, msg = _s._piper_download(v)
        emit({"type": "line", "message": "  " + msg})
    else:
        emit({"type": "line", "message": f"② 语音模型 {v} 已就绪"})
    # 3. g2pW（中文音素模型）
    ok_g, msg_g = _s._g2pw_ensure(lambda s: emit({"type": "line", "message": "  " + s}))
    emit({"type": "line", "message": "③ " + msg_g})
    # 4. 合成验证
    emit({"type": "line", "message": "④ 合成验证…"})
    try:
        wav = _s.os.path.join(_s._VOICE_CACHE_DIR, "setup_check.wav")
        _s.os.makedirs(_s._VOICE_CACHE_DIR, exist_ok=True)
        r = _s._synthesize_piper("部署完成，这是鲸语的本地语音测试。", wav, voice=v)
        emit({"type": "line", "message": "  " + (r if r else "✅ 合成成功（可离线使用）")})
    except Exception as e:
        emit({"type": "line", "message": f"  验证异常：{e}"})
    ready = bool(_s._piper_model_path(v)) and _s.os.path.isfile(_s.os.path.join(_s._g2pw_dir(), "g2pw.onnx"))
    emit({"type": "done", "ok": ready, "message": "Piper 一键部署" + ("完成 ✅" if ready else "未完全就绪，请查看上方日志")})


def _synthesize_piper(text, path_wav, rate=0, voice="", volume=100):
    """Piper 本地合成 WAV（rate>0 加快 / rate<0 放慢 → length_scale；volume 增益）。

    手动写 WAV 头 + synthesize() 流式取帧：不依赖 synthesize_wav 的
    wave 格式探测（部分版本 chunk 缺 sample_channels 导致 "# channels not specified"）。
    """
    v = str(voice or "").strip() or "zh_CN-chaowen-medium"
    ok_av, err = _s._piper_available(v)
    if not ok_av:
        return err
    # PiperVoice.load 需要完整 .onnx 路径（onnxruntime 直接加载该文件）
    model = _s.os.path.join(_s._piper_dir(), v + ".onnx")
    if not _s.os.path.isfile(model):
        return f"Piper 模型 {v} 未下载"
    # g2pW/transformers 依赖 bert-base-chinese tokenizer（huggingface 下载）：
    # 统一走 hf-mirror 镜像，避免官方源直连超时（用户未设置时）
    _s.os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    try:
        from piper import PiperVoice, SynthesisConfig
        # length_scale：>1 放慢、<1 加快（rate -10..10 → 0.5..1.5 区间）
        length_scale = max(0.5, min(1.5, 1.0 - int(rate) * 0.05))
        # volume 0..100 → 增益 0.4..1.6（50=1.0 原声）
        vol = max(0.4, min(1.6, int(volume) / 50.0))
        # download_dir 指向 Piper 缓存（g2pW 中文音素模型放此处，避免从 huggingface 直连下载）
        voice_inst = PiperVoice.load(model, download_dir=_s.os.path.join(_s.DATA_DIR, "voice", "piper"))
        syn_config = SynthesisConfig(length_scale=length_scale, volume=vol)
        import wave
        with wave.open(path_wav, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(voice_inst.config.sample_rate)
            wrote = False
            for chunk in voice_inst.synthesize(text, syn_config=syn_config):
                data = chunk.audio_int16_bytes
                if data:
                    wav_file.writeframes(data)
                    wrote = True
        if not wrote:
            return "Piper 无音频输出"
    except Exception as e:
        try:
            _s.os.remove(path_wav)
        except OSError:
            pass
        return f"Piper 合成失败: {e}"
    try:
        if _s.os.path.getsize(path_wav) > 200:
            return ""
    except OSError:
        pass
    return "Piper 无输出"


_EDGE_VOICES_ZH = [
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓（女·自然）"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊（女·活泼）"},
    {"id": "zh-CN-YunxiNeural", "name": "云希（男·阳光）"},
    {"id": "zh-CN-YunjianNeural", "name": "云健（男·浑厚）"},
]

_EDGE_VOICE_IDS = {v["id"] for v in _EDGE_VOICES_ZH}


def _tts_voices():
    """枚举可用音色：SAPI 本地音色 + （装了 edge-tts 时）中文神经网络音色 + （装了 piper 时）本地离线音色。"""
    sapi = []
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            voices = speaker.GetVoices()
            for i in range(voices.Count):
                desc = str(voices.Item(i).GetDescription())
                sapi.append({"id": desc, "name": desc})
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        pass
    piper_list = []
    piper_ready = False
    try:
        import piper as _piper_mod  # noqa: F401
        piper_ready = True
        for pv in _s._PIPER_VOICES_RECOMMENDED:
            ready = _s._piper_model_path(pv["id"]) is not None
            piper_list.append({"id": pv["id"], "name": pv["name"] + (" ✓" if ready else "（未下载）"), "ready": ready})
    except Exception:
        pass
    return {
        "sapi": sapi,
        "edge": _s._EDGE_VOICES_ZH if _s._edge_available() else [],
        "piper": piper_list,
        "piper_ready": piper_ready,
        "default_engine": "piper" if (piper_ready and _s._piper_model_path("zh_CN-chaowen-medium")) else ("edge" if (_s._EDGE_STATE["ok"] and sapi is not None) else "sapi"),
    }

