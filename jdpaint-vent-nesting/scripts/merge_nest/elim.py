# -*- coding: utf-8 -*-
"""定向"清板"搜索（eject-to-empty）：
从当前解出发，按「板上成品面积从小到大」挑 1 张或 2 张板作为被清空的供体，
把它们的零件反复尝试塞进其余板的空隙（多轮随机顺序 + 随机候选板顺序），
全部塞进 → 少一张板，保存并继续；否则换下一个供体。

用法: python elim.py --init sol.pkl --out out.pkl --time 900 --seed 1 --step 10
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


def validate(pcs, items_boards):
    pis = [it[0] for b in items_boards for it in b]
    assert len(pis) == len(pcs) and len(set(pis)) == len(pcs), "invalid piece multiset"


def try_evacuate(pk, keep_items, F_pis, rng, attempts, time_limit=None, cap=60):
    """把 F_pis 塞进 keep boards 的空隙。成功返回 (work_boards, None)，失败返回 (None, best_leftover)。"""
    work = [State.build(pk, items) for items in keep_items]
    orig = [list(items) for items in keep_items]
    best_left = 10 ** 9
    for att in range(attempts):
        if time_limit and time.time() > time_limit:
            break
        modified = {}
        mode = rng.random()
        if mode < 0.3:
            order = sorted(F_pis, key=lambda pi: -pk.pieces[pi]["area"])
        elif mode < 0.45:
            order = sorted(F_pis, key=lambda pi: pk.pieces[pi]["area"])
        else:
            order = list(F_pis)
            rng.shuffle(order)
        bmode = rng.random()
        if bmode < 0.5:
            cand_base = sorted(range(len(work)), key=lambda i: work[i]["used"])   # 最空的先试
            cand_base.reverse()  # 最满的优先（best-fit）
        elif bmode < 0.75:
            cand_base = sorted(range(len(work)), key=lambda i: work[i]["used"])
        else:
            cand_base = list(range(len(work)))
            rng.shuffle(cand_base)
        leftover = []
        for pi in order:
            area = pk.pieces[pi]["area"]
            placed = False
            tried = 0
            for i in cand_base:
                b = work[i]
                if b["used"] + area > BA * 0.985 + 1e-6:
                    continue
                if pk.place_one(b, pi):
                    modified.setdefault(i, orig[i])
                    placed = True
                    break
                tried += 1
                if tried >= cap:
                    break
            if not placed:
                leftover.append(pi)
        if not leftover:
            return work, None
        if len(leftover) < best_left:
            best_left = len(leftover)
        for i, items in modified.items():
            work[i] = State.build(pk, items)
    return None, best_left


def worker(seed, init_path, out_path, time_limit, step=10.0):
    cv2.setNumThreads(1)
    rng = random.Random(seed)
    pcs = build_pieces()
    pk = Packer(pcs, step=step)
    _, boards_items = load_res(init_path, pcs)
    st = State(pk, boards_items)
    validate(pcs, [st.items_of(b) for b in st.boards])
    best_n = len(st.boards)
    t0 = time.time()
    last_log = 0
    print(f"[seed {seed}] start boards={best_n} util={util(st.boards)*100:.2f}% step={step}", flush=True)
    while time.time() - t0 < time_limit:
        n = len(st.boards)
        infos = []
        for i, b in enumerate(st.boards):
            infos.append((b["used"], i, [it["pi"] for it in b["items"]]))
        infos.sort()  # 成品面积最小的板优先当供体
        improved = False
        # ---- 单板清空 ----
        donors = [x for x in infos[: min(24, n)]]
        rng.shuffle(donors)
        for used, di, F in donors:
            if time.time() - t0 > time_limit:
                break
            keep_items = [st.items_of(b) for j, b in enumerate(st.boards) if j != di]
            work, left = try_evacuate(pk, keep_items, F, rng, attempts=8, time_limit=t0 + time_limit)
            if work is not None:
                assert sum(b["used"] for b in work) + used <= sum(b["used"] for b in st.boards) + 1
                st.boards = work
                validate(pcs, [st.items_of(b) for b in st.boards])
                best_n = len(st.boards)
                print(f"[seed {seed}] ELIM1 donor#{di}({used/1e6:.2f}m2) -> boards={best_n} util={util(st.boards)*100:.2f}% t={time.time()-t0:.0f}s", flush=True)
                save(out_path, seed, st, pcs)
                improved = True
                break
        if improved:
            continue
        # ---- 两板一起清空 ----
        pool = [x for x in infos[: min(14, n)]]
        for _ in range(8):
            if time.time() - t0 > time_limit:
                break
            a, b = rng.sample(pool, 2)
            (ua, ia, Fa), (ub, ib, Fb) = a, b
            if ua + ub > BA * 2.2:
                pass
            keep_items = [st.items_of(bb) for j, bb in enumerate(st.boards) if j not in (ia, ib)]
            F = Fa + Fb
            work, left = try_evacuate(pk, keep_items, F, rng, attempts=8, time_limit=t0 + time_limit)
            if work is not None:
                st.boards = work
                validate(pcs, [st.items_of(b) for b in st.boards])
                best_n = len(st.boards)
                print(f"[seed {seed}] ELIM2 donors#{ia},{ib} -> boards={best_n} util={util(st.boards)*100:.2f}% t={time.time()-t0:.0f}s", flush=True)
                save(out_path, seed, st, pcs)
                improved = True
                break
        if improved:
            continue
        if time.time() - last_log > 20:
            last_log = time.time()
            print(f"[seed {seed}] .. no elimination, boards={best_n} t={time.time()-t0:.0f}s", flush=True)
        # 没有可清空的板：做若干次 lns 式扰动（拆 k 板重排，接受同板数更均衡的）以改变结构
        for _ in range(4):
            k = rng.choice([2, 3, 4])
            targets = set(rng.sample(range(n), k))
            F = []
            keep_items = []
            for j, b in enumerate(st.boards):
                if j in targets:
                    F.extend([it["pi"] for it in b["items"]])
                else:
                    keep_items.append(st.items_of(b))
            work, left = try_evacuate(pk, keep_items, F, rng, attempts=6, time_limit=t0 + time_limit)
            if work is not None:
                # k 张板的零件塞进了其余板的空隙 → 板数直接 -k（极好）
                st.boards = work
                validate(pcs, [st.items_of(b) for b in st.boards])
                best_n = len(st.boards)
                print(f"[seed {seed}] RUIN k={k} -> boards={best_n} util={util(st.boards)*100:.2f}% t={time.time()-t0:.0f}s", flush=True)
                save(out_path, seed, st, pcs)
                break
    save(out_path, seed, st, pcs)
    print(f"[seed {seed}] done boards={best_n} util={util(st.boards)*100:.2f}% t={time.time()-t0:.0f}s", flush=True)


def save(out_path, seed, st, pcs):
    items = [[(it["pi"], it["deg"], it["x"], it["y"]) for it in b["items"]] for b in st.boards]
    pickle.dump(dict(seed=seed, nboards=len(items), util=util(st.boards), boards=items,
                     tags=[p["tag"] for p in pcs]), open(out_path + ".tmp", "wb"))
    os.replace(out_path + ".tmp", out_path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--time", type=float, default=600)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--step", type=float, default=10.0)
    a = ap.parse_args()
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    worker(a.seed, a.init, a.out, a.time, a.step)
