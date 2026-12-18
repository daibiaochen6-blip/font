#!/usr/bin/env python3
"""临时检查脚本 3：表大小、点数与 IUP 调用方式。"""
from fontTools.ttLib import TTFont
from fontTools.varLib import iup


def main():
    sf = TTFont("fonts/base/SF-Pro.ttf")
    print("SF table sizes:")
    for tag, entry in sorted(sf.reader.tables.items()):
        print(f"  {tag}: {entry.length}")

    pf = TTFont("fonts/donor/PingFangUI.ttc", fontNumber=0)
    print("PF table sizes:")
    for tag, entry in sorted(pf.reader.tables.items()):
        print(f"  {tag}: {entry.length}")

    cmap = pf.getBestCmap()
    glyf = pf["glyf"]
    gvar = pf["gvar"]
    ranges = [(0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0x3000, 0x303F), (0xFF00, 0xFFEF)]
    target = []
    for lo, hi in ranges:
        for cp in range(lo, hi + 1):
            if cp in cmap:
                target.append(cmap[cp])
    target = list(dict.fromkeys(target))
    total_points = 0
    for gname in target:
        glyph = glyf[gname]
        glyph.expand(glyf)
        total_points += len(glyph.coordinates) + 4
    print("target glyphs:", len(target), "total points(incl phantom):", total_points)

    # 测试 IUP 需要 origCoords 包含幻影点；用占位幻影点验证返回长度与值
    for cp in (0x4E2D, 0x4E00):
        gname = cmap[cp]
        glyph = glyf[gname]
        glyph.expand(glyf)
        coords = list(glyph.coordinates)
        ends = list(glyph.endPtsOfContours)
        tv = next(t for t in gvar.variations[gname] if t.axes == {"wght": (-1.0, -1.0, 0.0)})
        orig = coords + [(0, 0), (1000, 0), (0, 0), (0, 0)]
        deltas = list(tv.coordinates)
        try:
            expanded = iup.iup_delta(deltas, orig, ends)
            print(f"U+{cp:04X} iup_delta len={len(expanded)} first4={expanded[:4]} tail={expanded[-4:]}")
        except Exception as exc:
            print(f"U+{cp:04X} iup_delta err:", type(exc).__name__, exc)
        try:
            from fontTools.ttLib.tables._g_v_a_r import TupleVariation
            tv2 = TupleVariation(axes=dict(tv.axes), coordinates=list(deltas))
            tv2.calcInferredDeltas(orig, ends)
            print(f"U+{cp:04X} calcInferred len={len(tv2.coordinates)} first4={tv2.coordinates[:4]} tail={tv2.coordinates[-4:]}")
        except Exception as exc:
            print(f"U+{cp:04X} calcInferred err:", type(exc).__name__, exc)

    # 原始 gvar 对目标 CJK 的坐标非空比例估计（粗略）
    # 找出一个没有 wght 的 uni3000 轮廓信息
    g = glyf[cmap.get(0x3000, "uni3000")]
    print("U+3000 glyph:", cmap.get(0x3000), "isComposite:", g.isComposite(), "numContours:", getattr(g, "numberOfContours", None))


if __name__ == "__main__":
    main()
