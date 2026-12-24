#!/usr/bin/env python3
"""通风管二维件排料 + DXF 输出（参数化）。

用法:
    python nest_boards.py config.json --outdir "输出目录"

依赖: ezdxf, shapely

config.json 关键字段见 config.sample.json / references/geometry.md。
所有尺寸单位 mm。
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from math import cos, radians, sin, sqrt
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment
from shapely.affinity import rotate as srotate
from shapely.affinity import translate
from shapely.geometry import Polygon, box

S2 = sqrt(2.0)

DEFAULTS = {
    "board_width": 1200.0,
    "board_length": 3000.0,
    "margin": 16.0,
    "trim_margin": 10.0,   # 截断件/塞边件的最小板边距离（板材边不工整，留 10mm 刀切边）
    "gap": 16.0,
    "caliber_allowance": 16.0,
    "straight": 100.0,
    "edge_width": 320.0,
    "split_max": 2960.0,
    "step": 20.0,
    "cut_off": 10.0,
    "kerf_half": 4.0,
    "min_leftover": 300.0,
    "text_scale": 3.0,
    "overview_cols": 6,
    "overview_rows": 2,
    "overview_gap_x": 380.0,
    "overview_gap_y": 1150.0,
    "max_boards": None,
    "elbows": [],
    "reducers": [],
    "tees": [],
}


# ---------------- 几何 ----------------
def caliber(nominal, allow):
    return nominal + allow


def elbow_pts(nominal, r, allow):
    d = caliber(nominal, allow)
    s = d + r
    c = 0.5 * r + (S2 - 1.0) * d
    pts = [
        (0.0, s), (c, s), (s, c), (s, 0.0),
        (r, 0.0), (r, r / 2.0), (r / 2.0, r), (0.0, r),
    ]
    return pts, d, s, c


def reducer_pts(big, small, length, allow, straight):
    b = caliber(big, allow) / 2.0
    t = caliber(small, allow) / 2.0
    h = length
    s = straight
    pts = [
        (-b, 0.0), (b, 0.0), (b, s), (t, h - s),
        (t, h), (-t, h), (-t, h - s), (-b, s),
    ]
    return pts, b, t, h


def bbox(poly):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def normalize(poly):
    x0, y0, _, _ = bbox(poly)
    return [(x - x0, y - y0) for x, y in poly]


def rot(poly, deg):
    a = radians(deg)
    ca, sa = cos(a), sin(a)
    return [(x * ca - y * sa, x * sa + y * ca) for x, y in poly]


def clip_x(poly, xc, keep_right):
    out = []
    n = len(poly)
    for i in range(n):
        cur = poly[i]
        prv = poly[i - 1]
        cin = (cur[0] >= xc) if keep_right else (cur[0] <= xc)
        pin = (prv[0] >= xc) if keep_right else (prv[0] <= xc)
        if cin and not pin:
            t = (xc - prv[0]) / (cur[0] - prv[0])
            out.append((xc, prv[1] + t * (cur[1] - prv[1])))
        if cin:
            out.append(cur)
        elif pin:
            t = (xc - prv[0]) / (cur[0] - prv[0])
            out.append((xc, prv[1] + t * (cur[1] - prv[1])))
    return out


class Nester:
    def __init__(self, cfg, step=None):
        self.cfg = cfg
        self.BW = float(cfg["board_width"])
        self.BH = float(cfg["board_length"])
        self.M = float(cfg["margin"])
        self.TRIM = float(cfg.get("trim_margin", 10.0))
        self.G = float(cfg["gap"])
        self.STEP = float(cfg["step"] if step is None else step)
        self.W_EDGE = float(cfg["edge_width"])
        self.SPLIT_MAX = min(float(cfg["split_max"]), self.BH)  # 超过板长一律对半切
        self.ALLOW = float(cfg["caliber_allowance"])
        self.STRAIGHT = float(cfg["straight"])
        self.scale = float(cfg["text_scale"])
        self.pieces = []
        self.face_letters = []
        self.edge_letters = []

    # ---- 放置辅助 ----
    def fit_whole(self, poly):
        for deg in (0, 90, 180, 270, 45, 135):
            p = normalize(rot(poly, deg))
            w = bbox(p)[2]
            h = bbox(p)[3]
            if w <= self.BW + 1e-9 and h <= self.BH + 1e-9:
                return p
        return None

    def edge_margin(self, size, limit):
        """件在某个方向上离板边留多少：能留 M(16) 留 M；留不下退到 TRIM(10)；
        连 TRIM 都留不下（基本把板塞满）才允许贴边 0。"""
        if size <= limit - 2.0 * self.M + 1e-9:
            return self.M
        if size <= limit - 2.0 * self.TRIM + 1e-9:
            return self.TRIM
        return 0.0

    def split_poly(self, poly):
        # 面超板竖切：不从中线切（中线切会让上下盖拼缝在同一平面，加固螺丝正好打在拼缝上）。
        # 2026-12-23 新规：占满板的那块不要正好切到板宽（板材边不一定工整），
        # 切在 x0 + 板宽 − 2×TRIM（如 1200−20 = 1180），左右各留 10mm 刀切边；
        # 只有当 1180 切完余料放不进板宽时，才退回切在板宽处（贴边，豁免 10mm 规则）。
        x0, _, x1, _ = bbox(poly)
        xc = x0 + self.BW - 2.0 * self.TRIM
        if (x1 - xc) > self.BW + 1e-9:
            xc = x0 + self.BW
        return (
            normalize(clip_x(poly, xc, False)),
            normalize(clip_x(poly, xc, True)),
        )

    def add_face(self, letter, poly, copies, desc):
        self.face_letters.append(letter)
        # 先试 0/45/90/135/180/270° 整块放；都放不下才“占满一板 + 余料另板”
        whole = self.fit_whole(poly)
        if whole is not None:
            # 命名规则（2026-12-23）：面 = 大写字母 + 连续序号，从 1 开始（不再用裸字母/连字符/M）
            for _ in range(copies):
                self.pieces.append(dict(kind="face", letters=[letter], tag=f"{letter}1",
                                        poly=whole, desc=desc))
            return
        lp, rp = self.split_poly(poly)
        lw, lh = bbox(lp)[2], bbox(lp)[3]
        rw, rh = bbox(rp)[2], bbox(rp)[3]
        min_left = float(self.cfg.get("min_leftover", 300.0))
        if rw < min_left - 1e-6:
            raise SystemExit(
                f"WARN 面 {letter}：裁满一板后剩余仅 {rw:.0f}mm（<{min_left:.0f}），"
                f"请先询问用户再决定")
        if rw > self.BW + 1e-6:
            raise SystemExit(
                f"WARN 面 {letter}：剩余 {rw:.0f}mm 超过板宽 {self.BW:.0f}，"
                f"需要两块以上板，请先询问用户")
        if max(lh, rh) > self.BH + 1e-6:
            raise SystemExit(
                f"WARN 面 {letter}：切开后高度 {max(lh, rh):.0f} 超过板长 {self.BH:.0f}，"
                f"请先询问用户")
        for _ in range(copies):
            for idx, p in enumerate((lp, rp), start=1):
                # 竖切两块接着编号：A1、A2（无连字符）
                self.pieces.append(dict(kind="face", letters=[letter], tag=f"{letter}{idx}",
                                        poly=p, desc=desc))

    def add_edge(self, letter, length, copies, desc, width=None):
        width = self.W_EDGE if width is None else float(width)
        self.edge_letters.append(letter)
        if length > self.SPLIT_MAX:
            # 边条最多从中间断开一次（等分两段），不允许二次分段
            segs = [(length / 2.0, 1), (length / 2.0, 2)]
            desc = desc + " (超板长, 对半切)"
        else:
            segs = [(length, 1)]
        for seg, idx in segs:
            # 边 = 小写字母 + 连续序号（a1、a2…），无连字符
            tag = f"{letter}{idx}"
            for _ in range(copies):
                self.pieces.append(dict(
                    kind="edge", letters=[letter], tag=tag,
                    poly=[(0, 0), (width, 0), (width, seg), (0, seg)],
                    desc=desc,
                ))

    # ---- 构建零件 ----
    def build_pieces(self):
        for el in self.cfg["elbows"]:
            letter = el["face"]
            nom = float(el["nominal"])
            r = float(el["radius"])
            qty = int(el.get("quantity", 1))
            e_out, e_in = el["edges"]
            desc = el.get("desc") or f"弯头 {int(nom)} R{int(r)}"
            poly, d, s, c = elbow_pts(nom, r, self.ALLOW)
            # 每节风管高度可不同：长条宽度随之变化
            w = float(el.get("height", self.W_EDGE))
            self.add_face(letter, poly, qty * 2, desc)
            self.add_edge(e_out, 2 * c + S2 * (s - c), qty, desc + " 外弯", w)
            self.add_edge(e_in, r + r / S2, qty, desc + " 内弯", w)

        for rd in self.cfg["reducers"]:
            letter = rd["face"]
            big = float(rd["big"])
            small = float(rd["small"])
            length = float(rd["length"])
            qty = int(rd.get("quantity", 1))
            e = rd["edge"]
            desc = rd.get("desc") or f"变径 {int(big)}/{int(small)} 长{int(length)}"
            poly, b, t, h = reducer_pts(big, small, length, self.ALLOW, self.STRAIGHT)
            w = float(rd.get("height", self.W_EDGE))
            self.add_face(letter, poly, qty * 2, desc)
            slant = sqrt((b - t) ** 2 + (h - 2 * self.STRAIGHT) ** 2)
            self.add_edge(e, 2 * self.STRAIGHT + slant, qty * 2, desc + " 两侧", w)

    # ---- 嵌套 ----
    def orientations(self, pc):
        base = Polygon(pc["poly"]).buffer(0)
        outs = [base]
        if pc["kind"] == "edge":
            outs.append(srotate(base, 90, origin=(0, 0)))
        res = []
        for o in outs:
            minx, miny, _, _ = o.bounds
            res.append(translate(o, -minx, -miny))
        return res

    def find_pos(self, b, o):
        w = o.bounds[2]
        h = o.bounds[3]
        mx = self.edge_margin(w, self.BW)
        my = self.edge_margin(h, self.BH)
        x0, y0 = mx, my
        x1, y1 = self.BW - mx, self.BH - my
        if w > (x1 - x0) + 1e-6 or h > (y1 - y0) + 1e-6:
            return None
        ys = [y0 + k * self.STEP for k in range(int((y1 - y0 - h) // self.STEP) + 1)]
        xs = [x0 + k * self.STEP for k in range(int((x1 - x0 - w) // self.STEP) + 1)]
        half = self.G / 2.0
        for y in ys:
            for x in xs:
                t = translate(o, x, y)
                # avail 是矩形、t 已归一化，直接比边界即可
                tb = t.bounds
                if tb[0] < x0 - 1e-6 or tb[1] < y0 - 1e-6:
                    continue
                if tb[2] > x1 + 1e-6 or tb[3] > y1 + 1e-6:
                    continue
                buf = None
                ok = True
                for pb, pbox in zip(b["bufs"], b["boxes"]):
                    # 包围盒都隔开 > G 的，一定不相交，省掉 buffer
                    if (tb[0] > pbox[2] or tb[2] < pbox[0]
                            or tb[1] > pbox[3] or tb[3] < pbox[1]):
                        continue
                    if buf is None:
                        buf = t.buffer(half, join_style=2)
                    if buf.intersects(pb):
                        ok = False
                        break
                if not ok:
                    continue
                if buf is None:
                    buf = t.buffer(half, join_style=2)
                return x, y, t, buf
        return None

    @staticmethod
    def _expanded_box(poly, pad):
        b = poly.bounds
        return (b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad)

    def nest(self):
        for pc in self.pieces:
            pc["_area"] = Polygon(pc["poly"]).buffer(0).area
        self.pieces.sort(key=lambda q: -q["_area"])

        boards = []
        for pc in self.pieces:
            ors = self.orientations(pc)
            done = False
            for b in boards:
                for o in ors:
                    pos = self.find_pos(b, o)
                    if pos:
                        x, y, t, buf = pos
                        b["items"].append(dict(pc=pc, x=x, y=y, poly=t))
                        b["bufs"].append(buf)
                        b["boxes"].append(self._expanded_box(t, self.G))
                        done = True
                        break
                if done:
                    break
            if not done:
                o = ors[0]
                w = o.bounds[2]
                h = o.bounds[3]
                x = self.edge_margin(w, self.BW)
                y = self.edge_margin(h, self.BH)
                t = translate(o, x, y)
                b = dict(items=[dict(pc=pc, x=x, y=y, poly=t)],
                         bufs=[t.buffer(self.G / 2.0, join_style=2)],
                         boxes=[self._expanded_box(t, self.G)])
                boards.append(b)
        return boards

    def label_boards(self, boards):
        # 板名 = 板上 面标签（大写+序号，自然排序） + 边标签（小写+序号，自然排序）
        # 例：A1 + 边 a2 → "A1a2"；A1、A3 → "A1A3"（2026-12-23 新命名规则）
        def _key(tag):
            i = 0
            while i < len(tag) and tag[i].isalpha():
                i += 1
            letter, num = tag[:i], tag[i:]
            return (letter, int(num) if num.isdigit() else 0, tag)

        for b in boards:
            fl = sorted({it["pc"]["tag"] for it in b["items"]
                         if it["pc"]["kind"] == "face"}, key=_key)
            el = sorted({it["pc"]["tag"] for it in b["items"]
                         if it["pc"]["kind"] == "edge"}, key=_key)
            b["faces"] = fl
            b["edges"] = el
            b["label"] = "".join(fl) + "".join(el) or "BOARD"

    # ---- 去重 ----
    @staticmethod
    def sig(b):
        return tuple(sorted(
            (it["pc"]["tag"], round(it["x"], 1), round(it["y"], 1),
             round(it["poly"].bounds[2] - it["poly"].bounds[0], 1),
             round(it["poly"].bounds[3] - it["poly"].bounds[1], 1))
            for it in b["items"]))

    def group(self, boards):
        groups = []
        seen = {}
        for b in boards:
            s = self.sig(b)
            if s in seen:
                groups[seen[s]]["count"] += 1
            else:
                seen[s] = len(groups)
                groups.append({"rep": b, "count": 1})
        return groups

    # ---- 余料 ----
    def leftover_cuts(self, b):
        cfg = self.cfg
        cut_off = float(cfg["cut_off"])
        kerf = float(cfg["kerf_half"])
        min_left = float(cfg["min_leftover"])
        ps = [it["poly"] for it in b["items"]]
        minx = min(p.bounds[0] for p in ps)
        maxx = max(p.bounds[2] for p in ps)
        miny = min(p.bounds[1] for p in ps)
        maxy = max(p.bounds[3] for p in ps)
        cuts, leftovers = [], []
        core_y0, core_y1 = 0.0, self.BH
        if miny - cut_off - kerf > min_left + 1e-6:
            y = miny - cut_off
            cuts.append(((0.0, y), (self.BW, y)))
            leftovers.append((0.0, 0.0, self.BW, miny - cut_off - kerf))
            core_y0 = miny - cut_off + kerf
        if self.BH - maxy - cut_off - kerf > min_left + 1e-6:
            y = maxy + cut_off
            cuts.append(((0.0, y), (self.BW, y)))
            leftovers.append((0.0, maxy + cut_off + kerf, self.BW, self.BH))
            core_y1 = maxy + cut_off - kerf
        if core_y1 - core_y0 > min_left + 1e-6:
            if minx - cut_off - kerf > min_left + 1e-6:
                x = minx - cut_off
                cuts.append(((x, core_y0), (x, core_y1)))
                leftovers.append((0.0, core_y0, minx - cut_off - kerf, core_y1))
            if self.BW - maxx - cut_off - kerf > min_left + 1e-6:
                x = maxx + cut_off
                cuts.append(((x, core_y0), (x, core_y1)))
                leftovers.append((maxx + cut_off + kerf, core_y0, self.BW, core_y1))
        return cuts, leftovers

    # ---- 文字 ----
    @staticmethod
    def th_fit(desired, narrow, nchar, floor=60.0):
        h = desired
        if nchar:
            h = min(h, 0.86 * narrow / (0.72 * nchar))
        return max(floor, h)

    # ---- 输出 ----
    @staticmethod
    def new_doc():
        doc = ezdxf.new("R2010", setup=True)
        doc.header["$MEASUREMENT"] = 1
        doc.header["$INSUNITS"] = 4
        for name, col in (("板材", 7), ("零件", 7), ("标注", 7),
                          ("数量", 3), ("余料", 5)):
            if name not in doc.layers:
                doc.layers.add(name, color=col)
        return doc

    def draw_board(self, msp, b, ox, oy, count):
        BW, BH, scale = self.BW, self.BH, self.scale
        msp.add_lwpolyline(
            [(ox, oy), (ox + BW, oy), (ox + BW, oy + BH), (ox, oy + BH)],
            close=True, dxfattribs={"layer": "板材", "color": 1})
        for it in b["items"]:
            pts = [(ox + px, oy + py) for px, py in it["poly"].exterior.coords[:-1]]
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "零件"})
            minx, miny, maxx, maxy = it["poly"].bounds
            cx = ox + (minx + maxx) / 2.0
            cy = oy + (miny + maxy) / 2.0
            w, h = maxx - minx, maxy - miny
            base = max(55.0, min(120.0, 0.14 * min(w, h)))
            th = self.th_fit(scale * base, min(w, h), len(it["pc"]["tag"]))
            msp.add_text(it["pc"]["tag"], dxfattribs={"height": th, "layer": "标注"}) \
                .set_placement((cx, cy), align=TextEntityAlignment.MIDDLE_CENTER)

        msp.add_text(
            b["label"],
            dxfattribs={"height": self.th_fit(90.0 * scale, BW, len(b["label"])),
                        "layer": "标注", "color": 1},
        ).set_placement((ox + 20.0, oy + BH + 40.0),
                        align=TextEntityAlignment.BOTTOM_LEFT)

        if count > 1:
            msp.add_text(
                f"X{count}",
                dxfattribs={"height": 220.0 * scale, "layer": "数量", "color": 3},
            ).set_placement((ox + BW / 2.0, oy + BH + 110.0 * scale),
                            align=TextEntityAlignment.BOTTOM_CENTER)

        cuts, leftovers = self.leftover_cuts(b)
        for (x1, y1), (x2, y2) in cuts:
            msp.add_line((ox + x1, oy + y1), (ox + x2, oy + y2),
                         dxfattribs={"layer": "余料", "color": 5})
        for x0, y0, x1, y1 in leftovers:
            tw, th_ = x1 - x0, y1 - y0
            s = f"{tw:.0f}x{th_:.0f}"
            rotation = 0.0
            if th_ > tw * 1.5:
                hh = min(65.0 * scale, 0.80 * tw, 0.86 * th_ / (0.72 * len(s)))
                rotation = 90.0
            else:
                hh = min(65.0 * scale, 0.80 * th_, 0.86 * tw / (0.72 * len(s)))
            msp.add_text(s, dxfattribs={"height": max(70.0, hh), "layer": "余料",
                                        "color": 5, "rotation": rotation}) \
                .set_placement((ox + (x0 + x1) / 2.0, oy + (y0 + y1) / 2.0),
                               align=TextEntityAlignment.MIDDLE_CENTER)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config", type=Path)
    ap.add_argument("--outdir", type=Path, default=None)
    args = ap.parse_args()

    cfg = dict(DEFAULTS)
    cfg.update(json.loads(args.config.read_text(encoding="utf-8")))
    out = args.outdir or args.config.resolve().parent
    out.mkdir(parents=True, exist_ok=True)
    board_dir = out / "板材"
    board_dir.mkdir(exist_ok=True)
    for f in board_dir.glob("*.dxf"):
        f.unlink()

    max_boards = cfg.get("max_boards")
    step = float(cfg["step"])
    tried = []
    while True:
        tried.append(step)
        nest = Nester(cfg, step=step)
        nest.build_pieces()
        boards = nest.nest()
        # 板数超上限时先加密搜索一次（相当于再挤一挤），仍不行才交给用户决定
        if (max_boards and len(boards) > int(max_boards)
                and step > 5.0 and len(tried) < 2):
            step = max(5.0, step / 2.0)
            continue
        break
    if max_boards and len(boards) > int(max_boards):
        print(f"WARN 需要 {len(boards)} 张板，超过上限 {max_boards}；"
              f"旋转 + 加密搜索后仍放不下，请先询问用户是否截断/加板")
    if len(tried) > 1:
        print(f"INFO 首次 {tried[0]:.0f}mm 步长放不下，已用 {tried[-1]:.1f}mm 重排")
    nest.label_boards(boards)
    groups = nest.group(boards)
    # 同名板（如两块 AJ）加序号，保证 ENG 名唯一
    labs = Counter(g["rep"]["label"].upper() for g in groups)
    seen = Counter()
    for g in groups:
        lab = g["rep"]["label"]
        key = lab.upper()
        if labs[key] > 1:
            seen[key] += 1
            g["rep"]["label"] = f"{lab}{seen[key]}"

    # 单板 DXF
    for gi, g in enumerate(groups, start=1):
        b, cnt = g["rep"], g["count"]
        doc = nest.new_doc()
        nest.draw_board(doc.modelspace(), b, 0, 0, cnt)
        suffix = f"_x{cnt}" if cnt > 1 else ""
        name = f"排版{gi:02d}_{b['label']}{suffix}.dxf"
        doc.saveas(board_dir / name)
        g["file"] = name

    # 总览
    cols = int(cfg["overview_cols"])
    rows = int(cfg["overview_rows"])
    per = cols * rows
    spx = nest.BW + float(cfg["overview_gap_x"])
    spy = nest.BH + float(cfg["overview_gap_y"])
    overviews = []
    for ci in range(0, len(groups), per):
        chunk = groups[ci:ci + per]
        doc = nest.new_doc()
        msp = doc.modelspace()
        for k, g in enumerate(chunk):
            r, c = divmod(k, cols)
            nest.draw_board(msp, g["rep"], c * spx, -r * spy, g["count"])
        p = out / f"排版_总览{ci // per + 1}.dxf"
        doc.saveas(p)
        overviews.append(p.name)

    # manifest
    eng_names = {}
    manifest = {"board_width": nest.BW, "board_length": nest.BH,
                "allowance": nest.ALLOW, "margin": nest.M, "trim_margin": nest.TRIM, "gap": nest.G,
                "cut_off": float(cfg["cut_off"]),
                "piece_total": len(nest.pieces),
                "board_total": sum(g["count"] for g in groups),
                "layouts": []}
    for gi, g in enumerate(groups, start=1):
        b, cnt = g["rep"], g["count"]
        # 大写=板上有面，小写=板上有边，大小写必须保留；X几 = 切几张/份数
        eng = f"{b['label']}X{cnt}"
        key = eng.upper()  # Windows 文件名不区分大小写，仍按大写查冲突
        if key in eng_names:
            print(f"WARN 命名冲突: {eng} 同时出现在 排版{eng_names[key]:02d} "
                  f"和 排版{gi:02d}，请先询问用户")
        eng_names[key] = gi
        cuts, leftovers = nest.leftover_cuts(b)
        manifest["layouts"].append({
            "index": gi,
            "label": b["label"],
            "count": cnt,
            "eng_name": eng,
            "dxf": g["file"],
            "leftovers": [{"x0": round(a, 1), "y0": round(bb, 1),
                           "x1": round(c, 1), "y1": round(d, 1)}
                          for a, bb, c, d in leftovers],
            "items": [
                {"tag": it["pc"]["tag"], "desc": it["pc"]["desc"],
                 "w": round(it["poly"].bounds[2] - it["poly"].bounds[0], 1),
                 "h": round(it["poly"].bounds[3] - it["poly"].bounds[1], 1)}
                for it in b["items"]
            ],
        })
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # 报告
    fc = Counter(it["pc"]["tag"] for b in boards for it in b["items"]
                 if it["pc"]["kind"] == "face")
    ec = Counter(it["pc"]["tag"] for b in boards for it in b["items"]
                 if it["pc"]["kind"] == "edge")
    real_boards = sum(g["count"] for g in groups)
    lines = [f"共需 {real_boards} 张板（{nest.BW:.0f}x{nest.BH:.0f}），"
             f"{len(groups)} 种排版，{len(nest.pieces)} 块零件", ""]
    lines.append("面块: " + ", ".join(f"{k}x{v}" for k, v in sorted(fc.items())))
    lines.append("边块: " + ", ".join(f"{k}x{v}" for k, v in sorted(ec.items())))
    lines.append("")
    tot_used = tot_area = 0.0
    for gi, g in enumerate(groups, start=1):
        b, cnt = g["rep"], g["count"]
        used = sum(it["poly"].area for it in b["items"])
        tot_used += used * cnt
        tot_area += nest.BW * nest.BH * cnt
        cuts, leftovers = nest.leftover_cuts(b)
        cuttxt = ""
        if leftovers:
            cuttxt = "  余料: " + ", ".join(
                f"{c - a:.0f}x{d - bb:.0f}" for a, bb, c, d in leftovers)
        lines.append(f"排版{gi:02d} [{b['label']}] x{cnt}  "
                     f"{len(b['items'])}块/张 利用率={used / (nest.BW * nest.BH) * 100:4.1f}%{cuttxt}")
        for it in b["items"]:
            mnx, mny, mxx, mxy = it["poly"].bounds
            lines.append(f"    {it['pc']['tag']:<5} {mxx - mnx:7.1f} x "
                         f"{mxy - mny:7.1f}  {it['pc']['desc']}")
    lines.insert(1, f"总利用率 {tot_used / tot_area * 100:.1f}%   "
                    f"材料 {tot_area / 1e6:.2f} m2")
    lines.insert(2, f"总览: {' / '.join(overviews)}")
    (out / "排版说明.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:3]))
    print(f"... {len(groups)} 种排版 / {real_boards} 张")


if __name__ == "__main__":
    main()
