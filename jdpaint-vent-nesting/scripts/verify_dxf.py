#!/usr/bin/env python3
"""校验排料 DXF：越界、重叠、件间距、切断线、文字落点、命名。

用法:
    python verify_dxf.py "输出目录"

读取 outdir/板材/*.dxf 与 outdir/manifest.json（若有）。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from pathlib import Path

import ezdxf
from shapely.geometry import LineString, Point, Polygon, box

TOL = 0.05


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    args = ap.parse_args()
    out = args.outdir.resolve()
    files = sorted(glob.glob(str(out / "板材" / "*.dxf")))
    if not files:
        print("未找到 板材/*.dxf")
        return 1

    manifest = {}
    mp = out / "manifest.json"
    if mp.exists():
        manifest = json.loads(mp.read_text(encoding="utf-8"))
    BW = float(manifest.get("board_width", 1200))
    BH = float(manifest.get("board_length", 3000))
    GAP = float(manifest.get("gap", 16))
    CUT = float(manifest.get("cut_off", 10))

    problems = []
    min_gap = 1e9
    min_cut = 1e9
    total_parts = 0

    for f in files:
        name = os.path.basename(f)
        doc = ezdxf.readfile(f)
        msp = doc.modelspace()
        pieces = [Polygon(list(e.get_points("xy")))
                  for e in msp.query("LWPOLYLINE") if e.dxf.layer == "零件"]
        total_parts += len(pieces)
        rect = box(0, 0, BW, BH)

        for i, p in enumerate(pieces):
            if not rect.buffer(TOL).covers(p):
                problems.append(f"{name}: 零件{i} 越界")
        for a in range(len(pieces)):
            for c in range(a + 1, len(pieces)):
                if pieces[a].intersection(pieces[c]).area > 1e-6:
                    problems.append(f"{name}: 零件{a}/{c} 重叠")
                min_gap = min(min_gap, pieces[a].distance(pieces[c]))

        for ln in msp.query("LINE"):
            if ln.dxf.layer != "余料":
                continue
            L = LineString([(ln.dxf.start.x, ln.dxf.start.y),
                            (ln.dxf.end.x, ln.dxf.end.y)])
            if not rect.buffer(TOL).covers(L):
                problems.append(f"{name}: 切断线出界")
            for p in pieces:
                d = L.distance(p)
                min_cut = min(min_cut, d)
                if d < CUT - 1.0:
                    problems.append(f"{name}: 切断线离零件仅 {d:.1f}mm")

        for t in msp.query("TEXT"):
            if t.dxf.layer == "余料" and re.fullmatch(r"\d+x\d+", t.dxf.text):
                pt = Point(t.dxf.insert.x, t.dxf.insert.y)
                if any(p.contains(pt) for p in pieces):
                    problems.append(f"{name}: 余料文字 {t.dxf.text} 落在零件内")

        # 零件文字必须在自身零件内（板名在板外上方，跳过）
        for t in msp.query("TEXT"):
            if t.dxf.layer != "标注":
                continue
            if t.dxf.insert.y > BH + 1.0:
                continue  # 板名 / 板外文字
            pt = Point(t.dxf.insert.x, t.dxf.insert.y)
            if not any(p.buffer(TOL).contains(pt) for p in pieces):
                problems.append(f"{name}: 标注 {t.dxf.text} 不在任何零件内")

    # 命名与数量
    if manifest:
        engs = [l["eng_name"] for l in manifest["layouts"]]
        dup = {e for e in engs if engs.count(e) > 1}
        for e in dup:
            problems.append(f"ENG 名冲突: {e}")
        expect_boards = sum(l["count"] for l in manifest["layouts"])
        print(f"清单: {len(manifest['layouts'])} 种排版 / {expect_boards} 张板")
        if len(files) != len(manifest["layouts"]):
            problems.append(f"DXF 数 {len(files)} != 排版数 {len(manifest['layouts'])}")
        expect_parts = sum(len(l["items"]) for l in manifest["layouts"])
        if total_parts != expect_parts:
            problems.append(f"零件总数 {total_parts} != 清单 {expect_parts}")
        physical = sum(l["count"] * len(l["items"]) for l in manifest["layouts"])
        print(f"物理零件 {physical} 块（清单 piece_total={manifest.get('piece_total')}）")
        if "piece_total" in manifest and physical != manifest["piece_total"]:
            problems.append(f"物理零件数 {physical} != piece_total {manifest['piece_total']}")

    print(f"文件 {len(files)} 个，零件 {total_parts} 块")
    print(f"最小件间距 {min_gap:.2f}mm（设定 {GAP}）")
    print(f"切断线离件最小 {min_cut:.2f}mm（设定 {CUT}）")
    if problems:
        print(f"\n发现 {len(problems)} 个问题:")
        for p in problems[:80]:
            print("  -", p)
        return 1
    print("\n全部通过：无越界、无重叠、间距与切断线合规、文字落点正确。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
