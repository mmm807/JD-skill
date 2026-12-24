# -*- coding: utf-8 -*-
"""LNS v2（簇拆解重排，修正版）：每次挑 2~8 张板，把它们的零件全部拿出，
用随机化贪心在空板上重新排（可先把零件塞回未拆板空隙，剩余再在空板重排）。
新板数更少（或同板数但最差板变好）则接受；记录全局最优。

所有修改都在重建的工作副本上进行，未接受则丢弃，不会污染当前解。
"""
from __future__ import annotations

import argparse
import os
import pickle
import random
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
from engine import BW, BH, Packer, build_pieces, util  # noqa: E402
from lns import State, load_res  # noqa: E402

BA = BW * BH


def validate(pcs, boards):
    pis = [it["pi"] for b in boards for it in b["items"]]
    c = Counter(pis)
    assert len(pis) == len(pcs), f"piece count {len(pis)} != {len(pcs)}"
    assert all(v == 1 for v in c.values()), "duplicate pieces"
    assert len(set(pis)) == len(pcs)


def pack_fresh(pk, items, rng, noise=0.25, rule=None):
    if rule is None:
        rule = "first" if rng.random() < 0.6 else "best"
    mode = rng.random()
    if mode < 0.45:
        items = sorted(items, key=lambda it: -pk.pieces[it[0]]["area"] * (1 + rng.uniform(-noise, noise)))
    elif mode < 0.7:
        items = list(items)
        rng.shuffle(items)
    else:
        items = sorted(items, key=lambda it: -pk.pieces[it[0]]["area"])
    boards = []
    for it in items:
        pi = it[0]
        placed = False
        if rule == "best":
            cand = sorted(range(len(boards)), key=lambda i: -boards[i]["used"])
        else:
            cand = range(len(boards))
        for i in cand:
            if boards[i]["used"] + pk.pieces[pi]["area"] > BA + 1e-6:
                continue
            if pk.place_one(boards[i], pi):
                placed = True
                break
        if not placed:
            nb = pk.new_board()
            if not pk.place_one(nb, pi):
                raise RuntimeError("cannot place " + pk.pieces[pi]["tag"])
            boards.append(nb)
    return boards


def lns2_worker(seed, init_path, out_path, time_limit, step=20.0):
    cv2.setNumThreads(1)
    rng = random.Random(seed)
    pcs = build_pieces()
    pk = Packer(pcs, step=step)
    _, boards_items = load_res(init_path, pcs)
    st = State(pk, boards_items)
    validate(pcs, st.boards)
    best_n = len(st.boards)
    best_items = [st.items_of(b) for b in st.boards]
    best_util = util(st.boards)
    cur_score = tuple(st.utils())
    t0 = time.time()
    last_imp = time.time()
    it = 0
    acc = 0
    while time.time() - t0 < time_limit:
        it += 1
        n = len(st.boards)
        utils = [b["used"] / BA for b in st.boards]
        r = rng.random()
        if r < 0.55:
            w = [(1 - u) ** 2 + 0.02 for u in utils]
            k = rng.choice([2, 2, 3, 3, 4, 4, 5, 6, 7, 8])
            cand = list(range(n))
            targets = []
            for _ in range(k):
                tot = sum(w[i] for i in cand)
                x = rng.random() * tot
                accw = 0
                for i in cand:
                    accw += w[i]
                    if accw >= x:
                        targets.append(i)
                        cand.remove(i)
                        break
            targets.sort()
        else:
            k = rng.choice([2, 3, 3, 4, 5, 6, 8])
            targets = sorted(rng.sample(range(n), min(k, n)))
        tset = set(targets)
        F = []
        keep_src = []
        for i, b in enumerate(st.boards):
            if i in tset:
                F.extend(st.items_of(b))
            else:
                keep_src.append(b)
        # 工作副本（不与当前解共享对象）
        keep = [State.build(pk, st.items_of(b)) for b in keep_src]
        if rng.random() < 0.5:
            rng.shuffle(F)
            rest = []
            bm = rng.random()
            for ft in F:
                pi = ft[0]
                m = len(keep)
                if bm < 0.6:
                    cand_b = sorted(range(m), key=lambda i: -keep[i]["used"])[:24]
                else:
                    cand_b = rng.sample(range(m), min(m, 24))
                ok = -1
                for i in cand_b:
                    if keep[i]["used"] + pk.pieces[pi]["area"] > BA + 1e-6:
                        continue
                    if pk.place_one(keep[i], pi):
                        ok = i
                        break
                if ok < 0:
                    rest.append(ft)
        else:
            rest = F
        new_boards = pack_fresh(pk, rest, rng, noise=rng.choice([0.15, 0.25, 0.4])) if rest else []
        all_boards = keep + new_boards
        new_n = len(all_boards)
        new_score = tuple(sorted(b["used"] / BA for b in all_boards))
        accept = False
        if new_n < n:
            accept = True
        elif new_n == n and new_score > cur_score:
            accept = True
        elif new_n == n and rng.random() < 0.03:
            accept = True
        if accept:
            acc += 1
            st.boards = all_boards
            cur_score = new_score
            if new_n < best_n:
                validate(pcs, st.boards)
                best_n = new_n
                best_items = [st.items_of(b) for b in st.boards]
                best_util = util(st.boards)
                last_imp = time.time()
                print(f"[seed {seed}] it={it} boards={new_n} util={best_util*100:.2f}% k={k} t={time.time()-t0:.0f}s", flush=True)
                pickle.dump(dict(seed=seed, nboards=best_n, util=best_util, boards=best_items,
                                 tags=[p["tag"] for p in pcs], acc=acc, iters=it),
                            open(out_path + ".tmp", "wb"))
                os.replace(out_path + ".tmp", out_path)
        if it % 20 == 0:
            print(f"[seed {seed}] .. it={it} best={best_n} cur={len(st.boards)} acc={acc} t={time.time()-t0:.0f}s", flush=True)
        if time.time() - last_imp > 180:
            st = State(pk, best_items)
            cur_score = tuple(st.utils())
            last_imp = time.time()
    validate(pcs, st.boards)
    pickle.dump(dict(seed=seed, nboards=best_n, util=best_util, boards=best_items,
                     tags=[p["tag"] for p in pcs], acc=acc, iters=it), open(out_path + ".tmp", "wb"))
    os.replace(out_path + ".tmp", out_path)
    print(f"[seed {seed}] done iters={it} acc={acc} best={best_n} util={best_util*100:.2f}% t={time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--time", type=float, default=600)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--step", type=float, default=20.0)
    a = ap.parse_args()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    lns2_worker(a.seed, a.init, a.out, a.time, a.step)
