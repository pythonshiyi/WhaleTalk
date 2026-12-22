"""真实任务反馈（5 份文档 → HIS 接口需求书）对应的能力升级回归。

覆盖：
1. XML 非法字符清洗 + docx_build/docx_check 自动验收
2. doc_extract / docx_outline / doc_tables 结构与表格提取、游标续读
3. .doc 二进制文本解析：域代码剥离、表格行变体、piece 编码解码
4. batch_rename 文件占用时复制兜底且明确提示（不假报改名成功）
5. 上传按内容 hash 去重
6. pip_install 评估版（aspose）限制警告
7. 工具历史压缩前全文落盘；轮次总预算首轮告知
8. 检查点支持小型 key-value 状态
"""
from __future__ import annotations

import base64
import json
import os
import types

import pytest

import deepseek_client as dc


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    import permissions
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setattr(permissions, "WORKSPACE_DIR", str(ws))
    return ws


def test_sanitize_xml_and_docx_build_check(tmp_path, workspace):
    from agent_tools import tool_docs as td

    p = str(tmp_path / "out.docx")
    bad = "# 标题\n\n正文\x00含\x08非法\x0b字符\x1f与代理\ud800\n\n| 字段 | 类型 |\n|---|---|\n| 姓名 | 文本 |\n"
    r = td.docx_build(p, bad)
    assert r.startswith("已生成 Word 文档"), r
    assert "[docx_check]" in r and "表格 1" in r
    chk = json.loads(td.docx_check(p))
    assert chk["ok"] and chk["tables"] == 1
    assert chk["headings"] >= 1 and chk["readable"] is True
    assert chk["chars"] >= 4


def test_docx_extract_outline_tables_and_cursor(tmp_path, workspace):
    from agent_tools import tool_docs as td

    p = str(tmp_path / "long.docx")
    md = (
        "# 接口总览\n\n"
        "概述内容。\n\n"
        "## 挂号接口\n\n"
        "| 字段 | 类型 | 长度 | 空值 | 备注 |\n|---|---|---|---|---|\n"
        "| 患者ID | 字符串 | 32 | 否 | 主键 |\n| 姓名 | 字符串 | 64 | 是 | 患者姓名 |\n\n"
        + ("长段落内容。" * 60) + "\n"
    )
    assert dc.create_doc(p, md).startswith("已创建")

    data = json.loads(td.doc_extract(p, max_chars=200))
    assert data["truncated"] is True
    assert data["next_offset"] == 200
    assert data["outline"] and any(s["title"] == "挂号接口" for s in data["outline"])
    sec = next(s for s in data["outline"] if s["title"] == "挂号接口")
    assert sec["tables"] == 1
    assert sec["table_headers"] and sec["table_headers"][0][0] == "字段"
    assert data["tables"] and data["tables"][0]["header"][0] == "字段"
    assert "saved_to" in data
    full = json.loads(td.doc_extract(p, offset=data["next_offset"], max_chars=100000))
    assert full["offset"] == 200 and full["truncated"] is False
    assert "患者ID" in full["text"] or "长段落" in full["text"]

    outline = json.loads(td.docx_outline(p))
    assert outline["outline"] and outline["tree"]
    assert outline["tables"] == 1

    def _walk(nodes):
        for n in nodes:
            yield n
            yield from _walk(n.get("children") or [])

    assert any(n["title"] == "挂号接口" and n["table_headers"][0][0] == "字段"
               for n in _walk(outline["tree"]))

    tbls = json.loads(td.doc_tables(p))
    assert tbls["count"] == 1
    rows = tbls["tables"][0]
    assert rows[0] == ["字段", "类型", "长度", "空值", "备注"]
    assert rows[1][0] == "患者ID" and rows[2][3] == "是"


def test_doc_text_blocks_strip_fields_and_parse_tables():
    from agent_tools import tool_docs as td

    with_field = (
        "总则\r"
        "正文\x13 HYPERLINK \\l \"_Toc1\" \x14目录链接\x15\r"
        "字段\x07类型\x07\x07"
        "名称\x07文本\x07\x07"
        "单据号\x07备注\x07\r\x07"
        "表后说明\r"
    )
    cleaned = td._strip_word_fields(with_field)
    assert "HYPERLINK" not in cleaned and "_Toc1" not in cleaned
    assert "目录链接" in cleaned and "正文" in cleaned
    blocks = td._doc_text_to_blocks(cleaned)
    assert blocks[0] == ("p", "总则")
    tables = [v for k, v in blocks if k == "table"]
    assert len(tables) == 1
    rows = tables[0]
    assert rows[0] == ["字段", "类型"]
    assert rows[1] == ["名称", "文本"]
    assert rows[2] == ["单据号", "备注"]
    assert any("表后说明" in v for k, v in blocks if k == "p")


def test_doc_table_alignment_with_empty_middle_cells():
    """Word 二进制行内空单元格是连续 \\x07；必须按首行列数对齐而不是误判行结束。"""
    from agent_tools import tool_docs as td

    raw = (
        "版本\x07作者\x07参与者\x07发布日期\x07修改摘要\x07\x07"
        "V3.0\x07李东\x07\x07\x07初稿\x07\x07"
        "V3.0\x07\x07倪康\x072018-03-09\x07增加接口\x07\x07"
    )
    blocks = td._doc_text_to_blocks(raw)
    assert len(blocks) == 1 and blocks[0][0] == "table"
    rows = blocks[0][1]
    assert rows[0] == ["版本", "作者", "参与者", "发布日期", "修改摘要"]
    assert rows[1] == ["V3.0", "李东", "", "", "初稿"]
    assert rows[2] == ["V3.0", "", "倪康", "2018-03-09", "增加接口"]


def test_doc_piece_decoder_encodings():
    from agent_tools import tool_docs as td

    assert td._decode_doc_piece("中文".encode("utf-8"), False) == ("中文", "utf-8")
    assert td._decode_doc_piece("中文".encode("gbk"), False) == ("中文", "gb18030")
    assert td._decode_doc_piece("中文".encode("utf-16-le"), True) == ("中文", "utf-16-le")


def test_batch_rename_locked_file_copy_fallback(tmp_path, monkeypatch):
    from agent_tools import tool_files as tf

    d = tmp_path / "docs"
    d.mkdir()
    src = d / "勿外发_合同.txt"
    src.write_text("secret", encoding="utf-8")
    real_rename = tf.os.rename

    def fake_rename(a, b):
        if os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(src))):
            raise PermissionError(13, "WinError 32 文件正被占用")
        return real_rename(a, b)

    monkeypatch.setattr(tf.os, "rename", fake_rename)
    r = tf.batch_rename(str(d), "勿外发_", "")
    assert "复制兜底" in r or "被占用" in r, r
    dst = d / "合同.txt"
    assert dst.exists() and dst.read_text(encoding="utf-8") == "secret"
    assert src.exists(), "占用时无法删除原文件，必须如实保留"


def test_upload_file_dedupes_same_content(tmp_path, monkeypatch):
    import api_server

    monkeypatch.setattr(api_server, "DATA_DIR", str(tmp_path))
    raw = b"same-doc-bytes"
    b64 = base64.b64encode(raw).decode("ascii")
    r1, e1 = api_server._upload_file({"data": b64, "name": "住院相关 文档(1).docx"})
    r2, e2 = api_server._upload_file({"data": b64, "name": "住院相关  文档(1).docx"})
    assert e1 is None and e2 is None
    assert r1["path"] == r2["path"]
    assert r2.get("deduped") is True
    assert len(list((tmp_path / "uploads" / "files").glob("*"))) == 1


def test_pip_install_warns_aspose_eval(monkeypatch):
    from agent_tools import tool_code as tc

    monkeypatch.setattr(tc, "_run_capture", lambda *a, **k: (0, ""))
    out = tc.pip_install("aspose-words")
    assert "已安装" in out and "评估版" in out and "截断" in out


def test_compact_tool_history_persists_full_result(tmp_path, monkeypatch):
    import permissions
    from chat.loop import compact_tool_history

    monkeypatch.setattr(permissions, "WORKSPACE_DIR", str(tmp_path))
    msgs = [{"role": "system", "content": "sys"}]
    for i in range(8):
        msgs.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}
        ]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}",
                     "content": f"START{i}" + ("中间内容" * 500) + f"END{i}"})
    original = msgs[2]["content"]
    out = compact_tool_history(msgs, soft_chars=5000, keep_recent_tools=2, max_old_chars=400)
    old = out[2]["content"]
    assert "旧工具结果已压缩" in old and "全文已存盘" in old
    saved = old.split("全文已存盘：", 1)[1].split("（", 1)[0]
    assert open(saved, encoding="utf-8").read() == original


def test_round_budget_announced_on_first_round(monkeypatch):
    def chunk(tool_calls=None, content=None, finish=None):
        delta = types.SimpleNamespace(content=content, reasoning_content=None, tool_calls=tool_calls)
        choice = types.SimpleNamespace(delta=delta, finish_reason=finish)
        return types.SimpleNamespace(choices=[choice], usage=None)

    def tool_chunk(cid):
        fn = types.SimpleNamespace(name="get_date", arguments="{}")
        return chunk([types.SimpleNamespace(index=0, id=cid, function=fn)], finish="tool_calls")

    client = dc.DeepSeekClient(api_key="sk-test", base_url=dc.DEFAULT_BASE_URL)
    script = [[tool_chunk("c1")], [chunk(content="完成", finish="stop")]]
    n = {"i": 0}
    recorded = []

    def fake_create(kw, attempts=3, stop_event=None):
        idx = n["i"]
        n["i"] += 1
        recorded.append(kw)
        return iter(script[min(idx, len(script) - 1)])

    monkeypatch.setattr(client, "_create_with_retry", fake_create)
    msgs = [{"role": "user", "content": "今天几号"}]
    ok = client.chat(msgs, tools_enabled=True, enabled_tools=["get_date"], smart_tools=False,
                     max_tool_rounds=4, thinking="none", max_tokens=64)
    assert ok is True
    joined = "\n".join(str(m.get("content") or "") for m in recorded[0]["messages"])
    assert "[轮次上限]" in joined and "4 轮" in joined


def test_checkpoint_state_key_value(tmp_path, monkeypatch):
    monkeypatch.setattr(dc, "CHECKPOINT_FILE", str(tmp_path / "ck.json"))
    r = dc.task_checkpoint_save(name="接口需求整理", state={"stage": "2", "outline_done": True})
    assert "已保存任务检查点" in r
    out = dc.task_checkpoint_load()
    assert "状态数据" in out and '"stage": "2"' in out
    bad = dc.task_checkpoint_save(name="x", state="not-a-dict")
    assert bad.startswith("错误")
