# JD-skill

用来绘画风管以及给风管排版。

## Skills

- [`jdpaint-vent-nesting`](jdpaint-vent-nesting/) — 精雕（JDPaint 5.19）通风管二维件自动绘图、排料、DXF 出图、刀路/ENG 导出全流程。
  - 含 **v4 通用排料办法**（2026-12-24）：PackingSolver `irregular`（4 朝向、间距 16）+ 分解法（1200 宽大件板 + 1168×2408 内缩板重排），自研栅格引擎（45° 兜底 + LNS）微调；实测 1200×2440 板 140 → 119 张、利用率 70.5%。
  - 命名规则 v3：板材 = 两位编号+X份数（`01X4`…）；面 = 大写字母+序号，边 = 同面字母小写+序号。
  - 入口：`jdpaint-vent-nesting/SKILL.md`；v4 方法详解：`references/merge-nesting-general.md`。
