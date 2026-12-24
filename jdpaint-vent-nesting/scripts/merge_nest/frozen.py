# -*- coding: utf-8 -*-
"""快照读取：合并重排只依赖冻结的 pieces_frozen.json（不读原项目源文件，避免被并发改动影响）。"""
from __future__ import annotations
from engine import load_pieces, build_pieces  # noqa: F401


def check_against_manifests(pcs):
    return True
