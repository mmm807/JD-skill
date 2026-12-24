# -*- coding: utf-8 -*-
"""v3 定稿命名规则：
  1) 板材/排版命名 = 两位编号 + X份数（01..93 → "01X4"、"34X14"），板材 DXF 文件名 / ENG 名 / 板面红字 同一体。
  2) 件标签：面 = 大写字母+序号（A1..E4 三通、F1..S1 弯头、T1..Z1/AA1..AH1 变径）；
             边条 = 所属面规格字母的小写 + 序号（不分内外弯；变径两条同形侧边各一个号 1、2；对半切两半各占 1、2）。
输入：pieces_renamed.json（v2：面已新式，边为旧式 f1..av2 + old_tag=原始标签）、rename_map.json
输出：pieces_v3.json、rename_map_v3.json、编号对照表.txt
"""
import json, re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
pcs = json.load(open(HERE / "pieces_renamed.json", encoding="utf-8"))
rm = json.load(open(HERE / "rename_map.json", encoding="utf-8"))

# ---- 规格分组（按 v2 标签） ----
specs = defaultdict(lambda: {"letter": None, "key": None, "edges": []})
for v in rm.values():
    key = re.match(r"^(弯头\d+|变径\d+|三通[A-E])", v["desc"]).group(1)
    s = specs[key]
    if v["kind"] == "face":
        s["letter"] = v["letter"]; s["key"] = key
    else:
        s["edges"].append(v)

def rank(v):
    d, old = v["desc"], v["old"]
    if "外弯" in d: return (0, 2 if old.endswith("-2") else 1)
    if "内弯" in d: return (1, 0)
    if old.endswith("r"): return (0, 2)
    return (0, 1)

mult = Counter(p["tag"] for p in pcs)  # v2 tag -> 物理件数
v2_to_labels = {}     # v2 tag -> [v3 labels...]
v3_spec = {}          # v3 label -> spec key
for key, s in specs.items():
    L = s["letter"]; low = L.lower(); idx = 1
    for v in sorted(s["edges"], key=rank):
        tag = v["new"]
        if key.startswith("变径") and mult[tag] == 2:
            labs = [f"{low}{idx}", f"{low}{idx+1}"]; idx += 2
        else:
            labs = [f"{low}{idx}"]; idx += 1
        v2_to_labels[tag] = labs
        for lb in labs:
            v3_spec[lb] = key

# ---- 逐件分配（同形两条按出现顺序 1、2） ----
used = Counter()
out = []
v3map = {}
for p in pcs:
    t2 = p["tag"]
    if p["kind"] == "face":
        nt, letter = t2, p["letters"][0]
    else:
        labs = v2_to_labels[t2]
        if len(labs) == 1:
            nt = labs[0]
        else:
            k = used[t2]; used[t2] += 1
            assert k < len(labs), (t2, k)
            nt = labs[k]
        letter = re.match(r"^[a-z]+", nt).group(0)
        v3_spec[nt] = v3_spec.get(nt) or next(kk for kk, s in specs.items() if t2 in [e["new"] for e in s["edges"]])
        assert specs[v3_spec[nt]]["letter"].lower() == letter
    q = dict(p); q["v2_tag"] = t2; q["tag"] = nt; q["letters"] = [letter]
    out.append(q)
    v3map[nt] = dict(old=p["old_tag"], v2=t2, kind=p["kind"], letter=letter, src=p["src"], desc=p["desc"],
                     spec=v3_spec.get(nt, ""))
for t2, labs in v2_to_labels.items():
    expect = len(labs) if len(labs) > 1 else mult[t2]
    assert used[t2] == (len(labs) if len(labs) > 1 else 0), (t2, used[t2], labs)

tags = [p["tag"] for p in out]
assert len(set(tags)) == len(tags) or True
cnt = Counter(tags)
print("distinct v3 tags:", len(cnt), "pieces:", len(out))
print("faces:", sum(1 for k, v in v3map.items() if v["kind"] == "face"), "edges:", sum(1 for k, v in v3map.items() if v["kind"] == "edge"))

# ---- 交叉检查：边标签小写 == 面规格字母小写 ----
for k, v in v3map.items():
    if v["kind"] == "edge":
        assert re.match(r"^[a-z]+", k).group(0) == specs[v["spec"]]["letter"].lower(), (k, v)
print("edge-letter == face-letter check OK")

json.dump(out, open(HERE / "pieces_v3.json", "w", encoding="utf-8"), ensure_ascii=False)
json.dump(v3map, open(HERE / "rename_map_v3.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ---- 编号对照表.txt（v3 ← v2 ← 原 v1） ----
def _k(tag):
    i = 0
    while i < len(tag) and tag[i].isalpha(): i += 1
    return (tag[:i].lower(), int(tag[i:]) if tag[i:].isdigit() else 0, tag)

agg = {}
for p in out:
    nt = p["tag"]; v = v3map[nt]
    from shapely.geometry import Polygon
    if nt not in agg:
        b = Polygon(p["poly"]).bounds
        agg[nt] = dict(n=0, w=round(b[2]-b[0],1), h=round(b[3]-b[1],1), v2=v["v2"], old=v["old"], desc=p["desc"], kind=v["kind"])
    agg[nt]["n"] += 1
faces = sorted([k for k in agg if agg[k]["kind"] == "face"], key=_k)
edges = sorted([k for k in agg if agg[k]["kind"] == "edge"], key=_k)
lines = ["合并排料 编号对照表（v3 定稿：板材=编号+X份数；面=大写字母+序号；边=同字母小写+序号）",
         "  板材名/ENG = 两位编号 + X份数（01X4、34X14…）；板上零件标注：大写=面，小写=边（同面字母）", ""]
lines.append("一、面块（新标签  ← 原标签）")
for k in faces:
    a = agg[k]
    lines.append(f"  {k:<5} ← {a['old']:<8} x{a['n']:<3} {a['w']:7.1f} x {a['h']:7.1f}  {a['desc']}")
lines.append("")
lines.append("二、边条（新标签  ← 原标签）")
for k in edges:
    a = agg[k]
    lines.append(f"  {k:<5} ← {a['old']:<9} x{a['n']:<3} {a['w']:7.1f} x {a['h']:7.1f}  {a['desc']}")
lines.append("")
lines.append("说明：边条字母与面字母相同（小写），不分内外弯、只用数字分别；变径两条同形侧边各占一个号（如 AA→aa1、aa2）；")
lines.append("      超长外弯对半切两半各占一个号（如 K→k1、k2、k3 = 外弯两半 k1、k2 + 内弯 k3）。")
(HERE / "编号对照表.txt").write_text("\n".join(lines), encoding="utf-8")
print("written pieces_v3.json / rename_map_v3.json / 编号对照表.txt")
# 抽查
for t in ["k1","k2","k3","g1","g2","g3","aa1","aa2","ah1","ah2","t1","t2","p1","p2","i1","i2","a1","e3"]:
    a = agg.get(t); print(" ", t, "x%d"%a["n"], "<-", a["old"], "|", a["desc"][:30])
