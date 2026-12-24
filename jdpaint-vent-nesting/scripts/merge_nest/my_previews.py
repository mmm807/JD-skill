#!/usr/bin/env python3
"""生成和「三通排版1213_修正/预览1.png」同风格的排版 PNG：
黑底、红板框+红板名、白轮廓+白标签、绿 X份数、蓝余料线/余料尺寸。
每页最多 6 列 × 2 行 = 12 个排版，输出 预览1.png、预览2.png …
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import ezdxf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPoly, Rectangle
from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextPath

_NAME_PROP = FontProperties(family="DejaVu Sans")
_NAME_W_CACHE = {}


def _name_width_unit(text: str) -> float:
    """单位字号下的文字宽度（px），用来把板名缩到板宽以内。"""
    if text not in _NAME_W_CACHE:
        tp = TextPath((0, 0), text, size=1.0, prop=_NAME_PROP)
        _NAME_W_CACHE[text] = max(1e-6, tp.get_extents().width)
    return _NAME_W_CACHE[text]


def _read_layout_dxf(path: Path):
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    parts, tags, cuts, left_texts = [], [], [], []
    frame = None
    for e in msp:
        if e.dxftype() == "LWPOLYLINE":
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
            if e.dxf.layer == "板材":
                frame = pts
            elif e.dxf.layer == "零件":
                parts.append(pts)
        elif e.dxftype() == "LINE" and e.dxf.layer == "余料":
            cuts.append(((e.dxf.start.x, e.dxf.start.y),
                         (e.dxf.end.x, e.dxf.end.y)))
        elif e.dxftype() == "TEXT":
            x, y = e.dxf.insert[0], e.dxf.insert[1]
            if e.dxf.layer == "标注" and y <= 2441.0:
                tags.append((e.dxf.text, x, y, e.dxf.height, e.dxf.rotation))
            elif e.dxf.layer == "余料":
                left_texts.append((e.dxf.text, x, y, e.dxf.height, e.dxf.rotation))
    return frame, parts, tags, cuts, left_texts


def generate_previews(outdir: Path, cols: int = 6, rows: int = 2):
    outdir = Path(outdir)
    manifest = json.loads((outdir / "manifest.json").read_text(encoding="utf-8"))
    layouts = manifest["layouts"]
    board_dir = outdir / "板材"
    per = cols * rows
    pages = [layouts[i:i + per] for i in range(0, len(layouts), per)]

    BW_MM, BH_MM = 1200.0, 2440.0
    BW_PX = 190.0
    SCALE = BW_PX / BW_MM
    BH_PX = BH_MM * SCALE
    COL_GAP = 46.0
    NAME_AREA = 34.0
    COUNT_AREA = 46.0
    ROW_GAP = 10.0
    MARGIN_X = 28.0
    MARGIN_Y = 12.0
    W = 2 * MARGIN_X + cols * BW_PX + (cols - 1) * COL_GAP
    row_pitch = NAME_AREA + BH_PX + COUNT_AREA + ROW_GAP
    H = 2 * MARGIN_Y + rows * row_pitch

    out_files = []
    for pi, page in enumerate(pages, start=1):
        fig = plt.figure(figsize=(W / 100.0, H / 100.0), dpi=100, facecolor="black")
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_facecolor("black")
        ax.set_xlim(0, W)
        ax.set_ylim(0, H)
        ax.set_aspect("equal")
        ax.axis("off")

        for k, L in enumerate(page):
            r, c = divmod(k, cols)
            bx = MARGIN_X + c * (BW_PX + COL_GAP)
            top_y = MARGIN_Y + r * row_pitch + NAME_AREA
            by = H - (top_y + BH_PX)  # matplotlib y up

            def tx(x):
                return bx + x * SCALE

            def ty(y):
                return by + y * SCALE

            frame, parts, tags, cuts, ltexts = _read_layout_dxf(
                board_dir / L["dxf"])
            # 板框（红）
            ax.add_patch(Rectangle((bx, by), BW_PX, BH_PX, fill=False,
                                   edgecolor=(1, 0, 0), linewidth=1.15, zorder=2))
            # 零件轮廓（白）
            for pts in parts:
                ax.add_patch(MplPoly([(tx(x), ty(y)) for x, y in pts],
                                     closed=True, fill=False,
                                     edgecolor=(1, 1, 1), linewidth=1.0,
                                     joinstyle="miter", zorder=3))
            # 零件标签（白）
            for text, x, y, h, rot in tags:
                fs = max(6.5, h * SCALE)
                ax.text(tx(x), ty(y), text, color=(1, 1, 1),
                        fontsize=fs, fontfamily="DejaVu Sans",
                        ha="center", va="center", rotation=rot,
                        zorder=4)
            # 余料切断线 + 余料尺寸（蓝）
            for (x1, y1), (x2, y2) in cuts:
                ax.plot([tx(x1), tx(x2)], [ty(y1), ty(y2)],
                        color=(0, 0, 1), linewidth=1.0, zorder=3)
            for text, x, y, h, rot in ltexts:
                fs = max(7.0, h * SCALE * 0.88)
                ax.text(tx(x), ty(y), text, color=(0, 0, 1),
                        fontsize=fs, fontfamily="DejaVu Sans",
                        ha="center", va="center", rotation=rot, zorder=4)

            # 板名（红，板框上方左对齐；按实际字宽缩到板宽内）
            label = L["label"]
            # 100 dpi：1 pt = 100/72 px；按实际字宽把板名缩到板宽以内
            fs_name = min(20.0, BW_PX * 0.94 / (_name_width_unit(label) * (100.0 / 72.0)))
            fs_name = max(7.5, fs_name)
            ax.text(bx, H - (top_y - 5.0), label, color=(1, 0, 0),
                    fontsize=fs_name, fontfamily="DejaVu Sans",
                    ha="left", va="bottom", zorder=5)

            # X份数（绿，板框下方居中）
            # v3：份数已并入板名（如 01X4），不再单独画绿色 X几

        out = outdir / f"预览{pi}.png"
        fig.savefig(out, dpi=100, facecolor="black")
        plt.close(fig)
        out_files.append(out.name)
    return out_files


if __name__ == "__main__":
    out = Path(__file__).resolve().parent
    files = generate_previews(out)
    print("generated:", ", ".join(files))
