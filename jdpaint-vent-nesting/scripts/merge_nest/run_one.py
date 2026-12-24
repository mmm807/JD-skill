# -*- coding: utf-8 -*-
import sys, os, time, pickle, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from engine import *
ap = argparse.ArgumentParser()
ap.add_argument("--rule", default="best")
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--noise", type=float, default=0.0)
ap.add_argument("--step", type=float, default=20.0)
ap.add_argument("--out", default="")
ap.add_argument("--band", type=float, default=0.0)
a = ap.parse_args()
pcs = build_pieces()
t0=time.time()
pk = Packer(pcs, step=a.step)
import random
rng = random.Random(a.seed)
if a.noise > 0:
    order = sorted(range(len(pcs)), key=lambda i: -pcs[i]["area"] * (1 + rng.uniform(-a.noise, a.noise)))
elif a.band > 0:
    # 面积分档内随机打乱
    idx = sorted(range(len(pcs)), key=lambda i: -pcs[i]["area"])
    order=[]; grp=[]
    for i in idx:
        if grp and pcs[grp[0]]["area"] * (1+a.band) < pcs[i]["area"]:
            rng.shuffle(grp); order += grp; grp=[]
        grp.append(i)
    rng.shuffle(grp); order += grp
else:
    order = sorted(range(len(pcs)), key=lambda i: -pcs[i]["area"])
boards = pk.nest(order, rule=a.rule)
res = dict(rule=a.rule, seed=a.seed, noise=a.noise, band=a.band, step=a.step, nboards=len(boards), util=util(boards),
           time=time.time()-t0,
           boards=[[(pcs[it["pi"]]["tag"], it["deg"], round(it["x"],1), round(it["y"],1)) for it in b["items"]] for b in boards])
print(f"rule={a.rule} seed={a.seed} noise={a.noise} band={a.band} step={a.step}: boards={len(boards)} util={res['util']*100:.2f}% t={res['time']:.0f}s", flush=True)
if a.out:
    pickle.dump(res, open(a.out, "wb"))
