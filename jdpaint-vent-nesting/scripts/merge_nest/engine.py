# -*- coding: utf-8 -*-
"""合并排料引擎（通用）：把 pieces_frozen.json 里的既有切块在同一规格板上重排。

沿用原项目 FastNester 的放置规则（4mm 占用栅格 + cv2 模板匹配 + shapely 精确复核）：
  - 留边 16 / 件间距 16（8mm 刀）；宽/高超过 板宽-2*16 的大件允许贴边（0 边距）。
  - 所有件可 0/90/180/270 平面内旋转（不去镜像）。
  - 仅重排现有切块，不再新增任何切割。
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path

import cv2
import numpy as np
from shapely.affinity import rotate as srotate, translate
from shapely.geometry import Polygon

BW, BH, M, G = 1200.0, 2440.0, 16.0, 16.0
HERE = Path(__file__).resolve().parent


def make_cfg(step=20.0):
    return {"board_width": BW, "board_length": BH, "margin": M, "gap": G,
            "step": step, "cut_off": 10.0, "kerf_half": 4.0, "min_leftover": 300.0}


def load_pieces(path=None):
    """读冻结快照 pieces_frozen.json（list of {src,tag,kind,letters,desc,poly}），归一化到左下角。"""
    path = Path(path) if path else Path(os.environ.get("MERGE_PIECES_JSON", HERE / "pieces_frozen.json"))
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    res = []
    for d in data:
        g = Polygon(d["poly"]).buffer(0)
        mnx, mny = g.bounds[0], g.bounds[1]
        g = translate(g, -mnx, -mny)
        res.append(dict(kind=d["kind"], letters=list(d.get("letters") or [d["tag"]]), tag=d["tag"],
                        desc=d.get("desc", ""), src=d.get("src", ""), geom=g, area=g.area))
    return res


def build_pieces():
    return load_pieces()


def _norm_geom(g):
    mnx, mny, _, _ = g.bounds
    return translate(g, -mnx, -mny)


class Packer:
    RES = 4.0

    def __init__(self, pieces, step=20.0):
        self.pieces = pieces
        self.STEP = step
        self.Wc = int(round(BW / self.RES))
        self.Hc = int(round(BH / self.RES))
        # 每块的旋转朝向（0/90/180/270，去重）
        self.oris = {}
        for i, pc in enumerate(pieces):
            lst = []
            seen = set()
            for deg in (0, 90, 180, 270):
                g = _norm_geom(srotate(pc["geom"], deg, origin=(0, 0)))
                b = g.bounds
                key = (round(b[2], 1), round(b[3], 1),
                       round(abs(g.area - pc["area"]), 2))
                # 更严格去重：顶点坐标取整比较
                kc = tuple((round(x, 1), round(y, 1)) for x, y in g.exterior.coords)
                if kc in seen:
                    continue
                seen.add(kc)
                lst.append((deg, g, self._meta(g)))
            self.oris[i] = lst

    def _meta(self, o):
        w, h = o.bounds[2], o.bounds[3]
        tw = max(1, int(ceil(w / self.RES - 1e-9)))
        th = max(1, int(ceil(h / self.RES - 1e-9)))
        buf = o.buffer(G / 2.0, join_style=2)
        tmpl = np.zeros((th, tw), dtype=np.uint8)
        geoms = [buf] if buf.geom_type == "Polygon" else list(buf.geoms)
        for gg in geoms:
            pts = np.asarray(gg.exterior.coords, dtype=np.float64) / self.RES
            cv2.fillPoly(tmpl, [np.round(pts).astype(np.int32)], 1)
        return (tmpl, w, h, buf, tw, th)

    def new_board(self):
        return dict(items=[], bufs=[], boxes=[], used=0.0,
                    occ=np.zeros((self.Hc, self.Wc), dtype=np.uint8))

    def find_pos(self, b, g, meta, prefer="bl"):
        tmpl, w, h, buf, tw, th = meta
        mx = M if w <= BW - 2 * M else 0.0
        my = M if h <= BH - 2 * M else 0.0
        xmax = BW - mx - w
        ymax = BH - my - h
        if xmax < -1e-6 or ymax < -1e-6:
            return None
        STEP = self.STEP
        xs = [mx + k * STEP for k in range(int((xmax - mx) // STEP + 1e-9) + 1)]
        ys = [my + k * STEP for k in range(int((ymax - my) // STEP + 1e-9) + 1)]
        xis = np.array([int(round(x / self.RES)) for x in xs], dtype=np.int32)
        yis = np.array([int(round(y / self.RES)) for y in ys], dtype=np.int32)
        res = cv2.matchTemplate(b["occ"], tmpl, cv2.TM_CCORR)
        if res.ndim != 2:
            return None
        row_idx = yis[(yis >= 0) & (yis < res.shape[0])]
        col_idx = xis[(xis >= 0) & (xis < res.shape[1])]
        if len(row_idx) == 0 or len(col_idx) == 0:
            return None
        sub = res[np.ix_(row_idx, col_idx)]
        rows, cols = np.where(sub < 0.5)
        if len(rows) == 0:
            return None
        for r, c in zip(rows.tolist(), cols.tolist()):
            x = float(xis[c]) * self.RES
            y = float(yis[r]) * self.RES
            tbuf = translate(buf, x, y)
            ok = True
            for pb in b["bufs"]:
                if tbuf.intersects(pb):
                    ok = False
                    break
            if not ok:
                continue
            return x, y, translate(g, x, y), tbuf
        return None

    def add(self, b, pi, deg, x, y, t, buf):
        pc = self.pieces[pi]
        meta = self._meta(t) if False else None
        # 用已旋转朝向的 meta 重新栅格化戳印
        for d, g, m in self.oris[pi]:
            if d == deg:
                tmpl, w, h, _, tw, th = m
                break
        xi = int(round(x / self.RES))
        yi = int(round(y / self.RES))
        b["occ"][yi:yi + th, xi:xi + tw] |= tmpl
        b["items"].append(dict(pi=pi, deg=deg, x=x, y=y, poly=t, area=pc["area"]))
        b["bufs"].append(buf)
        b["boxes"].append((t.bounds[0] - G, t.bounds[1] - G, t.bounds[2] + G, t.bounds[3] + G))
        b["used"] += pc["area"]

    def place_one(self, b, pi):
        """在板 b 上放第 pi 块，返回 True/False。朝向按 oris 顺序取第一个能放下的。"""
        for deg, g, m in self.oris[pi]:
            pos = self.find_pos(b, g, m)
            if pos:
                x, y, t, buf = pos
                self.add(b, pi, deg, x, y, t, buf)
                return True
        return False

    def nest(self, order, rule="first", boards=None, progress=False):
        """order: piece indices 顺序；rule: first=首个可放板 / best=已占面积最大的板优先。"""
        idx2i = {id(pc): i for i, pc in enumerate(self.pieces)}
        if boards is None:
            boards = []
        order = [idx2i[id(pc)] if not isinstance(pc, int) else pc for pc in order]
        t0 = time.time()
        for k, pi in enumerate(order):
            pc = self.pieces[pi]
            cand = []
            for b in boards:
                if b["used"] + pc["area"] > BW * BH + 1e-6:
                    continue
                # 包围盒粗筛
                cand.append(b)
            if rule == "best":
                cand.sort(key=lambda b: -b["used"])
            done = False
            for b in cand:
                if self.place_one(b, pi):
                    done = True
                    break
            if not done:
                b = self.new_board()
                boards.append(b)
                if not self.place_one(b, pi):
                    raise RuntimeError(f"piece {pc['tag']} cannot fit empty board")
            if progress and (k % 25 == 0 or k == len(order) - 1):
                print(f"  [{k+1:3d}/{len(order)}] boards={len(boards)} t={time.time()-t0:.1f}s", flush=True)
        return boards


def util(boards):
    a = sum(b["used"] for b in boards)
    return a / (BW * BH * len(boards))
