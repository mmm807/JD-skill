# -*- coding: utf-8 -*-
"""把合并排料解（pickle）导出成完整交付物：
  板材/*.dxf、排版_总览N.dxf、manifest.json、排版说明.txt、预览N.png、合并对比.txt
用法: python export.py --sol results_lns3/xxx.pkl --out "C:\\Users\\...\\合并排料_1200x2440_20261223"
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import shutil
import sys
from collections import Counter
from math import ceil
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ezdxf  # noqa: E402
from ezdxf.enums import TextEntityAlignment  # noqa: E402
from shapely.affinity import translate  # noqa: E402
from shapely.geometry import Polygon, box  # noqa: E402

import frozen  # noqa: E402

BW, BH = 1200.0, 2440.0
M, G = 16.0, 16.0
SCALE = 3.0
CUT_OFF, KERF, MIN_LEFT = 10.0, 4.0, 300.0


def th_fit(desired, narrow, nchar, floor=60.0):
    h = desired
    if nchar:
        h = min(h, 0.86 * narrow / (0.72 * nchar))
    return max(floor, h)


def safe_label(poly, tag, desired_h):
    g = Polygon(poly.exterior.coords[:-1])
    b = g.bounds
    cands = [((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0), (g.centroid.x, g.centroid.y)]
    rp = g.representative_point()
    cands.append((rp.x, rp.y))
    cx0, cy0 = cands[0]
    for fx in (-0.15, 0.15, -0.08, 0.08, -0.22, 0.22):
        for fy in (-0.12, 0.12, 0.0):
            cands.append((cx0 + fx * (b[2] - b[0]), cy0 + fy * (b[3] - b[1])))
    for i in range(14):
        hh = max(45.0, desired_h * (1.0 - 0.06 * i))
        ww = 0.62 * hh * len(tag)
        for cx, cy in cands:
            r = box(cx - ww / 2.0, cy - hh / 2.0, cx + ww / 2.0, cy + hh / 2.0)
            if g.buffer(-1.0).contains(r):
                return cx, cy, hh
    return cands[0][0], cands[0][1], desired_h


def leftover_cuts(items):
    ps = [it["poly"] for it in items]
    minx = min(p.bounds[0] for p in ps)
    maxx = max(p.bounds[2] for p in ps)
    miny = min(p.bounds[1] for p in ps)
    maxy = max(p.bounds[3] for p in ps)
    cuts, leftovers = [], []
    core_y0, core_y1 = 0.0, BH
    if miny - CUT_OFF - KERF > MIN_LEFT + 1e-6:
        y = miny - CUT_OFF
        cuts.append(((0.0, y), (BW, y)))
        leftovers.append((0.0, 0.0, BW, miny - CUT_OFF - KERF))
        core_y0 = miny - CUT_OFF + KERF
    if BH - maxy - CUT_OFF - KERF > MIN_LEFT + 1e-6:
        y = maxy + CUT_OFF
        cuts.append(((0.0, y), (BW, y)))
        leftovers.append((0.0, maxy + CUT_OFF + KERF, BW, BH))
        core_y1 = maxy + CUT_OFF - KERF
    if core_y1 - core_y0 > MIN_LEFT + 1e-6:
        if minx - CUT_OFF - KERF > MIN_LEFT + 1e-6:
            x = minx - CUT_OFF
            cuts.append(((x, core_y0), (x, core_y1)))
            leftovers.append((0.0, core_y0, minx - CUT_OFF - KERF, core_y1))
        if BW - maxx - CUT_OFF - KERF > MIN_LEFT + 1e-6:
            x = maxx + CUT_OFF
            cuts.append(((x, core_y0), (x, core_y1)))
            leftovers.append((maxx + CUT_OFF + KERF, core_y0, BW, core_y1))
    return cuts, leftovers


def new_doc():
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$MEASUREMENT"] = 1
    doc.header["$INSUNITS"] = 4
    for name, col in (("板材", 7), ("零件", 7), ("标注", 7), ("数量", 3), ("余料", 5)):
        if name not in doc.layers:
            doc.layers.add(name, color=col)
    return doc


def draw_board(msp, b, label, ox, oy, count):
    msp.add_lwpolyline([(ox, oy), (ox + BW, oy), (ox + BW, oy + BH), (ox, oy + BH)],
                       close=True, dxfattribs={"layer": "板材", "color": 1})
    for it in b["items"]:
        pts = [(ox + px, oy + py) for px, py in it["poly"].exterior.coords[:-1]]
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "零件"})
        minx, miny, maxx, maxy = it["poly"].bounds
        w, h = maxx - minx, maxy - miny
        base = max(55.0, min(120.0, 0.14 * min(w, h)))
        th = th_fit(SCALE * base, min(w, h), len(it["pc"]["tag"]))
        cx, cy, th = safe_label(it["poly"], it["pc"]["tag"], th)
        msp.add_text(it["pc"]["tag"], dxfattribs={"height": th, "layer": "标注"}) \
            .set_placement((ox + cx, oy + cy), align=TextEntityAlignment.MIDDLE_CENTER)
    msp.add_text(label, dxfattribs={"height": th_fit(90.0 * SCALE, BW, len(label)),
                                     "layer": "标注", "color": 1}) \
        .set_placement((ox + 20.0, oy + BH + 40.0), align=TextEntityAlignment.BOTTOM_LEFT)
    cuts, leftovers = leftover_cuts(b["items"])
    for (x1, y1), (x2, y2) in cuts:
        msp.add_line((ox + x1, oy + y1), (ox + x2, oy + y2), dxfattribs={"layer": "余料", "color": 5})
    for x0, y0, x1, y1 in leftovers:
        tw, th_ = x1 - x0, y1 - y0
        s = f"{tw:.0f}x{th_:.0f}"
        rotation = 0.0
        if th_ > tw * 1.5:
            hh = min(65.0 * SCALE, 0.80 * tw, 0.86 * th_ / (0.72 * len(s)))
            rotation = 90.0
        else:
            hh = min(65.0 * SCALE, 0.80 * th_, 0.86 * tw / (0.72 * len(s)))
        msp.add_text(s, dxfattribs={"height": max(70.0, hh), "layer": "余料", "color": 5, "rotation": rotation}) \
            .set_placement((ox + (x0 + x1) / 2.0, oy + (y0 + y1) / 2.0), align=TextEntityAlignment.MIDDLE_CENTER)


def load_solution(path, pcs):
    res = pickle.load(open(path, "rb"))
    boards_items = res["boards"]
    if boards_items and isinstance(boards_items[0][0][0], str):
        # tag 形式（旧格式）
        from collections import defaultdict
        pool = defaultdict(list)
        for i, p in enumerate(pcs):
            pool[p["tag"]].append(i)
        nb_ = []
        for b in boards_items:
            nb_.append([(pool[t].pop(), deg, x, y) for t, deg, x, y in b])
        boards_items = nb_
    return res, boards_items


def build_solution(pcs, boards_items, step=10.0):
    """把 [(pi,deg,x,y)] 还原成 board dict（含 poly / buf）。"""
    from engine import Packer
    pk = Packer(pcs, step=step)
    boards = []
    for items in boards_items:
        b = dict(items=[])
        for pi, deg, x, y in items:
            g = None
            for d, gg, m in pk.oris[pi]:
                if d == deg:
                    g = gg
                    break
            if g is None:
                raise ValueError(f"deg {deg} not in oris for {pcs[pi]['tag']}: {[d for d,_,_ in pk.oris[pi]]}")
            t = translate(g, x, y)
            b["items"].append(dict(pc=pcs[pi], pi=pi, deg=deg, x=x, y=y, poly=t))
        boards.append(b)
    return boards


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sol", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--step", type=float, default=10.0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    board_dir = out / "板材"
    board_dir.mkdir(exist_ok=True)
    for f in board_dir.glob("*.dxf"):
        f.unlink()
    for f in out.glob("排版_总览*.dxf"):
        f.unlink()
    for f in out.glob("预览*.png"):
        f.unlink()

    pcs = frozen.build_pieces()
    res, boards_items = load_solution(a.sol, pcs)
    pis = [pi for b in boards_items for pi, _, _, _ in b]
    assert len(pis) == len(pcs) and len(set(pis)) == len(pcs), "解不完整或含重复件"
    boards = build_solution(pcs, boards_items, step=a.step)
    assert len(boards) == res.get("nboards", len(boards))

    # ---- 去重分组 ----
    def sig(b):
        return tuple(sorted((it["pc"]["tag"], round(it["x"], 1), round(it["y"], 1),
                             round(it["poly"].bounds[2] - it["poly"].bounds[0], 1),
                             round(it["poly"].bounds[3] - it["poly"].bounds[1], 1))
                            for it in b["items"]))
    groups = []
    seen = {}
    for b in boards:
        s = sig(b)
        if s in seen:
            groups[seen[s]]["count"] += 1
        else:
            seen[s] = len(groups)
            groups.append({"rep": b, "count": 1})

    # ---- 板材命名（v3 定稿）：两位编号(01..93) + X份数 一体，如 01X4、34X14 ----
    for gi, g in enumerate(groups, start=1):
        g["label"] = f"{gi:02d}X{g['count']}"
        g["eng"] = g["label"]
    assert len({g["eng"] for g in groups}) == len(groups)

    # ---- 单板 DXF ----
    for gi, g in enumerate(groups, start=1):
        b, cnt = g["rep"], g["count"]
        doc = new_doc()
        draw_board(doc.modelspace(), b, g["label"], 0, 0, cnt)
        name = f"{g['label']}.dxf"
        doc.saveas(board_dir / name)
        g["file"] = name

    # ---- 总览（6×2）----
    cols, rows, gx, gy = 6, 2, 380.0, 1150.0
    per = cols * rows
    spx, spy = BW + gx, BH + gy
    overviews = []
    for ci in range(0, len(groups), per):
        chunk = groups[ci:ci + per]
        doc = new_doc()
        msp = doc.modelspace()
        for k, g in enumerate(chunk):
            r, c = divmod(k, cols)
            draw_board(msp, g["rep"], g["label"], c * spx, -r * spy, g["count"])
        p = f"排版_总览{ci // per + 1}.dxf"
        doc.saveas(out / p)
        overviews.append(p)

    # ---- manifest ----
    manifest = {
        "board_width": BW, "board_length": BH, "allowance": 28.0,
        "margin": M, "gap": G, "cut_off": CUT_OFF, "piece_total": len(pcs),
        "board_total": sum(g["count"] for g in groups),
        "layouts": [],
    }
    for gi, g in enumerate(groups, start=1):
        b, cnt = g["rep"], g["count"]
        cuts, leftovers = leftover_cuts(b["items"])
        manifest["layouts"].append({
            "index": gi, "name": g["label"], "label": g["label"], "count": cnt, "eng_name": g["eng"],
            "dxf": g["file"],
            "leftovers": [{"x0": round(x0, 1), "y0": round(y0, 1), "x1": round(x1, 1), "y1": round(y1, 1)}
                          for x0, y0, x1, y1 in leftovers],
            "items": [{"tag": it["pc"]["tag"], "src": it["pc"]["src"], "desc": it["pc"]["desc"],
                       "w": round(it["poly"].bounds[2] - it["poly"].bounds[0], 1),
                       "h": round(it["poly"].bounds[3] - it["poly"].bounds[1], 1)}
                      for it in b["items"]],
        })
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 排版说明 ----
    fc = Counter(it["pc"]["tag"] for b in boards for it in b["items"] if it["pc"]["kind"] == "face")
    ec = Counter(it["pc"]["tag"] for b in boards for it in b["items"] if it["pc"]["kind"] == "edge")
    real_boards = sum(g["count"] for g in groups)
    BA = BW * BH
    lines = [f"共需 {real_boards} 张板（{BW:.0f}x{BH:.0f}），{len(groups)} 种排版，{len(pcs)} 块零件"
             f"（风管 265 块 + 三通 33 块，直接沿用两份原排料的切块，不再新增切割）", ""]
    lines.append("面块: " + ", ".join(f"{k}x{v}" for k, v in sorted(fc.items())))
    lines.append("边块: " + ", ".join(f"{k}x{v}" for k, v in sorted(ec.items())))
    lines.append("")
    tot_used = tot_area = 0.0
    tot_left = 0.0
    for gi, g in enumerate(groups, start=1):
        b, cnt = g["rep"], g["count"]
        used = sum(it["poly"].area for it in b["items"])
        tot_used += used * cnt
        tot_area += BA * cnt
        cuts, leftovers = leftover_cuts(b["items"])
        left_area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in leftovers)
        tot_left += left_area * cnt
        cuttxt = ""
        if leftovers:
            cuttxt = "  余料: " + ", ".join(f"{c - a:.0f}x{d - bb:.0f}" for a, bb, c, d in leftovers)
        lines.append(f"[{g['label']}]  {len(b['items'])}块/张 "
                     f"利用率={used / BA * 100:4.1f}%{cuttxt}")
        for it in b["items"]:
            mnx, mny, mxx, mxy = it["poly"].bounds
            lines.append(f"    {it['pc']['tag']:<8} {mxx - mnx:7.1f} x {mxy - mny:7.1f}  {it['pc']['desc']}")
    lines.insert(1, f"总利用率 {tot_used / tot_area * 100:.1f}%   材料 {tot_area / 1e6:.2f} m2")
    lines.insert(2, f"总览: {' / '.join(overviews)}")
    lines.insert(3, f"成品面积 {tot_used / 1e6:.2f} m2；可切余料合计 {tot_left / 1e6:.2f} m2（≥300 宽才切）")
    lines.insert(4, "命名：板材 = 两位编号 + X份数（一体，如 01X4 = 排版01 切 4 张；与 ENG 名、板材 DXF 文件名相同）；")
    lines.insert(5, "      板上零件：大写 = 面（字母+序号），小写 = 边（与所属面同字母，+序号；不分内外弯；变径两侧边各一个号）")
    (out / "排版说明.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:4]))
    print(f"{len(groups)} 种排版 / {real_boards} 张板")

    # ---- 标号清单 ----
    from collections import defaultdict
    where = defaultdict(list)
    info = {}
    for gi, g in enumerate(groups, start=1):
        b = g["rep"]
        for it in b["items"]:
            t = it["pc"]["tag"]
            where[t].append((gi, g["label"], g["count"]))
            if t not in info:
                mnx, mny, mxx, mxy = it["poly"].bounds
                info[t] = (mxx - mnx, mxy - mny, it["pc"]["src"], it["pc"]["desc"])
    old_of = {}
    rmp3 = Path(__file__).resolve().parent / "rename_map_v3.json"
    rmp = Path(__file__).resolve().parent / "rename_map.json"
    if rmp3.exists():
        for k, v in json.loads(rmp3.read_text(encoding="utf-8")).items():
            old_of[k] = v["old"]
    elif rmp.exists():
        for v in json.loads(rmp.read_text(encoding="utf-8")).values():
            old_of[v["new"]] = v["old"]

    def _tkey(tag):
        i = 0
        while i < len(tag) and tag[i].isalpha():
            i += 1
        return (tag[:i].lower(), int(tag[i:]) if tag[i:].isdigit() else 0, tag)

    all_tags = sorted(info, key=_tkey)
    sl = [f"合并排料 零件标号清单（v3 定稿命名）：共 {len(info)} 种 / {len(pcs)} 块（风管 265 + 三通 33，沿用原切块）", ""]
    sl.append("板材命名：两位编号 + X份数 一体 —— 如 01X4 = 排版01 切 4 张；板材 DXF 文件名 / ENG 名 / 板面红字 同一个（01X4）。")
    sl.append("件标签：面 = 大写字母 + 连续序号（上盖/主块在前，下盖/余料块接着往后；无 M、无连字符）；")
    sl.append("        边 = 与所属面相同字母的小写 + 序号（不分内外弯，只用数字分别；超长对半切两半各占 1、2；变径两条同形侧边各一个号）")
    sl.append("        规格字母顺序：三通①–⑤ A–E → 弯头①–⑭ F–S → 变径①–⑮ T–Z、AA–AH；边条同字母小写（如 K→k1,k2,k3；AA→aa1,aa2；AH→ah1,ah2）")
    sl.append("")
    sl.append("一、面块（大写字母 + 序号）")
    for t in all_tags:
        if not t[0].isupper():
            continue
        w, h, src, desc = info[t]
        seen_l = []
        for gi, lab, cnt in where[t]:
            if lab not in seen_l: seen_l.append(lab)
        lay = ", ".join(seen_l)
        o = old_of.get(t, "")
        sl.append(f"{t:<5} x{len(where[t]):<3} {w:7.1f} x {h:7.1f}  [原 {o:<8}] {desc}   → {lay}")
    sl.append("")
    sl.append("二、边条（小写字母 + 序号）")
    for t in all_tags:
        if t[0].isupper():
            continue
        w, h, src, desc = info[t]
        seen_l = []
        for gi, lab, cnt in where[t]:
            if lab not in seen_l: seen_l.append(lab)
        lay = ", ".join(seen_l)
        o = old_of.get(t, "")
        sl.append(f"{t:<5} x{len(where[t]):<3} {w:7.1f} x {h:7.1f}  [原 {o:<9}] {desc}   → {lay}")
    sl.append("")
    sl.append("说明：")
    sl.append("  0) 板材 1200x2440，板厚 20；留边 16 / 件间距 16（8mm 刀），切断线离件 10，余料最小 300 宽才切。")
    sl.append("  1) 板材名/ENG = 两位编号 + X份数（一体）：如 01X4、34X14；X1 也保留（如 12X1）。")
    sl.append("  2) 面上大写 = 面块标签（如 K1、K2、AA1）；小写 = 边条标签，字母与所属面相同（如 K 弯头的 k1、k2、k3）。")
    sl.append("  3) 零件均为原两份排料（风管 122 张方案、三通 18 张方案）的既有切块，只重排、不再新增切割。")
    sl.append("  4) 原标签（E01-1、A-1、AM-1、e06o-1、a1…）→ 新标签 对照见 编号对照表.txt；[原 …] 列可直接换算。")
    (out / "标号清单.txt").write_text("\n".join(sl), encoding="utf-8")
    ctab = Path(__file__).resolve().parent / "编号对照表.txt"
    if ctab.exists():
        shutil.copy(ctab, out / "编号对照表.txt")

    # ---- 合并对比 ----
    real = real_boards
    mat = tot_area / 1e6
    used_m2 = tot_used / 1e6
    cmp_lines = [
        "风管 + 三通/四通 合并重排 对比",
        "=" * 56,
        "原方案（两份分别排，1200x2440 板）:",
        "  风管排料_1200x2440_20261223 : 122 张板 / 60 种排版 / 265 块零件 / 材料 357.22 m2 / 利用率 59.6%",
        "  三通排料_1200x2440_20261223 :  18 张板 / 18 种排版 /  33 块零件 / 材料  52.70 m2 / 利用率 62.1%",
        "  合计                        : 140 张板 / 78 种排版 / 298 块零件 / 材料 409.92 m2 / 综合利用率 59.9%",
        "",
        "合并重排（本目录）:",
        f"  共 {real} 张板 / {len(groups)} 种排版 / {len(pcs)} 块零件 / 材料 {mat:.2f} m2 / 利用率 {tot_used / tot_area * 100:.1f}%",
        f"  成品面积 {used_m2:.2f} m2；可切余料（≥300 宽）合计 {tot_left / 1e6:.2f} m2",
        "",
        "提升:",
        f"  少用 {140 - real} 张板（-{(140 - real) / 140 * 100:.1f}%），省材料 {409.92 - mat:.2f} m2",
        f"  综合利用率 59.9% → {tot_used / tot_area * 100:.1f}%（+{tot_used / tot_area * 100 - 59.92:.1f} 个百分点）",
        "",
        "说明:",
        "  - 只重排两份原方案已有的 298 块切块（含原方案已做的对半切/竖切），不新增切割。",
        "  - 规则与原项目一致：口径 +28；留边 16 / 间距 16（8mm 刀）；切断线离件 10；余料最小 300；",
        "    宽/高超过 板宽-32 的大件贴边（0 边距）；所有件允许 0/90/180/270° 平面内旋转（不镜像）。",
        "  - 放置位置搜索步长 10 mm（原项目 20 mm），因此能多挤进一些条料。",
        "  - 相同排版去重合并为一种，份数用 X几 标在板外；ENG 名 = 板名 + X份数。",
        "  - 编号（v3 定稿）：板材 = 两位编号+X份数 一体（01X4、34X14…，与 ENG 名/文件名/板面红字相同）；",
        "    板上零件：面=大写字母+序号（三通 A-E，弯头 F-S，变径 T-Z+AA-AH）；",
        "    边=同字母小写+序号、不分内外弯（K→k1,k2,k3；AA→aa1,aa2；AH→ah1,ah2）。",
        "    原标签（E01-1/A-1/AM-1/e06o-1…）对照见 编号对照表.txt。",
    ]
    (out / "合并对比.txt").write_text("\n".join(cmp_lines), encoding="utf-8")
    print("written 标号清单.txt / 合并对比.txt")

    # ---- 预览 ----
    shutil.copy(Path(__file__).resolve().parent / "my_previews.py", out / "_tmp_prev.py")
    import importlib.util
    spec = importlib.util.spec_from_file_location("my_prev", out / "_tmp_prev.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    files = mod.generate_previews(out)
    (out / "_tmp_prev.py").unlink()
    shutil.rmtree(out / "__pycache__", ignore_errors=True)
    print("previews:", files)


if __name__ == "__main__":
    main()
