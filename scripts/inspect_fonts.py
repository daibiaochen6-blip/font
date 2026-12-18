#!/usr/bin/env python3
"""临时检查脚本：打印 fonts/base 与 fonts/donor 内字体结构信息。"""
import json
from pathlib import Path

from fontTools.ttLib import TTCollection, TTFont


def print_axis_info(font):
    if "fvar" not in font:
        return
    fvar = font["fvar"]
    axes = [
        {"tag": a.axisTag, "min": a.minValue, "default": a.defaultValue, "max": a.maxValue}
        for a in fvar.axes
    ]
    instances = [
        {"name": font["name"].getDebugName(i.subfamilyNameID), "coords": i.coordinates}
        for i in fvar.instances
    ]
    print("  fvar axes:", json.dumps(axes, ensure_ascii=False))
    print("  fvar instances:", len(instances), json.dumps(instances[:14], ensure_ascii=False))


def inspect_font(font, label):
    print("=" * 78)
    print("FONT:", label)
    print("  tables:", sorted(font.keys()))
    print("  unitsPerEm:", font["head"].unitsPerEm, "numGlyphs:", font["maxp"].numGlyphs,
          "post.format:", font["post"].formatType)
    cmap = font.getBestCmap() or {}
    cjk_basic = [cp for cp in cmap if 0x4E00 <= cp <= 0x9FFF]
    cjk_ext = [cp for cp in cmap if 0x3400 <= cp <= 0x4DBF or 0x20000 <= cp <= 0x2FA1F]
    cjk_punct = [cp for cp in cmap if 0x3000 <= cp <= 0x303F or 0xFF00 <= cp <= 0xFFEF]
    print(f"  cmap total={len(cmap)} cjk_basic={len(cjk_basic)} cjk_ext={len(cjk_ext)} "
          f"cjk_punct_fullwidth={len(cjk_punct)} has_4E00={0x4E00 in cmap}")
    print_axis_info(font)

    if "name" in font:
        n = font["name"]
        print("  names:", {nid: n.getDebugName(nid) for nid in (1, 2, 4, 6, 16, 17, 25)})
    if "OS/2" in font:
        os2 = font["OS/2"]
        print("  OS/2 weightClass:", os2.usWeightClass, "fsSelection:", bin(os2.fsSelection),
              "typo:", os2.sTypoAscender, os2.sTypoDescender, os2.sTypoLineGap,
              "win:", os2.usWinAscent, os2.usWinDescent)
    if "hhea" in font:
        h = font["hhea"]
        print("  hhea asc/desc/gap:", h.ascent, h.descent, h.lineGap,
              "numberOfHMetrics:", h.numberOfHMetrics)
    if "avar" in font:
        print("  avar:", font["avar"].segments)
    if "STAT" in font:
        try:
            print("  STAT version:", font["STAT"].table.Version)
        except Exception as exc:
            print("  STAT err:", exc)

    if "gvar" in font:
        gvar = font["gvar"]
        shared = getattr(gvar, "sharedTuples", None)
        print("  gvar version:", gvar.version, "axisCount:", getattr(gvar, "axisCount", None),
              "sharedTuples:", (len(shared) if shared is not None else getattr(gvar, "sharedTupleCount", None)),
              "glyphs_with_variations:", len(gvar.variations))
        samples = []
        if "A" in gvar.variations:
            samples.append("A")
        if "one" in gvar.variations:
            samples.append("one")
        if 0x4E00 in cmap:
            samples.append(cmap[0x4E00])
        if 0x4E2D in cmap:
            samples.append(cmap[0x4E2D])
        for gname in samples:
            if gname in gvar.variations:
                vs = gvar.variations[gname]
                print(f"    gvar[{gname}]: {len(vs)} tuples")
                for t in vs[:8]:
                    coords = None
                    if t.coordinates is not None:
                        coords = [c[:5] for c in t.coordinates[:2]]
                    print(f"      axes={t.axes} nPoints={len(t.coordinates) if t.coordinates is not None else None} "
                          f"sampleDeltas={coords}")

    if "HVAR" in font:
        try:
            hvar = font["HVAR"].table
            print("  HVAR: VarStore=", hvar.VarStore is not None,
                  "AdvanceMapping=", hvar.AdvanceWidthMapping is not None,
                  "LSBs=", hvar.LsbMapping is not None,
                  "RSBs=", hvar.RsbMapping is not None)
        except Exception as exc:
            print("  HVAR err:", exc)
    if "glyf" in font:
        glyf = font["glyf"]
        composites = 0
        for name in font.getGlyphOrder():
            if glyf[name].isComposite():
                composites += 1
        print("  glyf composites:", composites)
        if 0x4E00 in cmap:
            gname = cmap[0x4E00]
            glyph = glyf[gname]
            print(f"  sample CJK glyph U+4E00 name={gname} isComposite={glyph.isComposite()} "
                  f"numberOfContours={getattr(glyph, 'numberOfContours', None)}")
        if 0x4E2D in cmap:
            gname = cmap[0x4E2D]
            glyph = glyf[gname]
            print(f"  sample CJK glyph U+4E2D name={gname} isComposite={glyph.isComposite()} "
                  f"numberOfContours={getattr(glyph, 'numberOfContours', None)}")
    if "GDEF" in font:
        try:
            gdef = font["GDEF"].table
            print("  GDEF version:", gdef.Version, "GlyphClassDef:", gdef.GlyphClassDef is not None,
                  "VarStore:", getattr(gdef, "VarStore", None) is not None)
        except Exception as exc:
            print("  GDEF err:", exc)
    for tag in ("GSUB", "GPOS"):
        if tag in font:
            table = font[tag].table
            feats = sorted({fr.FeatureTag for fr in table.FeatureList.FeatureRecord}) if table.FeatureList else []
            print(f"  {tag} features:", feats)


def inspect_path(path):
    suffix = path.suffix.lower()
    if suffix == ".ttc":
        coll = TTCollection(str(path), lazy=True)
        print(f"TTC {path.name}: {len(coll.fonts)} fonts")
        for index in range(len(coll.fonts)):
            try:
                font = TTFont(str(path), fontNumber=index, lazy=False)
                inspect_font(font, f"{path.name} #{index}")
                font.close()
            except Exception as exc:
                print(f"  [ERROR] font #{index}: {exc}")
        coll.close()
    elif suffix in (".ttf", ".otf"):
        font = TTFont(str(path), lazy=False)
        inspect_font(font, path.name)
        font.close()


def main():
    for folder in ("fonts/base", "fonts/donor"):
        path = Path(folder)
        if not path.is_dir():
            continue
        for item in sorted(path.iterdir()):
            if item.is_file() and item.suffix.lower() in (".ttf", ".otf", ".ttc"):
                inspect_path(item)


if __name__ == "__main__":
    main()
