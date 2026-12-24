#!/usr/bin/env python3
"""Convert a compliant PackingSolver solution into the project's layout pickle.

Current compliant scheme ("52 big alone + rest"):
  * 52 big pieces (bbox width = 1200 > 1168): each on its own board, deg 0, placed at (0, 16)
    -> x margin 0 allowed (w > 1168), y margins 16 (h <= 2148 <= 2408), no overlap.
  * 246 ordinary pieces: from an irregular PackingSolver certificate produced with
    bin 1168 x 2408, item-item spacing 16, 4 rotations (ps_rest*.json); local bin coords are
    shifted by (+16, +16) so all four margins become 16 on the real 1200 x 2440 board.

The output pickle is directly consumable by src/export.py:
    {"boards": [[(pi, deg, x, y), ...], ...], "meta": {...}, "nboards": N}
where (x, y) is the lower-left corner of the rotated+normalised polygon (minx=miny=0), and
`deg` matches an entry of engine.Packer(pcs, step=10).oris[pi] (verified geometrically by
comparing the placed polygon with the engine's rotated geometry).

Usage:
  set MERGE_PIECES_JSON=.../src/pieces_v3.json
  python ps_solution_to_pickle.py --rest-cert rest_A_480s_certificate.json \
      --group-map ps_group_map_rest.json --pieces ../../src/pieces_v3.json --out best_ps.pkl
"""
from __future__ import annotations

import argparse
import json
import math
import os
import pickle
import sys
import time
from collections import defaultdict
from pathlib import Path

from shapely.geometry import Polygon
from shapely.affinity import translate

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent
SRC = PROJECT / "src"
sys.path.insert(0, str(SRC))

import frozen  # noqa: E402
import engine  # noqa: E402

BW, BH, M, G = 1200.0, 2440.0, 16.0, 16.0


def cert_item_pts(it):
    """Absolute polygon of a certificate item (bin-local coordinates)."""
    shape = it["item_shapes"][0]["shape"]
    pts = [(float(e["xs"]), float(e["ys"])) for e in shape]
    # sanity: chain closed
    n = len(shape)
    for i in range(n):
        nx = shape[(i + 1) % n]["xs"]
        ny = shape[(i + 1) % n]["ys"]
        if abs(shape[i]["xe"] - nx) > 1e-3 or abs(shape[i]["ye"] - ny) > 1e-3:
            raise ValueError("certificate shape elements are not a closed chain")
    return pts


def check_board_margins(ploys, board_desc=""):
    """Check the same margin rule as src/verify.py on board-coordinate polygons."""
    problems = []
    for i, p in enumerate(ploys):
        b = p.bounds
        w, h = b[2] - b[0], b[3] - b[1]
        mx = 0.0 if w > BW - 2 * M + 1e-6 else M
        my = 0.0 if h > BH - 2 * M + 1e-6 else M
        if b[0] < mx - 0.05 or b[1] < my - 0.05 or b[2] > BW - mx + 0.05 or b[3] > BH - my + 0.05:
            problems.append(f"{board_desc} item{i} margin bounds={tuple(round(v, 2) for v in b)} mx={mx} my={my}")
        if b[0] < -0.05 or b[1] < -0.05 or b[2] > BW + 0.05 or b[3] > BH + 0.05:
            problems.append(f"{board_desc} item{i} out of board")
    for i in range(len(ploys)):
        for j in range(i + 1, len(ploys)):
            d = ploys[i].distance(ploys[j])
            if d < G - 0.05:
                problems.append(f"{board_desc} item{i},{j} gap={d:.2f} < 16")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rest-cert", required=True, help="irregular certificate JSON from a rest instance (bin 1168x2408)")
    ap.add_argument("--group-map", required=True, help="ps_group_map for the rest instance (piece_indices = original pi)")
    ap.add_argument("--pieces", default=str(PROJECT / "src" / "pieces_v3.json"))
    ap.add_argument("--out", default=str(HERE / "best_ps.pkl"))
    ap.add_argument("--offset", default="16,16", help="offset added to rest-bin local coords (default 16,16)")
    ap.add_argument("--big-y", type=float, default=16.0)
    ap.add_argument("--big-deg", type=int, default=0)
    ap.add_argument("--no-big", action="store_true", help="only convert rest boards (debug)")
    ap.add_argument("--base-sol", default=None,
                    help="hybrid mode: reuse big-piece boards (and their small items) from this baseline pickle")
    args = ap.parse_args()

    offx, offy = [float(v) for v in args.offset.split(",")]
    pieces_path = Path(args.pieces).resolve()
    os.environ["MERGE_PIECES_JSON"] = str(pieces_path)
    pcs = frozen.build_pieces()
    assert len(pcs) == 298, len(pcs)
    t0 = time.time()
    pk = engine.Packer(pcs, step=10)
    oris = pk.oris
    print(f"loaded {len(pcs)} pieces; Packer built in {time.time()-t0:.2f}s")

    # big pieces: bbox width > 1168 (all are 1200 wide)
    big_pis = [i for i, p in enumerate(pcs) if p["geom"].bounds[2] - p["geom"].bounds[0] > BW - 2 * M + 1e-6]
    rest_pis_all = [i for i in range(len(pcs)) if i not in set(big_pis)]
    print(f"big pieces: {len(big_pis)}; ordinary: {len(rest_pis_all)}")

    big_set = set(big_pis)
    expected_rest = rest_pis_all
    base_big_boards = None
    if args.base_sol:
        base = pickle.load(open(args.base_sol, "rb"))
        base_big_boards = [list(b) for b in base["boards"] if any(pi in big_set for pi, _, _, _ in b)]
        fixed_pis = set(pi for b in base_big_boards for pi, _, _, _ in b)
        expected_rest = [i for i in range(len(pcs)) if i not in fixed_pis]
        print(f"hybrid base: reusing {len(base_big_boards)} big boards ({len(fixed_pis)} pieces, "
              f"{len(fixed_pis)-len(big_pis)} small fillers); PS rest must cover {len(expected_rest)} pieces")

    gmap = json.loads(Path(args.group_map).read_text(encoding="utf-8"))
    gmap = gmap.get("irregular", gmap)
    pools = {}
    for g in gmap:
        tid = int(g["item_type_id"])
        idxs = list(g["piece_indices"])
        assert len(idxs) == g["copies"], (tid, len(idxs), g["copies"])
        pools[tid] = idxs
    pool_used = {tid: 0 for tid in pools}

    cert = json.loads(Path(args.rest_cert).read_text(encoding="utf-8"))
    rest_boards = []
    rest_polys = []
    n_placements = 0
    for bi, b in enumerate(cert["bins"]):
        copies = int(b.get("copies", 1))
        items = b.get("items", [])
        if not items:
            print(f"  [warn] empty bin pattern at entry {bi} copies={copies}, skipped")
            continue
        for cp in range(copies):
            board_polys = []
            board_items = []
            for it in items:
                tid = int(it["id"])
                if pool_used[tid] >= len(pools[tid]):
                    raise RuntimeError(f"certificate uses item type {tid} more than its copies")
                pi = pools[tid][pool_used[tid]]
                pool_used[tid] += 1
                # absolute board polygon
                pts = [(x + offx, y + offy) for x, y in cert_item_pts(it)]
                P = Polygon(pts).buffer(0)
                minx, miny, maxx, maxy = P.bounds
                Pn = translate(P, -minx, -miny)
                # match against engine orientations
                best = None
                for deg, g, meta in oris[pi]:
                    gb = g.bounds
                    if abs((gb[2] - gb[0]) - (maxx - minx)) > 0.05 or abs((gb[3] - gb[1]) - (maxy - miny)) > 0.05:
                        continue
                    sd = Pn.symmetric_difference(g).area
                    if best is None or sd < best[0]:
                        best = (sd, deg)
                if best is None or best[0] > 10.0:  # 0.001 mm input rounding -> ~1 mm2 symdiff; wrong rotation gives >1e5 mm2
                    raise RuntimeError(f"no matching engine orientation for pi={pi} ({pcs[pi]['tag']}): best={best}")
                deg = best[1]
                board_items.append((pi, deg, round(minx, 4), round(miny, 4)))
                board_polys.append(P)
                n_placements += 1
            problems = check_board_margins(board_polys, f"rest{len(rest_boards)}")
            if problems:
                raise RuntimeError("margin check failed: " + "; ".join(problems[:5]))
            rest_boards.append(board_items)
            rest_polys.append(board_polys)
    for tid, p in pools.items():
        if pool_used[tid] != len(p):
            raise RuntimeError(f"item type {tid} unused copies: used {pool_used[tid]} of {len(p)}")
    rest_used = sorted(pi for b in rest_boards for pi, _, _, _ in b)
    assert len(rest_used) == len(expected_rest) and len(set(rest_used)) == len(expected_rest), (
        len(rest_used), len(set(rest_used)), len(expected_rest))
    assert set(rest_used) == set(expected_rest), "rest certificate piece set mismatch"

    # big boards: either reused from a verified baseline pickle (hybrid) or one big piece per board
    big_boards = []
    big_polys = []
    if args.base_sol:
        for bi, b in enumerate(base_big_boards):
            polys = []
            items = []
            for pi, deg, x, y in b:
                pi = int(pi); deg = int(deg); x = float(x); y = float(y)
                g = None
                for d, gg, meta in oris[pi]:
                    if d == deg:
                        g = gg
                        break
                if g is None:
                    raise RuntimeError(f"base board {bi}: piece {pi} has no deg {deg}")
                polys.append(translate(g, x, y))
                items.append((pi, deg, x, y))
            probs = check_board_margins(polys, f"basebig{bi}")
            if probs:
                raise RuntimeError("base big board margin check failed: " + "; ".join(probs[:5]))
            big_boards.append(items)
            big_polys.append(polys)
        got_big = sorted(pi for b in big_boards for pi, _, _, _ in b if pi in big_set)
        if got_big != sorted(big_pis):
            raise RuntimeError(f"base big boards cover {len(got_big)} big pieces, expected {len(big_pis)}")
    elif not args.no_big:
        for pi in big_pis:
            pc = pcs[pi]
            deg = args.big_deg
            g = None
            for d, gg, meta in oris[pi]:
                if d == deg:
                    g = gg
                    break
            if g is None:
                raise RuntimeError(f"big piece {pi} has no deg {deg}")
            P = translate(g, 0.0, args.big_y)
            probs = check_board_margins([P], f"big{pi}")
            if probs:
                raise RuntimeError("big board margin check failed: " + "; ".join(probs))
            big_boards.append([(pi, deg, 0.0, round(args.big_y, 4))])
            big_polys.append([P])

    boards = big_boards + rest_boards
    all_pis = [pi for b in boards for pi, _, _, _ in b]
    assert len(all_pis) == 298 and len(set(all_pis)) == 298, (len(all_pis), len(set(all_pis)))
    n_big = len(big_boards)
    n_rest = len(rest_boards)
    total = len(boards)
    print(f"converted: big boards={n_big}, rest boards={n_rest}, total={total}; placements={n_placements}")
    meta = {
        "source": "PackingSolver 0.1.1483 irregular",
        "scheme": ("hybrid: 52 verified big boards from baseline + repacked remaining small pieces (bin 1168x2408, gap 16, 4 rotations)"
                   if args.base_sol else
                   "52 big pieces alone + 246 ordinary pieces from rest certificate (bin 1168x2408, gap 16, 4 rotations)"),
        "base_sol": str(args.base_sol) if args.base_sol else None,
        "rest_cert": str(Path(args.rest_cert).name),
        "group_map": str(Path(args.group_map).name),
        "offset": [offx, offy],
        "big_y": args.big_y,
        "big_deg": args.big_deg,
        "big_boards": n_big,
        "rest_boards": n_rest,
        "nboards": total,
        "pieces": len(pcs),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    res = {"boards": boards, "meta": meta, "nboards": total}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as f:
        pickle.dump(res, f)
    print(f"wrote {out} ({out.stat().st_size} bytes), total boards={total}")


if __name__ == "__main__":
    main()
