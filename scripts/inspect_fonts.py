#!/usr/bin/env python3
"""临时检查脚本 2：验证 IUP、HVAR 与 SF Pro gvar 幻影点等细节。"""
import inspect
import traceback
from collections import Counter

from fontTools.ttLib import TTFont
from fontTools.varLib import iup


def main():
    # ---------- PingFang ----------
    pf = TTFont("fonts/donor/PingFangUI.ttc", fontNumber=0)
    cmap = pf.getBestCmap()
    glyf = pf["glyf"]
    gvar = pf["gvar"]
    coords_ranges = [(0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0x3000, 0x303F), (0xFF00, 0xFFEF)]
    target = []
    for lo, hi in coords_ranges:
        for cp in range(lo, hi + 1):
            if cp in cmap:
                target.append(cmap[cp])
    target = list(dict.fromkeys(target))
    print("PF target glyphs:", len(target))

    missing_left = []
    missing_right = []
    list_deltas = []
    for gname in target:
        tvs = gvar.variations.get(gname, [])
        has_l = any(tv.axes == {"wght": (-1.0, -1.0, 0.0)} for tv in tvs)
        has_r = any(tv.axes == {"wght": (0.0, 1.0, 1.0)} for tv in tvs)
        if not has_l:
            missing_left.append(gname)
        if not has_r:
            missing_right.append(gname)
    print("missing wght-left tuples:", len(missing_left), missing_left[:5])
    print("missing wght-right tuples:", len(missing_right), missing_right[:5])

    # 指令非空的字形数量 & flags 分布
    hint_glyphs = 0
    for gname in target[:2000]:
        glyph = glyf[gname]
        glyph.expand(glyf)
        prog = getattr(glyph, "program", None)
        if prog is not None and getattr(prog, "getBytecode", lambda: b"")():
            hint_glyphs += 1
    print("hint_glyphs in first 2000:", hint_glyphs)

    # 测试 IUP 行为
    from fontTools.ttLib.tables._g_v_a_r import TupleVariation
    print("calcInferredDeltas:", inspect.signature(TupleVariation.calcInferredDeltas))
    for cp in (0x4E2D, 0x4E00):
        gname = cmap[cp]
        glyph = glyf[gname]
        glyph.expand(glyf)
        coords = list(glyph.coordinates)
        ends = list(glyph.endPtsOfContours)
        tv = next(t for t in gvar.variations[gname] if t.axes == {"wght": (-1.0, -1.0, 0.0)})
        raw = list(tv.coordinates)
        print(f"U+{cp:04X} {gname}: ncoords={len(coords)} ends={ends} raw_len={len(raw)} raw_none={sum(1 for c in raw if c is None)} raw_tail={raw[-4:]}")
        try:
            expanded = iup.iup_delta(raw, coords, ends)
            print("  iup_delta result len:", len(expanded), "tail:", expanded[-6:])
        except Exception:
            print("  iup_delta error:")
            traceback.print_exc()
        try:
            tv2 = tv.__class__(axes=tv.axes, coordinates=list(raw))
            tv2.calcInferredDeltas(coords, ends)
            print("  calcInferredDeltas result len:", len(tv2.coordinates), "tail:", tv2.coordinates[-6:])
        except Exception:
            print("  calcInferredDeltas error:")
            traceback.print_exc()

    # PF HVAR 映射
    hvar = pf["HVAR"].table
    print("PF HVAR AdvWidthMap type:", type(hvar.AdvWidthMap), "dir:", [a for a in dir(hvar.AdvWidthMap) if not a.startswith("_")])
    awm = hvar.AdvWidthMap
    for attr in ("Mapping", "mapping", "mapCount", "format"):
        print("  AdvWidthMap", attr, getattr(awm, attr, "N/A") if attr != "Mapping" else getattr(awm, "Mapping", None) and len(awm.Mapping))
    try:
        gid_map = pf.getReverseGlyphMap()
        gids = [gid_map[g] for g in target[:200]]
        idxs = set()
        for gid in gids:
            try:
                idxs.add(awm[gid])
            except Exception as exc:
                idxs.add(f"ERR:{exc}")
        print("  PF 200 target glyph awm entries:", list(idxs)[:5])
        print("  PF awm[0]:", awm[0], "awm[last old gid 47097]:", awm[47097])
    except Exception:
        traceback.print_exc()

    # ---------- SF Pro ----------
    sf = TTFont("fonts/base/SF-Pro.ttf")
    sf_gvar = sf["gvar"]
    for gname in ("A", "one", "space"):
        tvs = sf_gvar.variations[gname]
        print(f"SF {gname} tuples={len(tvs)}")
        for tv in tvs:
            if any("wght" in ax for ax in tv.axes):
                c = tv.coordinates
                tail = c[-4:] if c is not None else None
                print("   axes=", tv.axes, "len=", None if c is None else len(c), "phantom tail=", tail)
    sf_hvar = sf["HVAR"].table
    print("SF HVAR AdvWidthMap:", type(sf_hvar.AdvWidthMap), "dir:", [a for a in dir(sf_hvar.AdvWidthMap) if not a.startswith("_")])
    sam = sf_hvar.AdvWidthMap
    print("  SF awm dict:", {k: v for k, v in sam.__dict__.items() if k != "Mapping"})
    m = getattr(sam, "Mapping", None)
    print("  SF awm Mapping len:", None if m is None else len(m), "first:", None if m is None else m[:5], "last:", None if m is None else m[-3:])
    print("SF VarStore region count:", len(sf_hvar.VarStore.VarRegionList.Region))
    sf_cmap = sf["cmap"]
    print("SF cmap subtables:", [(t.format, t.platformID, t.platEncID, len(t.cmap)) for t in sf_cmap.tables])

    # SF 命名检查：是否有与 uniXXXX 冲突的名称
    sf_names = set(sf.getGlyphOrder())
    conflicts = sum(1 for cp in range(0x4E00, 0x4E20) if f"uni{cp:04X}" in sf_names)
    print("SF name conflicts sample:", conflicts, "total glyphs:", len(sf_names))


if __name__ == "__main__":
    main()
