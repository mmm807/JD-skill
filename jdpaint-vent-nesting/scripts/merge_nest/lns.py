# -*- coding: utf-8 -*-
"""LNS（大邻域搜索）：在初始可行排料解上，反复拆掉最差的 1~3 张板，
把零件重新塞回其它板的空隙 / 新板，板数减少或最差板变好则接受。

用法:
    python lns.py --init results_ms/r_xxx.pkl --out results_lns/lns_xxx.pkl --iters 400 --seed 1
"""
from __future__ import annotations

import argparse
import os
import pickle
import random
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
from engine import BW, BH, Packer, build_pieces, util  # noqa: E402

BA = BW * BH


def items_to_pi(tags_boards, pcs):
    """把 tag 列表形式的解转换为 pi 索引解（同 tag 可互换）。"""
    pool = defaultdict(list)
    for i, p in enumerate(pcs):
        pool[p["tag"]].append(i)
    out = []
    for b in tags_boards:
        bi = []
        for t, deg, x, y in b:
            pi = pool[t].pop()
            bi.append((pi, deg, x, y))
        out.append(bi)
    return out


def load_res(path, pcs):
    res = pickle.load(open(path, "rb"))
    if res["boards"] and isinstance(res["boards"][0][0][0], str):
        return res, items_to_pi(res["boards"], pcs)
    # already pi-indexed [(pi,deg,x,y)]
    return res, [list(b) for b in res["boards"]]


class State:
    def __init__(self, pk, boards_items):
        self.pk = pk
        self.boards = [self.build(pk, items) for items in boards_items]

    @staticmethod
    def build(pk, items):
        from shapely.affinity import translate
        b = pk.new_board()
        for pi, deg, x, y in items:
            g = m = None
            for d, gg, mm in pk.oris[pi]:
                if d == deg:
                    g, m = gg, mm
                    break
            if g is None:
                raise ValueError(f"orientation {deg} not found for piece {pi} {pk.pieces[pi]['tag']} degs={[d for d,_,_ in pk.oris[pi]]}")
            t = translate(g, x, y)
            buf = translate(m[3], x, y)
            pk.add(b, pi, deg, x, y, t, buf)
        return b

    def _build(self, items):
        return State.build(self.pk, items)

    def items_of(self, b):
        return [(it["pi"], it["deg"], it["x"], it["y"]) for it in b["items"]]

    def utils(self):
        return sorted(b["used"] / BA for b in self.boards)


def try_insert(pk, boards, pi, cand_order):
    """尝试放入 boards[cand_order] 中任意一张板；成功返回 index 并写入，失败 -1。"""
    pc_area = pk.pieces[pi]["area"]
    for bi in cand_order:
        b = boards[bi]
        if b["used"] + pc_area > BA + 1e-6:
            continue
        if pk.place_one(b, pi):
            return bi
    return -1


def lns_worker(seed, init_path, out_path, iters, time_limit, extra_deg=None):
    cv2.setNumThreads(1)
    rng = random.Random(seed)
    pcs = build_pieces()
    pk = Packer(pcs, step=20.0)
    _, boards_items = load_res(init_path, pcs)
    st = State(pk, boards_items)
    best_n = len(st.boards)
    best_items = [st.items_of(b) for b in st.boards]
    best_util = util(st.boards)
    cur_score = tuple(st.utils())
    t0 = time.time()
    last_imp = time.time()
    it = 0
    log = []
    for it in range(iters):
        if time.time() - t0 > time_limit:
            break
        n = len(st.boards)
        utils = [b["used"] / BA for b in st.boards]
        # 选要拆的板：偏向最差的板
        if rng.random() < 0.75:
            order = sorted(range(n), key=lambda i: utils[i])
            k = rng.choice([1, 1, 1, 2, 2, 3])
            # 从最差的 k 张里随机取
            targets = order[:k]
        else:
            k = rng.choice([1, 2, 2, 3, 4])
            targets = rng.sample(range(n), k)
        F = []
        keep = []
        for i, b in enumerate(st.boards):
            if i in targets:
                F.extend(st.items_of(b))
            else:
                keep.append(State._build(pk, st.items_of(b)))
        # 重排 F 的插入顺序
        mode = rng.random()
        if mode < 0.35:
            rng.shuffle(F)
        elif mode < 0.7:
            F.sort(key=lambda t: -pcs[t[0]]["area"] * (1 + rng.uniform(-0.3, 0.3)))
        elif mode < 0.85:
            F.sort(key=lambda t: pcs[t[0]]["area"] * (1 + rng.uniform(-0.3, 0.3)))
        else:
            F.sort(key=lambda t: -pcs[t[0]]["area"])
        # 候选板顺序策略
        bmode = rng.random()
        new_boards = []
        leftover = []
        all_boards = keep
        for pi, deg, x, y in F:
            m = len(all_boards)
            if bmode < 0.55:
                cand = sorted(range(m), key=lambda i: -all_boards[i]["used"])
            elif bmode < 0.75:
                cand = sorted(range(m), key=lambda i: all_boards[i]["used"] / BA - rng.uniform(0, 0.15))
            else:
                cand = list(range(m))
                rng.shuffle(cand)
            ok = try_insert(pk, all_boards, pi, cand)
            if ok < 0:
                leftover.append((pi, deg, x, y))
        for pi, deg, x, y in leftover:
            nb = pk.new_board()
            if not pk.place_one(nb, pi):
                raise RuntimeError("cannot place on empty board")
            all_boards.append(nb)
        new_n = len(all_boards)
        new_score = tuple(sorted(b["used"] / BA for b in all_boards))
        accept = False
        if new_n < n:
            accept = True
        elif new_n == n and new_score > cur_score:
            accept = True
        elif new_n == n and rng.random() < 0.02:
            accept = True
        if accept:
            st.boards = all_boards
            cur_score = new_score
            if new_n < best_n:
                best_n = new_n
                best_items = [st.items_of(b) for b in st.boards]
                best_util = util(st.boards)
                last_imp = time.time()
                log.append((it, new_n, round(best_util * 100, 2), round(time.time() - t0, 1)))
                print(f"[seed {seed}] it={it} boards={new_n} util={best_util*100:.2f}% target_k={k} t={time.time()-t0:.0f}s", flush=True)
                pickle.dump(dict(seed=seed, nboards=best_n, util=best_util, boards=best_items,
                                 tags=[p["tag"] for p in pcs], log=log), open(out_path + ".tmp", "wb"))
                os.replace(out_path + ".tmp", out_path)
        # 卡住太久则回退到 best
        if time.time() - last_imp > 240 and best_n < len(st.boards):
            st = State(pk, best_items)
            cur_score = tuple(st.utils())
            last_imp = time.time()
    pickle.dump(dict(seed=seed, nboards=best_n, util=best_util, boards=best_items,
                     tags=[p["tag"] for p in pcs], log=log), open(out_path + ".tmp", "wb"))
    os.replace(out_path + ".tmp", out_path)
    print(f"[seed {seed}] done iters={it+1} best={best_n} util={best_util*100:.2f}% t={time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--time", type=float, default=1800)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    lns_worker(a.seed, a.init, a.out, a.iters, a.time)
