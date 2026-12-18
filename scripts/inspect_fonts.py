#!/usr/bin/env python3
"""临时检查脚本：分析 PingFang SC 可变字体与 SF Pro 的合并所需细节。"""
import inspect
from collections import Counter

from fontTools.ttLib import TTFont
from fontTools.varLib import iup


def probe_sf_pro():
    font = TTFont("fonts/base/SF-Pro.ttf")
    print("SF Pro dir(HVAR):", [a for a in dir(font["HVAR"].table) if not a.startswith("_")])
    gvar = font["gvar"]
    print("SF Pro dir(gvar):", [a for a in dir(gvar) if not a.startswith("_")])
    tv = gvar.variations["A"][0]
    print("SF Pro TupleVariation dir:", [a for a in dir(tv) if not a.startswith("_")])
    print("SF Pro gvar A tuples:", [(t.axes, len(t.coordinates), sum(1 for c in t.coordinates if c == (0, 0))) for t in gvar.variations["A"][:5]])
    glyf = font["glyf"]
    glyph = glyf["A"]
    print("SF glyph methods:", [a for a in dir(glyph) if not a.startswith("_")])
    print("SF A has glyphOrder? glyf.glyphOrder attr:", hasattr(glyf, "glyphOrder"))


def probe_iup():
    print("iup module:", [n for n in dir(iup) if not n.startswith("_")])
    for name in ("iup_delta", "iup_delta_optimize", "iup_contour", "iup_contour_optimize"):
        if hasattr(iup, name):
            print(" ", name, inspect.signature(getattr(iup, name)))


def probe_pingfang():
    font = TTFont("fonts/donor/PingFangUI.ttc", fontNumber=0)
    glyf = font["glyf"]
    hmtx = font["hmtx"]
    cmap = font.getBestCmap()
    gvar = font["gvar"]
    print("PF dir(HVAR):", [a for a in dir(font["HVAR"].table) if not a.startswith("_")])
    hvar = font["HVAR"].table
    for attr in ("AdvanceWidthMapping", "LsbMapping", "RsbMapping", "VarStore"):
        try:
            val = getattr(hvar, attr)
            print(" PF HVAR", attr, "->", type(val))
        except Exception as exc:
            print(" PF HVAR", attr, "ERR", type(exc).__name__, exc)
    try:
        print(" PF HVAR table keys:", list(hvar.__dict__.keys()))
        if "AdvanceWidthMapping" in hvar.__dict__:
            awm = hvar.__dict__["AdvanceWidthMapping"]
            print("  awm:", type(awm), getattr(awm, "Mapping", None) and len(awm.Mapping))
    except Exception as exc:
        print(" PF HVAR dict err:", exc)

    def count_range(lo, hi):
        return sorted(cp for cp in cmap if lo <= cp <= hi)

    ranges = {
        "basic 4E00-9FFF": (0x4E00, 0x9FFF),
        "extA 3400-4DBF": (0x3400, 0x4DBF),
        "extB+ 20000-3FFFF": (0x20000, 0x3FFFF),
        "punct 3000-303F": (0x3000, 0x303F),
        "fullwidth FF00-FFEF": (0xFF00, 0xFFEF),
        "radicals 2E80-2FFF": (0x2E80, 0x2FFF),
        "compat F900-FAFF": (0xF900, 0xFAFF),
        "compat2 2F800-2FA1F": (0x2F800, 0x2FA1F),
        "kana 3040-30FF": (0x3040, 0x30FF),
        "bopomofo 3100-312F": (0x3100, 0x312F),
    }
    selected = {}
    for label, (lo, hi) in ranges.items():
        cps = count_range(lo, hi)
        print(f"range {label}: {len(cps)}")
        if label in ("basic 4E00-9FFF", "extA 3400-4DBF", "punct 3000-303F", "fullwidth FF00-FFEF"):
            selected[label] = cps

    target_glyphs = []
    for label, cps in selected.items():
        target_glyphs.extend(cmap[cp] for cp in cps)
    target_glyphs = list(dict.fromkeys(target_glyphs))
    print("target glyph count (basic+extA+punct+fullwidth):", len(target_glyphs))

    comp = 0
    missing_gvar = 0
    advances = Counter()
    tuple_sig = Counter()
    none_coord_glyphs = 0
    coord_len_diff = Counter()
    max_tuples = 0
    odd_tuples = Counter()
    for gname in target_glyphs:
        glyph = glyf[gname]
        advances[hmtx[gname][0]] += 1
        if glyph.isComposite():
            comp += 1
        if gname not in gvar.variations:
            missing_gvar += 1
            continue
        tvs = gvar.variations[gname]
        max_tuples = max(max_tuples, len(tvs))
        has_none = False
        for tv in tvs:
            sig = tuple(sorted((ax, tuple(round(v, 4) for v in vals)) for ax, vals in tv.axes.items()))
            tuple_sig[sig] += 1
            if tv.coordinates is None:
                has_none = True
            elif any(c is None for c in tv.coordinates):
                has_none = True
        if has_none:
            none_coord_glyphs += 1
    print("target composites:", comp, "missing gvar:", missing_gvar, "max tuples/glyph:", max_tuples)
    print("advances distribution:", advances.most_common(8))
    print("glyphs with None in gvar coordinates:", none_coord_glyphs)
    print("tuple signatures:")
    for sig, cnt in tuple_sig.most_common(20):
        print("  ", cnt, sig)

    # 抽样字体轮廓与 gvar 细节
    for cp in (0x4E00, 0x4E2D, 0x9FA5, 0x3002):
        gname = cmap.get(cp)
        if not gname:
            continue
        glyph = glyf[gname]
        tv_list = gvar.variations.get(gname, [])
        print(f"sample U+{cp:04X} glyph={gname} composite={glyph.isComposite()} numberOfContours={getattr(glyph, 'numberOfContours', None)}")
        if glyph.isComposite():
            print("  components:", [(c.glyphName, getattr(c, 'x', None), getattr(c, 'y', None), getattr(c, 'flags', None)) for c in glyph.components])
            comp_glyphs = [c.glyphName for c in glyph.components]
            print("  comp glyphs mapped cps:", [hex(c) for c in cmap if cmap[c] in comp_glyphs][:5])
            print("  comp glyph gvar:", {cg: len(gvar.variations.get(cg, [])) for cg in comp_glyphs})
        else:
            glyph.expand(glyf)
            print("  coordinates len:", len(glyph.coordinates), "ends:", glyph.endPtsOfContours[:6])
        for tv in tv_list:
            coords = tv.coordinates
            n_none = sum(1 for c in coords if c is None) if coords is not None else None
            print("  tv axes:", tv.axes, "coords_len:", None if coords is None else len(coords), "none_entries:", n_none)
            if coords is not None:
                print("   first coords:", coords[:4], "last coords:", coords[-6:])

    # 检查 gvar 是否使用共享元组，以及 tuple 坐标在编译时如何保存
    print("PF gvar sharedTupleCount:", getattr(gvar, "sharedTupleCount", None))
    print("PF maxp.numGlyphs:", font["maxp"].numGlyphs, "hhea.numberOfHMetrics:", font["hhea"].numberOfHMetrics)
    print("PF hmtx:\n  glyph order first 5:", font.getGlyphOrder()[:5])
    print("PF post format:", font["post"].formatType)
    # 检查 SF Pro 中将要冲突的名称/尺寸
    print("PF head flags:", font["head"].flags, "PF OS/2 fsType:", font["OS/2"].fsType)


def main():
    import traceback
    for fn in (probe_iup, probe_sf_pro, probe_pingfang):
        print("=" * 78)
        try:
            fn()
        except Exception:
            traceback.print_exc()


if __name__ == "__main__":
    main()
