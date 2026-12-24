# -*- coding: utf-8 -*-
"""按 skill 2026-12-23 新编号规则重编全部零件标签：
  面 = 大写字母 + 连续序号（上盖/主块在前，镜像下盖/余料块接着往后；下盖不带 M、无连字符）
  边 = 小写字母 + 连续序号（超长对半切两半占 1、2；R15 右平两侧 av1/av2）
规格顺序 = 手写清单顺序：三通①–⑤ → A..E；弯头①–⑭ → F..S；变径①–⑮ → T..Z, AA..AH
边字母：三通 a..e；弯头外/内 = 每节 2 个字母（f,g,h,...,z,aa..ag）；变径 ah..av
输出：pieces_renamed.json（新 tag/letters + old_tag）、rename_map.json、编号对照表.txt
"""
import json
import re
from collections import OrderedDict, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent


def seq_letters(n):
    out = []
    for i in range(n):
        if i < 26:
            out.append(chr(ord("a") + i))
        else:
            j = i - 26
            out.append(chr(ord("a") + j // 26) + chr(ord("a") + j % 26))
    return out


LOW = seq_letters(60)
UP = [s.upper() for s in LOW]


def new_wind_face(tag):
    m = re.match(r"^E(\d\d)(?:-(\d))?$", tag)
    if m:
        k = int(m.group(1))
        s = m.group(2) or "1"
        letter = UP[4 + k]            # E01 -> UP[5] = 'F'
        return letter, letter + s
    m = re.match(r"^R(\d\d)$", tag)
    if m:
        j = int(m.group(1))
        letter = UP[18 + j]           # R01 -> UP[19] = 'T'
        return letter, letter + "1"
    raise ValueError(tag)


def new_wind_edge(tag):
    m = re.match(r"^e(\d\d)([oi])(?:-(\d))?$", tag)
    if m:
        k = int(m.group(1))
        oi = m.group(2)
        s = m.group(3) or "1"
        idx = 5 + 2 * (k - 1) + (0 if oi == "o" else 1)   # 三通 a..e 占 0..4，弯头从 f 起
        letter = LOW[idx]
        return letter, letter + s
    m = re.match(r"^r(\d\d)([lr])?$", tag)
    if m:
        j = int(m.group(1))
        lr = m.group(2)
        idx = 32 + j                  # 三通5 + 弯头28 = 33 -> 'ah' 为变径01
        letter = LOW[idx]
        if lr is None:
            return letter, letter + "1"
        return letter, letter + ("1" if lr == "l" else "2")
    raise ValueError(tag)


def main():
    src_path = HERE / "pieces_frozen.json"
    legacy = HERE / "pieces_frozen_旧标签.json"
    if legacy.exists():
        src_path = legacy          # 旧（原方案）标签快照；输出新标签快照
    pcs = json.loads(src_path.read_text(encoding="utf-8"))
    # ---- 三通面：同字母内 上盖块在前、镜像下盖接着往后 ----
    tee_faces = defaultdict(list)
    for p in pcs:
        if p["src"] == "三通" and p["kind"] == "face":
            m = re.match(r"^([A-E])(M?)(?:-(\d))?$", p["tag"])
            assert m, p["tag"]
            tee_faces[m.group(1)].append((m.group(2) == "M", int(m.group(3) or 1), p["tag"]))
    tee_map = {}
    for L, items in tee_faces.items():
        items.sort(key=lambda x: (x[0], x[1]))   # upper first then mirror, by suffix
        for n, (mir, suf, old) in enumerate(items, start=1):
            tee_map[old] = (L, f"{L}{n}")

    rmap = {}
    for p in pcs:
        t = p["tag"]
        if p["src"] == "三通":
            if p["kind"] == "face":
                letter, nt = tee_map[t]
            else:
                m = re.match(r"^([a-e])(\d)$", t)
                assert m, t
                letter, nt = m.group(1), t
        else:
            if p["kind"] == "face":
                letter, nt = new_wind_face(t)
            else:
                letter, nt = new_wind_edge(t)
        if t in rmap:
            assert rmap[t]["new"] == nt, (t, nt, rmap[t]["new"])
            continue
        rmap[t] = dict(letter=letter, new=nt, kind=p["kind"], src=p["src"], desc=p["desc"],
                       old=t, letters=[letter])

    # 标签（区分大小写）必须唯一
    news = [v["new"] for v in rmap.values()]
    assert len(set(news)) == len(news), "新标签重复: " + str([k for k in set(news) if news.count(k) > 1])

    out = []
    for p in pcs:
        r = rmap[p["tag"]]
        q = dict(p)
        q["old_tag"] = p["tag"]
        q["tag"] = r["new"]
        q["letters"] = [r["letter"]]
        out.append(q)
    (HERE / "pieces_renamed.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    (HERE / "rename_map.json").write_text(json.dumps(rmap, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- 对照表 ----
    from shapely.geometry import Polygon
    agg = OrderedDict()
    for p in out:
        r = rmap[p["old_tag"]]
        g = Polygon(p["poly"])
        b = g.bounds
        key = r["new"]
        if key not in agg:
            agg[key] = dict(old=r["old"], n=0, w=round(b[2] - b[0], 1), h=round(b[3] - b[1], 1),
                            desc=p["desc"], kind=p["kind"], src=p["src"])
        agg[key]["n"] += 1

    def _key(tag):
        i = 0
        while i < len(tag) and tag[i].isalpha():
            i += 1
        return (tag[:i].lower(), int(tag[i:]) if tag[i:].isdigit() else 0, tag)

    faces = sorted([k for k in agg if agg[k]["kind"] == "face"], key=_key)
    edges = sorted([k for k in agg if agg[k]["kind"] == "edge"], key=_key)
    lines = ["合并排料 新编号对照表（skill 2026-12-23 规则）",
             "  面 = 大写字母 + 连续序号；边 = 小写字母 + 连续序号；下盖不带 M、无连字符",
             "  规格字母顺序：三通①–⑤ A–E → 弯头①–⑭ F–S → 变径①–⑮ T–Z、AA–AH",
             "  边字母：三通 a–e → 弯头外/内每节 2 个字母 f–z、aa–ag → 变径 ah–av（超长对半切两半 = 1、2）", ""]
    lines.append("一、面块（新标签 ← 原标签）")
    for k in faces:
        a = agg[k]
        lines.append(f"  {k:<5} ← {a['old']:<7} x{a['n']:<3} {a['w']:7.1f} x {a['h']:7.1f}  {a['desc']}")
    lines.append("")
    lines.append("二、边条（新标签 ← 原标签）")
    for k in edges:
        a = agg[k]
        lines.append(f"  {k:<5} ← {a['old']:<8} x{a['n']:<3} {a['w']:7.1f} x {a['h']:7.1f}  {a['desc']}")
    (HERE / "编号对照表.txt").write_text("\n".join(lines), encoding="utf-8")
    print(f"面标签 {len(faces)} 种，边标签 {len(edges)} 种，合计 {len(agg)} 种 / {len(out)} 块")


if __name__ == "__main__":
    main()
