# -*- coding: utf-8 -*-
"""交付前校验（自包含）：越界/重叠/间距/文字/余料切断线/件数/命名/利用率。"""
from __future__ import annotations

import glob
import json
import os
import sys
from collections import Counter
from pathlib import Path

import ezdxf
from shapely.geometry import LineString, Point, Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frozen

BW, BH, GAP, CUT, MARGIN = 1200.0, 2440.0, 16.0, 10.0, 16.0
TOL = 0.1


def norm_shape(g):
    b = g.bounds
    x0, y0 = b[0], b[1]
    from shapely.affinity import translate
    return translate(g, -x0, -y0)


def canon(g):
    """0/90/180/270 旋转下的规范形（取 4 个里字典序最小）"""
    from shapely.affinity import rotate, translate
    best = None
    for deg in (0, 90, 180, 270):
        r = rotate(g, deg, origin=(0, 0))
        r = norm_shape(r)
        coords = tuple((round(x, 1), round(y, 1)) for x, y in r.exterior.coords)
        if best is None or coords < best:
            best = coords
    return best


def main(outdir):
    out = Path(outdir)
    problems = []
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    pcs = frozen.build_pieces()
    inv_by_tag = {}
    for p in pcs:
        inv_by_tag.setdefault(p["tag"], []).append(p)
    inv_canon = Counter()
    for p in pcs:
        inv_canon[(p["tag"], canon(p["geom"]))] += 1

    files = sorted(glob.glob(str(out / "板材" / "*.dxf")))
    if len(files) != len(manifest["layouts"]):
        problems.append(f"板材 DXF 数 {len(files)} != manifest layouts {len(manifest['layouts'])}")
    total_real = sum(l["count"] for l in manifest["layouts"])
    if total_real != manifest["board_total"]:
        problems.append("board_total 不一致")
    engs = set()
    for l in manifest["layouts"]:
        e = l["eng_name"].upper()
        if e in engs:
            problems.append(f"ENG 重名 {l['eng_name']}")
        engs.add(e)
        if not l["eng_name"].endswith(f"X{l['count']}"):
            problems.append(f"ENG 名与份数不符 {l['eng_name']}")
    got = Counter()
    min_gap = 1e9
    min_cut = 1e9
    tot_used = 0.0
    tot_area = 0.0
    for l in manifest["layouts"]:
        name = l["dxf"]
        path = out / "板材" / name
        if not path.exists():
            problems.append(f"缺文件 {name}")
            continue
        doc = ezdxf.readfile(path)
        msp = doc.modelspace()
        rects = [Polygon(e.get_points("xy")) for e in msp.query("LWPOLYLINE") if e.dxf.layer == "板材"]
        if len(rects) != 1 or abs(rects[0].area - BW * BH) > 1.0:
            problems.append(f"{name}: 板框异常")
        polys = [Polygon(e.get_points("xy")) for e in msp.query("LWPOLYLINE") if e.dxf.layer == "零件"]
        texts = [e for e in msp.query("TEXT")]
        item_texts = [(e.dxf.text, Point(e.dxf.insert[0], e.dxf.insert[1])) for e in texts
                      if e.dxf.layer == "标注" and e.dxf.insert[1] <= BH + 1.0]
        cuts = [LineString([(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)])
                for e in msp.query("LINE") if e.dxf.layer == "余料"]
        if len(polys) != len(l["items"]):
            problems.append(f"{name}: 零件数 {len(polys)} != manifest {len(l['items'])}")
        used = sum(p.area for p in polys)
        tot_used += used * l["count"]
        tot_area += BW * BH * l["count"]
        # 越界 / 留边
        for i, p in enumerate(polys):
            b = p.bounds
            if b[0] < -TOL or b[1] < -TOL or b[2] > BW + TOL or b[3] > BH + TOL:
                problems.append(f"{name}: 零件{i} 越界 {b}")
            w, h = b[2] - b[0], b[3] - b[1]
            mx = 0.0 if w > BW - 2 * MARGIN + 1e-6 else MARGIN
            my = 0.0 if h > BH - 2 * MARGIN + 1e-6 else MARGIN
            if b[0] < mx - TOL or b[1] < my - TOL or b[2] > BW - mx + TOL or b[3] > BH - my + TOL:
                problems.append(f"{name}: 零件{i} 留边不足 bounds={tuple(round(v,1) for v in b)}")
        # 重叠 / 间距
        bufs = [p.buffer(GAP / 2.0, join_style=2) for p in polys]
        for i in range(len(polys)):
            for j in range(i + 1, len(polys)):
                d = polys[i].distance(polys[j])
                min_gap = min(min_gap, d)
                if d < GAP - 0.05:
                    problems.append(f"{name}: 零件{i},{j} 间距 {d:.2f} < {GAP}")
        # 文字落在自身轮廓内
        used_t = set()
        for t, pt in item_texts:
            hit = None
            for i, p in enumerate(polys):
                if i not in used_t and p.buffer(0.05).contains(pt):
                    hit = i
                    used_t.add(i)
                    break
            if hit is None:
                problems.append(f"{name}: 文字 {t} 不在任何零件内")
        if len(used_t) != len(polys):
            problems.append(f"{name}: 有零件没有标签文字")
        tags_txt = Counter(t for t, _ in item_texts)
        tags_man = Counter(it["tag"] for it in l["items"])
        if tags_txt != tags_man:
            problems.append(f"{name}: 文字标签 {dict(tags_txt)} != manifest {dict(tags_man)}")
        # 余料切断线离件距离
        for k, c in enumerate(cuts):
            if not box(0, 0, BW, BH).buffer(TOL).covers(c):
                problems.append(f"{name}: 余料线{k} 出界")
            for i, p in enumerate(polys):
                d = c.distance(p)
                min_cut = min(min_cut, d)
                if d < CUT - 0.05:
                    problems.append(f"{name}: 余料线{k} 离零件{i} 仅 {d:.2f}")
        # 形状与清单核对：多边形顺序与 manifest items 一致，规范形须与原清单同 tag 零件一致
        if len(polys) == len(l["items"]):
            for i, (p, it) in enumerate(zip(polys, l["items"])):
                key = canon(p)
                ok_shape = any(canon(q["geom"]) == key for q in inv_by_tag.get(it["tag"], []))
                if not ok_shape:
                    problems.append(f"{name}: 零件{i} 形状与 {it['tag']} 原清单不符")
                else:
                    got[(it["tag"], key)] += 1 * l["count"]
    # 全量核对：每种(tag,形状)数量与原始 298 块一致
    for k, v in inv_canon.items():
        if got.get(k, 0) != v:
            problems.append(f"清单核对失败 {k[0]}: 排料 {got.get(k,0)} != 原始 {v}")
    for k in got:
        if k not in inv_canon:
            problems.append(f"出现多余零件 {k[0]}")
    print("problems:", len(problems))
    for p in problems[:40]:
        print("  -", p)
    print(f"总张数 {total_real}，材料 {tot_area/1e6:.2f} m2，成品 {tot_used/1e6:.2f} m2，"
          f"利用率 {tot_used/tot_area*100:.2f}%，最小间距 {min_gap:.2f}，切断线最小离件 {min_cut:.2f}")
    return len(problems)


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1]) else 0)
