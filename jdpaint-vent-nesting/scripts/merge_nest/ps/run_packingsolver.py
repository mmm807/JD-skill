#!/usr/bin/env python3
"""Run PackingSolver (Python API) on a JSON instance and record a machine-readable summary.

The PyPI wheel ships no CLI binary; the Python API is the intended interface.
Run from research/baseline (or anywhere; the script chdirs to the instance directory because
the C++ readers cannot open Windows paths containing non-ASCII characters).

Example:
  python run_packingsolver.py --problem irregular --instance ps_irregular.json --time-limit 120 --tag ir_120s
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def val(x):
    return x() if callable(x) else x


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--problem", choices=["irregular", "rectangle"], required=True)
    ap.add_argument("--instance", required=True, help="JSON instance file name (ASCII name, read relative to --dir)")
    ap.add_argument("--dir", default=str(HERE))
    ap.add_argument("--time-limit", type=float, default=120.0)
    ap.add_argument("--tag", default=None)
    ap.add_argument("--verbosity", type=int, default=1)
    ap.add_argument("--mode", default=None, help="optional: Anytime | NotAnytime | NotAnytimeDeterministic | NotAnytimeSequential | Exact")
    ap.add_argument("--threads", type=int, default=None, help="CP-SAT/Highs threads if exposed (currently unused)")
    ap.add_argument("--param", action="append", default=[], help="extra OptimizeParameters setting name=value (repeatable)")
    args = ap.parse_args()

    tag = args.tag or f"{args.problem}_{int(args.time_limit)}s"
    d = Path(args.dir).resolve()
    os.chdir(d)

    if args.problem == "irregular":
        import packingsolver.irregular as mod
    else:
        import packingsolver.rectangle as mod

    b = mod.InstanceBuilder()
    b.read(args.instance)
    inst = b.build()

    p = mod.OptimizeParameters()
    p.time_limit = args.time_limit
    p.verbosity_level = args.verbosity
    p.messages_to_stdout = True
    p.log_to_stderr = False
    if args.mode:
        p.optimization_mode = getattr(mod.OptimizationMode, args.mode)
    if args.threads is not None:
        for attr in ("cp_sat_number_of_threads", "number_of_threads", "threads"):
            if hasattr(p, attr):
                setattr(p, attr, args.threads)
                break
    for kv in args.param:
        k, v = kv.split("=", 1)
        if k == "optimization_mode":
            p.optimization_mode = getattr(mod.OptimizationMode, v)
            continue
        if v.lower() in ("true", "false"):
            pv = v.lower() == "true"
        else:
            try:
                pv = int(v)
            except ValueError:
                try:
                    pv = float(v)
                except ValueError:
                    pv = v
        setattr(p, k, pv)

    t0 = time.time()
    out = mod.optimize(inst, p)
    wall = time.time() - t0

    s = out.solution
    BIN_AREA_MM2 = 1200.0 * 2440.0
    number_of_bins = int(val(s.number_of_bins))
    item_area = float(val(s.item_area))
    bin_area = float(val(s.bin_area)) if hasattr(s, "bin_area") else number_of_bins * BIN_AREA_MM2
    summary = {
        "problem": args.problem,
        "instance": args.instance,
        "tag": tag,
        "time_limit": args.time_limit,
        "wall_time_s": round(wall, 3),
        "solver_time_s": round(float(val(out.time)), 3),
        "number_of_bins": number_of_bins,
        "number_of_items": int(val(s.number_of_items)),
        "feasible": bool(val(s.feasible)),
        "is_proven_optimal": bool(val(out.is_proven_optimal)),
        "is_proven_infeasible": bool(val(out.is_proven_infeasible)),
        "bin_packing_bound": val(out.bin_packing_bound),
        "knapsack_bound": val(out.knapsack_bound),
        "solution_label": str(out.solution_label),
        "item_area_mm2": item_area,
        "bin_area_mm2": bin_area,
        "waste_pct": float(val(s.waste_percentage)) if hasattr(s, "waste_percentage") else None,
        "full_waste_pct": float(val(s.full_waste_percentage)) if hasattr(s, "full_waste_percentage") else None,
    }
    # derived utilization
    try:
        summary["utilization_pct"] = round(100.0 * summary["item_area_mm2"] / summary["bin_area_mm2"], 3)
    except Exception:
        summary["utilization_pct"] = None

    # save solution certificate (best solution only) via PackingSolver's own writer
    cert_name = f"{tag}_certificate.json" if args.problem == "irregular" else f"{tag}_certificate.csv"
    try:
        s.write(cert_name)
        summary["certificate"] = cert_name
    except Exception as e:
        summary["certificate_error"] = repr(e)

    try:
        sol_json = s.to_json()
        (d / f"{tag}_solution_stats.json").write_text(json.dumps(sol_json, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        summary["solution_dump_error"] = repr(e)

    # save full output json if available
    try:
        out_json = out.to_json()
        (d / f"{tag}_output.json").write_text(json.dumps(out_json, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        summary["output_dump_error"] = repr(e)

    (d / f"{tag}_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    print("\n===== RUNNER_RESULT =====", flush=True)
    for k, v in summary.items():
        print(f"{k}: {v}", flush=True)
    print("===== END_RUNNER_RESULT =====", flush=True)


if __name__ == "__main__":
    main()
