#!/usr/bin/env python3
"""从精雕截图里找红色板框，输出每块板的屏幕包围盒与建议点击点。

用法:
    python find_boards.py screenshot.png [--out boxes.json] [--ratio 2.5]

依赖: opencv-python, numpy

输出 JSON:
[
  {"x0":..,"y0":..,"x1":..,"y1":..,"cx":..,"cy":..,
   "w":..,"h":..,"ratio":..}
]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--ratio", type=float, default=2.5,
                    help="板长/板宽，默认 3000/1200=2.5")
    ap.add_argument("--tol", type=float, default=0.9,
                    help="长宽比容差比例")
    args = ap.parse_args()

    img = cv2.imread(str(args.image))
    if img is None:
        raise SystemExit(f"读不到图片: {args.image}")
    b, g, r = cv2.split(img)
    # 红色板框：高红、低绿、低蓝
    mask = ((r > 170) & (g < 110) & (b < 110)).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)

    boxes = []
    lo, hi = args.ratio * (1 - args.tol), args.ratio * (1 + args.tol)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if w < 80 or h < 80:
            continue
        if area < 1500:
            continue
        ratio = h / w
        if not (lo <= ratio <= hi):
            continue
        boxes.append({
            "x0": int(x), "y0": int(y), "x1": int(x + w), "y1": int(y + h),
            "cx": int(x + w / 2), "cy": int(y + h / 2),
            "w": int(w), "h": int(h), "ratio": round(ratio, 3),
        })
    boxes.sort(key=lambda d: (d["y0"], d["x0"]))

    # 蓝色余料线（仅报告数量）
    blue = ((b > 150) & (r < 120) & (g < 160)).astype(np.uint8) * 255
    nb = cv2.countNonZero(blue)

    print(json.dumps({"boards": boxes, "blue_pixels": int(nb)},
                     ensure_ascii=False, indent=2))
    if args.out:
        args.out.write_text(json.dumps(
            {"boards": boxes, "blue_pixels": int(nb)},
            ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
