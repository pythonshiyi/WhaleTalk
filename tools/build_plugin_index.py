"""构建插件更新索引（plugin_index.json）——供插件中心「检查更新」/ 一键更新使用。

用法::

    python tools/build_plugin_index.py out.json <插件目录|*.wtp>... \
        [--base-url https://.../plugins] [--emit-dir dir] [--signing-key <base64 私钥|PEM 文件>]

- 目录输入会被 ``plugin_system.pack_directory`` 打成 `<id>-<version>.wtp`（给了 --emit-dir 时落盘）；
- .wtp 输入直接读取，校验/提取 plugin.json；
- 每项自动计算 sha256；给了 --signing-key 时为每个包签名（Ed25519），并给索引本身签名
  （签名对象为去掉 signature 后的规范化 JSON，与 update_verify / plugins.distribution 对齐）；
- 输出索引格式与 ``plugins/distribution.py`` 的 load_index 完全一致。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _read_key(text: str) -> str:
    raw = str(text or "").strip()
    if raw and os.path.isfile(raw):
        with open(raw, encoding="utf-8") as f:
            return f.read()
    return raw


def _manifest_from_wtp(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        raw = zf.read("plugin.json")
    m = json.loads(raw.decode("utf-8"))
    if not isinstance(m, dict):
        raise ValueError("plugin.json 必须是 JSON 对象")
    return m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="构建鲸语插件更新索引 plugin_index.json")
    ap.add_argument("output", help="输出索引 JSON 路径")
    ap.add_argument("paths", nargs="+", help="插件源码目录或 .wtp 文件")
    ap.add_argument("--base-url", default="", help="下载基地址（如 https://.../plugins）；省略时使用包文件绝对路径")
    ap.add_argument("--emit-dir", default="", help="把打包/收集到的 .wtp 输出到该目录")
    ap.add_argument("--signing-key", default="", help="Ed25519 私钥（base64 原始 32 字节或 PEM 文件路径）；给出则签名包与索引")
    args = ap.parse_args(argv)

    import plugin_system as ps
    import update_verify
    from plugins import distribution

    key = _read_key(args.signing_key) if args.signing_key else ""
    emit_dir = os.path.abspath(args.emit_dir) if args.emit_dir else ""
    if emit_dir:
        os.makedirs(emit_dir, exist_ok=True)
    base_url = args.base_url.rstrip("/")
    entries = []
    for src in args.paths:
        p = os.path.abspath(src)
        if os.path.isdir(p):
            data = ps.pack_directory(p)
            with open(os.path.join(p, "plugin.json"), encoding="utf-8") as f:
                manifest = json.load(f)
        elif os.path.isfile(p) and p.lower().endswith(".wtp"):
            with open(p, "rb") as f:
                data = f.read()
            manifest = _manifest_from_wtp(data)
        else:
            print(f"[skip] 不是插件目录或 .wtp：{src}", file=sys.stderr)
            continue
        pid = str(manifest.get("id") or "").strip()
        ver = str(manifest.get("version") or "0.0.0").strip()
        if not pid:
            print(f"[skip] manifest 缺少 id：{src}", file=sys.stderr)
            continue
        filename = f"{pid}-{ver}.wtp"
        if emit_dir:
            with open(os.path.join(emit_dir, filename), "wb") as f:
                f.write(data)
        url = f"{base_url}/{filename}" if base_url else (os.path.join(emit_dir, filename) if emit_dir else p)
        entry = {
            "id": pid, "name": str(manifest.get("name") or pid), "version": ver,
            "description": str(manifest.get("description") or ""),
            "author": str(manifest.get("author") or ""),
            "url": url, "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
        }
        if key:
            entry["signature"] = distribution.sign_package(data, key)
        entries.append(entry)
    entries.sort(key=lambda e: e["id"])
    index = {"api": "whaletalk.plugin.index/1", "plugins": entries}
    if key:
        index["signature"] = distribution.sign_package(update_verify.canonical_bytes(index), key)
    out_path = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"已写入索引：{out_path}（{len(entries)} 个插件{'，已签名' if key else ''}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
