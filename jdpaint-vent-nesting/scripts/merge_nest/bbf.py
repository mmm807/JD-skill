# -*- coding: utf-8 -*-
"""板-板填满式贪心（BBF）：取最大未排件开新板 → 立即用剩余件中最大能放下的件反复填满本板 → 下一板。"""
import sys, os, time, random, pickle, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2
cv2.setNumThreads(1)
from engine import BW, BH, Packer, build_pieces, util

ap = argparse.ArgumentParser()
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--noise", type=float, default=0.0)
ap.add_argument("--step", type=float, default=10.0)
ap.add_argument("--out", required=True)
a = ap.parse_args()
t0 = time.time()
pcs = build_pieces()
pk = Packer(pcs, step=a.step)
rng = random.Random(a.seed)
rem = set(range(len(pcs)))
boards = []
while rem:
    anchor = max(rem, key=lambda i: pcs[i]["area"] * (1 + (rng.uniform(-a.noise, a.noise) if a.noise else 0)))
    b = pk.new_board()
    assert pk.place_one(b, anchor)
    rem.discard(anchor)
    # 反复用最大可放件填满本板
    while True:
        placed = False
        for pi in sorted(rem, key=lambda i: -pcs[i]["area"]):
            if b["used"] + pcs[pi]["area"] > BW * BH * 0.985 + 1e-6:
                continue
            # 记录状态以便失败回退：用试探放置（失败不修改 board）
            if pk.place_one(b, pi):
                rem.discard(pi)
                placed = True
                break
        if not placed:
            break
    boards.append(b)
res = dict(seed=a.seed, noise=a.noise, step=a.step, nboards=len(boards), util=util(boards), time=time.time() - t0,
           boards=[[(it["pi"], it["deg"], round(it["x"], 1), round(it["y"], 1)) for it in b["items"]] for b in boards],
           tags=[p["tag"] for p in pcs])
pickle.dump(res, open(a.out, "wb"))
print(f"BBF seed={a.seed} noise={a.noise}: boards={len(boards)} util={res['util']*100:.2f}% t={res['time']:.0f}s", flush=True)
