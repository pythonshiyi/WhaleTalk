"""按新准入规则治理 patterns.json（成功模式库）。

用法：
    python tools/prune_patterns.py            # 预演，只打印统计
    python tools/prune_patterns.py --apply    # 实际写回（先备份）

规则与运行时记账一致（见 shared.PATTERN_*）：
  ① 一次性参数工具（search_web / read_file / run_python …）直接淘汰；
  ② 参数全是易变字段 → 无形状，淘汰；
  ③ 同形状归并后，出现次数 < PATTERN_MIN_HITS(2) 的淘汰。

历史背景：实测 50 条里有 50 条是一次性调用（多为搜索词），治理后为 0 条。
这说明「自动沉淀经验」此前没有产出可复用知识——新规则要求「重复出现」才算经验。
"""
from __future__ import annotations

import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="写回文件（默认只预演）")
    ap.add_argument("--path", default="", help="patterns.json 路径（默认 data/patterns.json）")
    args = ap.parse_args()

    import shared
    import stores

    path = args.path or os.path.join("data", "patterns.json")
    if not os.path.exists(path):
        print(f"未找到 {path}")
        return 1
    pats = stores.load_patterns(path)
    print(f"原始条数：{len(pats)}")

    kept = collections.OrderedDict()
    dropped_tool = dropped_shape = 0
    for p in pats:
        if not isinstance(p, dict):
            continue
        tool = str(p.get("tool") or "").strip()
        if tool in shared.PATTERN_SKIP_TOOLS:
            dropped_tool += 1
            continue
        shape = shared.pattern_shape(tool, p.get("args"))
        if not shape:
            dropped_shape += 1
            continue
        key = (tool, shape)
        if key in kept:
            kept[key]["hits"] = int(kept[key].get("hits") or 1) + 1
            kept[key]["result"] = p.get("result") or kept[key].get("result")
            kept[key]["ts"] = p.get("ts") or kept[key].get("ts")
        else:
            item = dict(p)
            item["shape"] = shape
            item["hits"] = 1
            kept[key] = item

    final = [v for v in kept.values() if int(v.get("hits") or 1) >= shared.PATTERN_MIN_HITS]
    print(f"一次性工具淘汰：{dropped_tool} | 无形状淘汰：{dropped_shape}")
    print(f"形状归并后：{len(kept)} | 达 ≥{shared.PATTERN_MIN_HITS} 次保留：{len(final)}")
    for v in final[:10]:
        print(f"  - {v.get('tool')} ×{v.get('hits')}  {str(v.get('args'))[:70]}")

    if not args.apply:
        print("\n预演结束（未写回）。加 --apply 生效。")
        return 0
    stores.save_patterns(path, final)
    print(f"\n已写回 {path}，现有 {len(stores.load_patterns(path))} 条。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
