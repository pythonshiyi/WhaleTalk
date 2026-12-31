"""前端端到端冒烟（Playwright）：起临时服务 + 本地假模型流 → 新会话发送 → 断言流式输出/会话落盘/切页过渡。

用法：python tools/ui_smoke_e2e.py
依赖：playwright（含 chromium）；无浏览器环境自动 SKIP（退出码 0）。
不会读写用户的真实数据目录（使用临时目录）与真实模型网关（本机 stub）。
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)
os.chdir(REPO)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Stub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # silent-except: 请求体非法时按空 JSON 处理
            body = {}
        if not body.get("stream"):
            out = json.dumps({
                "id": "c1", "object": "chat.completion", "created": int(time.time()), "model": "stub",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def w(s):
            b = s.encode("utf-8")
            self.wfile.write(f"{len(b):X}\r\n".encode() + b + b"\r\n")
            self.wfile.flush()

        def send(delta, finish=None, empty=False, usage=None):
            if empty:
                obj = {"id": "c1", "object": "chat.completion.chunk", "created": int(time.time()),
                       "model": "stub", "choices": [], "usage": usage}
            else:
                obj = {"id": "c1", "object": "chat.completion.chunk", "created": int(time.time()),
                       "model": "stub", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            w("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n")

        try:
            for i in range(3):
                send({"reasoning_content": f"冒烟思考第{i + 1}步。"})
                time.sleep(0.12)
            for i in range(3):
                send({"role": "assistant", "content": f"冒烟回答第{i + 1}段。\n\n"})
                time.sleep(0.12)
            send({}, finish="stop")
            send(None, empty=True, usage={"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18})
            w("data: [DONE]\n\n")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except Exception:  # silent-except: 冒烟 stub 连接断开忽略
            pass

    def log_message(self, *a):
        pass


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print(f"SKIP: 未安装 playwright（{e}）")
        return 0

    tmp = tempfile.mkdtemp(prefix="wt_smoke_")
    data_dir = os.path.join(tmp, "data")
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, "first_run_done"), "w", encoding="utf-8") as f:
        f.write("1")
    stub = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    stub.daemon_threads = True
    stub_port = stub.server_address[1]
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    cfg_path = os.path.join(tmp, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({
            "api_key": "sk-smoke-test",
            "base_url": f"http://127.0.0.1:{stub_port}/v1",
            "model": "deepseek-v4.1-flash",
            "timeout": 20,
            "thinking": "high",
        }, f)
    os.environ["WHALETALK_DATA_DIR"] = data_dir
    os.environ["WHALETALK_CONFIG"] = cfg_path
    import api_server
    port = _free_port()
    _p, token, err = api_server.start_server(port=port, token="smoke-token")
    if err:
        print(f"FAIL: 服务启动失败：{err}")
        return 1

    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script(
                "window.__vt = 0; const _s = document.startViewTransition;"
                "if (_s) { document.startViewTransition = function(cb) { window.__vt++; return _s.call(document, cb); }; }"
            )
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("textarea.composer-input", timeout=15000)
            page.wait_for_timeout(2500)  # 等后台预热完成
            page.locator(".ch-mode-btn").click()
            page.locator("button.mode-btn", has_text="对话").first.click()
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            page.fill("textarea.composer-input", "冒烟测试：请回复")
            page.click("button.send-btn")
            ok = False
            deadline = time.time() + 20
            while time.time() < deadline:
                page.wait_for_timeout(300)
                try:
                    txt = page.inner_text(".msg-assistant")
                except Exception:
                    txt = ""
                if "冒烟回答第3段" in txt and "冒烟思考第1步" in txt:
                    ok = True
                    break
            if not ok:
                print("FAIL: 未在 20s 内看到完整流式思考与回答")
                browser.close()
                return 1
            print("PASS: 流式思考 + 正文增量渲染正常")
            page.wait_for_timeout(900)  # 等 done 后前端异步保存完成
            # 会话已自动落盘
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/sessions",
                headers={"Authorization": f"Bearer {token}"},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                sessions = json.loads(r.read().decode("utf-8")).get("sessions") or []
            if not any("冒烟测试" in str(s.get("name") or "") for s in sessions):
                print("FAIL: 会话未落盘或标题缺失")
                browser.close()
                return 1
            print("PASS: 会话自动落盘")
            # 阶段时间线随会话落盘（历史会话可回放阶段瀑布）
            matched = next((x for x in sessions if "冒烟测试" in str(x.get("name") or "")), None)
            sid = (matched or {}).get("id") or ""
            msgs = []
            if sid:
                req_m = urllib.request.Request(
                    f"http://127.0.0.1:{port}/v1/sessions/{sid}/messages",
                    headers={"Authorization": f"Bearer {token}"},
                )
                with urllib.request.urlopen(req_m, timeout=5) as r:
                    msgs = json.loads(r.read().decode("utf-8")).get("messages") or []
            stg = next((m.get("stages") for m in msgs if m.get("role") == "assistant" and m.get("stages")), None)
            if not stg or not all(isinstance(x.get("elapsed_ms"), int) for x in stg):
                print("FAIL: 阶段时间线未随会话落盘或缺少 elapsed_ms")
                browser.close()
                return 1
            print(f"PASS: 阶段时间线持久化（{len(stg)} 个阶段）")
            # v3.33 UX：会话内搜索（Ctrl+F）+ 上/下条 + Esc 关闭
            page.keyboard.press("Control+f")
            page.wait_for_selector(".chat-search-bar", timeout=5000)
            page.fill(".csb-input", "冒烟")
            page.wait_for_timeout(450)
            hit_txt = page.locator(".csb-count").inner_text().strip()
            if "/" not in hit_txt:
                print(f"FAIL: 会话内搜索未命中（count={hit_txt!r}）")
                browser.close()
                return 1
            page.locator(".chat-search-bar .msg-op").nth(1).click()
            page.wait_for_timeout(300)
            if page.locator(".msg-wrap-search-active").count() < 1:
                print("FAIL: 会话内搜索下一条未高亮当前命中")
                browser.close()
                return 1
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            if page.locator(".chat-search-bar").count() != 0:
                print("FAIL: 会话内搜索 Esc 未关闭")
                browser.close()
                return 1
            print(f"PASS: 会话内搜索命中 {hit_txt} + 高亮 + Esc 关闭")
            # v3.33 UX：? 快捷键面板
            page.keyboard.press("?")
            page.wait_for_selector(".shortcuts-card", timeout=4000)
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            if page.locator(".shortcuts-card").count() != 0:
                print("FAIL: 快捷键面板 Esc 未关闭")
                browser.close()
                return 1
            print("PASS: 快捷键面板 ? 打开 / Esc 关闭")
            # v3.33 UX：侧栏折叠/展开（按钮 + Ctrl+B）
            page.locator(".sb-collapse").click()
            page.wait_for_timeout(300)
            if page.locator(".sidebar.sidebar-collapsed").count() != 1:
                print("FAIL: 侧栏折叠未生效")
                browser.close()
                return 1
            page.keyboard.press("Control+b")
            page.wait_for_timeout(300)
            if page.locator(".sidebar.sidebar-collapsed").count() != 0:
                print("FAIL: Ctrl+B 未展开侧栏")
                browser.close()
                return 1
            print("PASS: 侧栏折叠 / Ctrl+B 展开正常")
            # 命令面板 3.0：拼音匹配动作 -> 切换主题 -> 新建对话
            page.keyboard.press("Control+k")
            page.wait_for_selector(".cmdk-input", timeout=5000)
            page.fill(".cmdk-input", "zhuti")
            page.wait_for_timeout(350)
            items_txt = page.inner_text(".cmdk-body")
            if "切换主题" not in items_txt:
                print("FAIL: 命令面板拼音匹配未命中「切换主题」")
                browser.close()
                return 1
            active_txt = page.inner_text(".cmdk-item.is-active")
            if "切换主题" not in active_txt:
                print("FAIL: 命令面板首选项不是动作「切换主题」")
                browser.close()
                return 1
            theme0 = page.evaluate("document.documentElement.getAttribute('data-theme') || ''")
            page.keyboard.press("Enter")
            page.wait_for_timeout(450)
            theme1 = page.evaluate("document.documentElement.getAttribute('data-theme') || ''")
            if theme0 == theme1:
                print("FAIL: 命令面板切换主题未生效")
                browser.close()
                return 1
            print(f"PASS: 命令面板拼音匹配 + 动作执行（主题 {theme0} → {theme1}）")
            page.keyboard.press("Control+k")
            page.wait_for_selector(".cmdk-input", timeout=5000)
            page.fill(".cmdk-input", "xinjian")
            page.wait_for_timeout(300)
            page.keyboard.press("Enter")
            page.wait_for_timeout(500)
            if page.locator(".cmdk-panel").count() != 0:
                print("FAIL: 命令面板回车后未关闭")
                browser.close()
                return 1
            page.keyboard.press("Control+k")
            page.wait_for_selector(".cmdk-input", timeout=5000)
            page.wait_for_timeout(250)
            recent_txt = page.inner_text(".cmdk-body")
            if "最近使用" not in recent_txt or "新建对话" not in recent_txt:
                print(f"FAIL: 命令面板未记录/展示最近使用（body={recent_txt[:160]!r}）")
                browser.close()
                return 1
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
            print("PASS: 命令面板最近使用记录正常")
            # 切页 + View Transitions
            page.locator(".sb-item").nth(4).click()
            page.wait_for_timeout(700)
            page.wait_for_selector(".page", timeout=5000)
            if "设置" not in page.inner_text("body"):
                print("FAIL: 切页到设置未渲染")
                browser.close()
                return 1
            vt = page.evaluate("window.__vt")
            print(f"PASS: 页面切换正常（View Transitions 触发 {vt} 次）")
            browser.close()
    except Exception as e:
        msg = str(e)
        if "Executable doesn't exist" in msg or "looks like Playwright" in msg or "browserType.launch" in msg:
            print(f"SKIP: 未安装 chromium（{msg.splitlines()[0][:100]}）")
            return 0
        print(f"FAIL: {type(e).__name__}: {msg[:300]}")
        return 1
    finally:
        stub.shutdown()
    if errors:
        print(f"FAIL: 页面出现未捕获错误：{errors[:2]}")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)
