#!/usr/bin/env python3
"""Convert src/pieces_v3.json into PackingSolver JSON instances (2D irregular + 2D rectangle).

Outputs (in the same directory as this script unless --outdir is given):
  ps_irregular.json : optimistic baseline, original polygons, spacing = 0, rotations 0/90
  ps_rectangle.json : each piece replaced by its axis-aligned bounding box, rotations 0/90
  ps_group_map.json : mapping solver item_type_id -> original piece indices (identical shapes grouped)

The JSON schema mirrors what packingsolver 0.1.1483's own Instance.write() emits:
  * irregular: top-level bin_types / item_types / objective / parameters, shapes as
    {"elements": [{"start": {"x":.., "y":..}, "end": {"x":.., "y":..}, "type": "LineSegment"}], "is_path": false, "type": "general"}
  * rectangle: bin_types [{x, y, cost, copies, copies_min}], item_types [{x, y, profit, copies, copies_min, oriented}]

Polygon handling: input polygons are clockwise (negative signed area) despite the brief; they are
reversed to counter-clockwise and translated to min corner (0, 0). Coordinates are rounded to 0.001 mm.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent
DEFAULT_PIECES = PROJECT / "src" / "pieces_v3.json"

BIN_W, BIN_H = 1200, 2440
BIN_AREA = BIN_W * BIN_H


def signed_area(poly):
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return 0.5 * s


def cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def segments_intersect(a, b, c, d):
    def orient(p, q, r):
        v = cross(p, q, r)
        if abs(v) < 1e-9:
            return 0
        return 1 if v > 0 else -1

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return o1 != o2 and o3 != o4


def validate_simple(poly):
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
            return False, f"zero-length edge at vertex {i}"
        for j in range(i + 1, n):
            if j == i or (j + 1) % n == i or (i + 1) % n == j:
                continue
            c, d = poly[j], poly[(j + 1) % n]
            if segments_intersect(a, b, c, d):
                return False, f"self-intersection between edges {i} and {j}"
    return True, ""


def normalize_polygon(raw_poly):
    """Round, dedupe, orient CCW, translate to (0,0). Returns (pts, area, notes)."""
    pts = [(round(float(x), 3), round(float(y), 3)) for x, y in raw_poly]
    notes = []
    # drop consecutive duplicates (including wrap-around)
    dedup = []
    for p in pts:
        if not dedup or p != dedup[-1]:
            dedup.append(p)
    if len(dedup) > 1 and dedup[0] == dedup[-1]:
        dedup.pop()
    if len(dedup) != len(pts):
        notes.append("removed duplicate vertices")
    pts = dedup
    a = signed_area(pts)
    if a < 0:
        pts.reverse()
        a = -a
        notes.append("reversed to CCW")
    if a <= 0:
        raise ValueError("degenerate polygon (zero area)")
    minx = min(p[0] for p in pts)
    miny = min(p[1] for p in pts)
    if abs(minx) > 1e-9 or abs(miny) > 1e-9:
        pts = [(round(x - minx, 3), round(y - miny, 3)) for x, y in pts]
        notes.append(f"translated by ({-minx},{-miny})")
    ok, why = validate_simple(pts)
    if not ok:
        raise ValueError(why)
    return pts, a, notes


def poly_to_shape(pts):
    elements = []
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        elements.append(
            {
                "start": {"x": x1, "y": y1},
                "end": {"x": x2, "y": y2},
                "type": "LineSegment",
            }
        )
    return {"elements": elements, "is_path": False, "type": "general"}


def rect_shape(w, h):
    return poly_to_shape([(0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))])


def rotation_list(angles, mirror=False):
    return [{"start": float(a), "end": float(a), "mirror": bool(mirror)} for a in angles]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pieces", default=str(DEFAULT_PIECES))
    ap.add_argument("--outdir", default=str(HERE))
    ap.add_argument("--spacing", type=float, default=0.0, help="irregular item-item minimum spacing (mm)")
    ap.add_argument("--edge-spacing", type=float, default=0.0, help="irregular item-bin minimum spacing (mm)")
    ap.add_argument("--all-rotations", action="store_true",
                    help="irregular: allow 0/90/180/270 instead of only 0/90")
    ap.add_argument("--suffix", default="", help="suffix inserted before .json for output files (for extra variants)")
    args = ap.parse_args()
    suffix = args.suffix
    f_ir = f"ps_irregular{suffix}.json"
    f_rect = f"ps_rectangle{suffix}.json"
    f_map = f"ps_group_map{suffix}.json"

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    pieces = json.loads(Path(args.pieces).read_text(encoding="utf-8"))
    print(f"loaded {len(pieces)} pieces from {args.pieces}")

    angles = [0, 90, 180, 270] if args.all_rotations else [0, 90]

    # ---------- irregular ----------
    ir_groups: "OrderedDict[tuple, dict]" = OrderedDict()
    total_poly_area = 0.0
    total_bbox_area = 0.0
    w_min, w_max, h_min, h_max = 1e18, 0.0, 1e18, 0.0
    notes_all = []
    for k, rec in enumerate(pieces):
        pts, area, notes = normalize_polygon(rec["poly"])
        if notes:
            notes_all.append((k, notes))
        w = max(p[0] for p in pts)
        h = max(p[1] for p in pts)
        total_poly_area += area
        total_bbox_area += w * h
        w_min, w_max = min(w_min, w), max(w_max, w)
        h_min, h_max = min(h_min, h), max(h_max, h)
        key = tuple(pts)
        if key not in ir_groups:
            ir_groups[key] = {"pts": pts, "area": area, "indices": [], "copies": 0}
        ir_groups[key]["indices"].append(k)
        ir_groups[key]["copies"] += 1

    ir_item_types = []
    ir_map = []
    for tid, (key, g) in enumerate(ir_groups.items()):
        ir_item_types.append(
            {
                "allowed_rotations": rotation_list(angles),
                "copies": g["copies"],
                "copies_min": g["copies"],
                "profit": round(g["area"], 3),
                "shapes": [poly_to_shape(g["pts"])],
            }
        )
        ir_map.append(
            {
                "item_type_id": tid,
                "copies": g["copies"],
                "area": round(g["area"], 3),
                "piece_indices": g["indices"],
            }
        )

    ps_irregular = {
        "objective": "BinPacking",
        "bin_types": [
            {
                "copies": -1,
                "copies_min": 0,
                "cost": float(BIN_AREA),
                "elements": rect_shape(BIN_W, BIN_H)["elements"],
                "is_path": False,
                "item_bin_minimum_spacing": float(args.edge_spacing),
                "type": "general",
            }
        ],
        "item_types": ir_item_types,
        "parameters": {
            "item_item_minimum_spacing": float(args.spacing),
            "leftover_all_bins": True,
            "leftover_mode": "BottomLeft",
            "leftover_value_type": "SquaredArea",
            "open_dimension_xy_aspect_ratio": -1.0,
        },
    }

    # ---------- rectangle (bounding boxes) ----------
    rect_groups: "OrderedDict[tuple, dict]" = OrderedDict()
    for k, rec in enumerate(pieces):
        pts, area, notes = normalize_polygon(rec["poly"])
        w = max(p[0] for p in pts)
        h = max(p[1] for p in pts)
        wi = int(math.ceil(w - 1e-9))
        hi = int(math.ceil(h - 1e-9))
        # rotation allowed -> (w,h) and (h,w) are interchangeable
        key = (min(wi, hi), max(wi, hi))
        if key not in rect_groups:
            rect_groups[key] = {"w": wi, "h": hi, "copies": 0, "indices": [], "area_sum": 0.0}
        rect_groups[key]["copies"] += 1
        rect_groups[key]["indices"].append(k)
        rect_groups[key]["area_sum"] += area

    rect_item_types = []
    rect_map = []
    total_rect_area = 0
    for tid, (key, g) in enumerate(rect_groups.items()):
        rect_item_types.append(
            {
                "x": g["w"],
                "y": g["h"],
                "profit": g["w"] * g["h"],
                "copies": g["copies"],
                "copies_min": g["copies"],
                "oriented": False,
            }
        )
        rect_map.append(
            {
                "item_type_id": tid,
                "x": g["w"],
                "y": g["h"],
                "copies": g["copies"],
                "bbox_area": g["w"] * g["h"],
                "piece_indices": g["indices"],
            }
        )
        total_rect_area += g["w"] * g["h"] * g["copies"]

    ps_rectangle = {
        "objective": "BinPacking",
        "bin_types": [
            {
                "x": BIN_W,
                "y": BIN_H,
                "cost": float(BIN_AREA),
                "copies": -1,
                "copies_min": 0,
            }
        ],
        "item_types": rect_item_types,
    }

    (outdir / f_ir).write_text(json.dumps(ps_irregular, ensure_ascii=False, indent=1), encoding="utf-8")
    (outdir / f_rect).write_text(json.dumps(ps_rectangle, ensure_ascii=False), encoding="utf-8")
    (outdir / f_map).write_text(
        json.dumps({"irregular": ir_map, "rectangle": rect_map}, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    print("---- geometry summary ----")
    print(f"polygon area total : {total_poly_area/1e6:.3f} m2  -> area LB = {total_poly_area/BIN_AREA:.3f} -> {math.ceil(total_poly_area/BIN_AREA)} boards")
    print(f"bbox area total    : {total_bbox_area/1e6:.3f} m2  -> area LB = {total_bbox_area/BIN_AREA:.3f} -> {math.ceil(total_bbox_area/BIN_AREA)} boards")
    print(f"rect(ceil) area    : {total_rect_area/1e6:.3f} m2  -> area LB = {total_rect_area/BIN_AREA:.3f} -> {math.ceil(total_rect_area/BIN_AREA)} boards")
    print(f"piece bbox width range [{w_min:.3f}, {w_max:.3f}], height range [{h_min:.3f}, {h_max:.3f}]")
    print(f"irregular: {len(ir_item_types)} item types from {len(pieces)} items, rotations={angles}, item-item spacing={args.spacing}, edge spacing={args.edge_spacing}")
    print(f"rectangle: {len(rect_item_types)} item types from {len(pieces)} items, oriented=False (90 deg rotation allowed)")
    print(f"notes (normalization changes): {len(notes_all)} pieces, e.g. {notes_all[:3]}")

    # ---------- self-validation through PackingSolver readers ----------
    try:
        import os

        import packingsolver.irregular as psi
        import packingsolver.rectangle as psr

        # C++ open() on Windows cannot open narrow paths containing non-ASCII characters
        # (the project folder has Chinese characters), so read by bare filename from outdir.
        cwd = os.getcwd()
        os.chdir(outdir)
        try:
            for label, path, mod in [
                ("irregular", outdir / f_ir, psi),
                ("rectangle", outdir / f_rect, psr),
            ]:
                b = mod.InstanceBuilder()
                b.read(path.name)
                inst = b.build()

                def val(x):
                    return x() if callable(x) else x

                print(
                    f"PS read OK [{label}]: item_types={val(inst.number_of_item_types)}, "
                    f"items={val(inst.number_of_items)}, bins={val(inst.number_of_bins)}, "
                    f"item_area={val(inst.item_area):.1f}, bin_area={val(inst.bin_area):.1f}"
                )
        finally:
            os.chdir(cwd)
    except ImportError as e:
        print(f"[warn] packingsolver not importable, skipped read-back validation: {e}")
    except Exception as e:
        print(f"[ERROR] PackingSolver rejected generated JSON: {type(e).__name__}: {e}")
        raise

    print(f"wrote {outdir/f_ir}, {outdir/f_rect}, {outdir/f_map}")


if __name__ == "__main__":
    main()
