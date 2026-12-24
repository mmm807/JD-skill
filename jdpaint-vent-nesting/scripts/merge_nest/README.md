# merge_nest —— 合并重排工具链（独立可运行）

> **2026-12-24 v4 默认排料法**：先读 `../../references/merge-nesting-general.md`。
> 主力 = `ps/to_packingsolver.py` → `ps/run_packingsolver.py`（PackingSolver `irregular`，4 朝向，`item_item_minimum_spacing=16`）
> → `ps/ps_solution_to_pickle.py`；分解法：1200 宽大件板 + 其余件进 1168×2408 内缩板（+16,+16）。
> 本目录 `engine.py / lns2.py / run_one.py` 作局部微调（可加 45° 兜底朝向）。实测 140→119 张（70.5%）。

配套说明见 `../../references/merge-nesting.md`。输入只有一个文件：**`pieces_frozen.json`**
（既有切块快照，字段 `src, tag, kind, letters, desc, poly`，顺序即 pi 索引）。

当前目录里的 `pieces_frozen.json` 是 2026-12-23 的实例（风管 265 + 三通 33 = 298 块）。
换项目时替换它即可（或用环境变量 `MERGE_PIECES_JSON=路径`）。

依赖：python3 + shapely + opencv-python(cv2) + numpy + ezdxf + matplotlib/Pillow（预览用）。

## 流程

```bash
cd scripts/merge_nest

# 0) 冒烟：读快照
python -c "import engine; print(len(engine.build_pieces()))"        # 298

# 1) 多起点贪心（建议 12~16 个进程并行，每个 5~6 分钟；step 用 10）
python run_one.py --rule best  --noise 0.25 --seed 223 --step 10 --out res_a.pkl
python run_one.py --rule first --noise 0.15 --seed 205 --step 10 --out res_b.pkl
#    rule: first = 第一个放得下的板；best = 已占面积最大的板优先（best-fit）

# 2) 局部搜优（从最好的 res_*.pkl 出发；多进程并行 10~15 分钟一浪）
python lns2.py --init res_a.pkl --out lns_a.pkl --time 900 --seed 51 --step 10   # 簇拆解重排
python elim.py --init res_a.pkl --out elm_a.pkl --time 900 --seed 11 --step 10   # 定向清板

# 3) 导出交付（板材 DXF / 总览 / manifest / 排版说明 / 标号清单 / 合并对比 / 预览）
python export.py --sol res_a.pkl --out "../../../../Desktop/合并排料_xxx"

# 4) 校验（期望 problems: 0）
python verify.py "../../../../Desktop/合并排料_xxx"
```

## 文件

| 文件 | 作用 |
|---|---|
| `engine.py` | `Packer`：4mm 占用栅格 + `cv2.matchTemplate` + shapely 复核；`load_pieces()` |
| `frozen.py` | 薄封装：转调 `engine.load_pieces()` |
| `run_one.py` | 单次随机多起点贪心 → `res_*.pkl`（`boards` 存 `(pi,deg,x,y)`） |
| `bbf.py` | 逐板填满式贪心（对照实验用，一般不如 FFD） |
| `lns.py` | `State`（从解重建板）/ `load_res` |
| `lns2.py` | 簇拆解重排 LNS（工作副本 + 回滚，接受前 `validate`） |
| `elim.py` | 定向清板（单板/两板供体逐个试塞回其它板） |
| `export.py` + `my_previews.py` | 导出全部交付物（板名=大写面字母+小写边标签，ENG=板名+X份数） |
| `verify.py` | 越界/重叠/间距/文字/余料线/命名 + 逐件对照原清单 |
| `renumber.py` → `renumber_v3.py` | 旧标签→v2→v3 定稿标签；输出 `pieces_v3.json`（=pieces_frozen.json）/`rename_map_v3.json`/`编号对照表.txt` |
| `pieces_frozen.json` | 2026-12-23 实例快照（298 块，**已是新编号**：A1..E4 / F1..S1 / T1..AH1 + 小写边标签） |
| `pieces_frozen_旧标签.json` | 同一批 298 块的旧标签快照（`E01-1/A-1/AM-1/e06o-1…`，结果 pickle 的 pi 顺序与两份一致） |

## 注意

- 解 pickle 里的 `boards` 是 `[(pi, deg, x, y), ...]`（pi = 快照顺序）。换快照必须重新跑，旧解不能混用。
- `export.py` 按 **v3 定稿命名**：板材名/ENG/文件名 = 两位编号+X份数 一体（`01X4`…）；件标签 面=大写+序号、边=同面字母小写+序号（不分内外弯）。
  若手头是旧标签快照，先跑 `python renumber.py` 重编（`export.py`/`verify.py` 用环境变量 `MERGE_PIECES_JSON` 指定快照路径，默认 `pieces_frozen.json`）。
- 重编规则：规格字母顺序 = 三通 A–E → 弯头 F–S → 变径 T–Z、AA–AH；边字母 = 三通 a–e → 弯头 f–z、aa–ag → 变径 ah–av。
- 一次别开超过 ~16 个进程（本机 15.6G 内存 / 32 逻辑核）。
