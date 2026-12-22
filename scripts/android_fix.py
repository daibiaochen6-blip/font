# -*- coding: utf-8 -*-
"""安卓字体度量修复 + 整体缩放。

来源：《安卓字体显示修复与缩放方法》
1. 修复 Android(Skia/FreeType) 用 head.yMin/yMax 计算行高导致行距异常的问题：
   排除私有区(PUA)大符号，用普通字符的真实上下边界重设 head.yMin/yMax。
2. 将整体字形与所有字体单位相关数据统一按 scale 缩放（unitsPerEm 不变）。
"""

import math

from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates


def fix_android_metrics_and_scale(font, scale=0.97):
    scale = float(scale)

    def sx(v):
        x = v * scale
        if x >= 0:
            return int(math.floor(x + 0.5))
        return int(math.ceil(x - 0.5))

    def log(msg):
        print(msg, flush=True)

    def scale_glyf():
        glyf = font["glyf"]
        order = font.getGlyphOrder()
        log(f"[android-fix] 缩放 {len(order)} 个字形 ...")
        for name in order:
            g = glyf[name]
            if g.numberOfContours == 0:
                continue
            if g.isComposite():
                for comp in g.components:
                    if hasattr(comp, "x") and hasattr(comp, "y"):
                        comp.x = sx(comp.x)
                        comp.y = sx(comp.y)
            else:
                g.coordinates = GlyphCoordinates([(sx(x), sx(y)) for x, y in g.coordinates])
        for name in order:
            g = glyf[name]
            if g.numberOfContours != 0:
                g.recalcBounds(glyf)

    def scale_gvar():
        if "gvar" not in font:
            return
        gvar = font["gvar"]
        count = 0
        for tvs in gvar.variations.values():
            for tv in tvs:
                coords = tv.coordinates
                if coords is None:
                    continue
                for i, pt in enumerate(coords):
                    if pt is not None:
                        coords[i] = (sx(pt[0]), sx(pt[1]))
                        count += 1
        log(f"[android-fix] gvar 已缩放 {count} 个增量点")

    def scale_var_store(store):
        if store is None:
            return
        for vd in store.VarData:
            vd.Item = [[sx(v) for v in row] for row in vd.Item]

    def scale_variation_tables():
        for tag in ("HVAR", "VVAR", "MVAR"):
            if tag in font:
                table = font[tag].table
                store = getattr(table, "VarStore", None)
                if store is not None:
                    scale_var_store(store)
                    log(f"[android-fix] {tag} VarStore 增量已缩放")

    def scale_gpos():
        if "GPOS" not in font:
            return
        seen = set()
        count = 0

        def walk(o, depth=0):
            nonlocal count
            if depth > 12 or isinstance(o, (int, float, str, bytes, bool, type(None))):
                return
            if isinstance(o, (list, tuple)):
                for x in o:
                    walk(x, depth + 1)
                return
            if id(o) in seen:
                return
            seen.add(id(o))
            cls = type(o).__name__
            if cls == "ValueRecord":
                for attr in ("XPlacement", "YPlacement", "XAdvance", "YAdvance"):
                    if hasattr(o, attr):
                        setattr(o, attr, sx(getattr(o, attr)))
                        count += 1
                return
            if hasattr(o, "XCoordinate") and hasattr(o, "YCoordinate"):
                o.XCoordinate = sx(o.XCoordinate)
                o.YCoordinate = sx(o.YCoordinate)
                count += 2
                return
            if hasattr(o, "__dict__"):
                for v in o.__dict__.values():
                    walk(v, depth + 1)

        walk(font["GPOS"].table)
        log(f"[android-fix] GPOS 已缩放 {count} 个定位值")

    def scale_metrics():
        glyf = font["glyf"]
        hmtx = font["hmtx"].metrics
        order = font.getGlyphOrder()

        for name in order:
            adv, _old_lsb = hmtx[name]
            g = glyf[name]
            xmin = 0 if g.numberOfContours == 0 else g.xMin
            hmtx[name] = (sx(adv), xmin)

        if "vmtx" in font:
            vmtx = font["vmtx"].metrics
            for name in order:
                if name in vmtx:
                    adv_h, tsb = vmtx[name]
                    vmtx[name] = (sx(adv_h), sx(tsb))

        hhea = font["hhea"]
        hhea.ascent = sx(hhea.ascent)
        hhea.descent = sx(hhea.descent)
        hhea.lineGap = sx(hhea.lineGap)
        hhea.advanceWidthMax = max(adv for adv, _lsb in hmtx.values())
        hhea.minLeftSideBearing = min(lsb for _adv, lsb in hmtx.values())
        min_rsb = 10 ** 9
        max_extent = 0
        for name in order:
            adv, lsb = hmtx[name]
            g = glyf[name]
            if g.numberOfContours == 0:
                rsb = adv
                extent = 0
            else:
                width = g.xMax - g.xMin
                rsb = adv - lsb - width
                extent = lsb + width
            if rsb < min_rsb:
                min_rsb = rsb
            if extent > max_extent:
                max_extent = extent
        hhea.minRightSideBearing = min_rsb
        hhea.xMaxExtent = max_extent

        if "vhea" in font:
            vhea = font["vhea"]
            for attr in (
                "ascent", "descent", "lineGap",
                "advanceHeightMax", "minTopSideBearing", "minBottomSideBearing", "yMaxExtent",
            ):
                if hasattr(vhea, attr):
                    setattr(vhea, attr, sx(getattr(vhea, attr)))

        os2 = font["OS/2"]
        for attr in (
            "xAvgCharWidth",
            "ySubscriptXSize", "ySubscriptYSize", "ySubscriptXOffset", "ySubscriptYOffset",
            "ySuperscriptXSize", "ySuperscriptYSize", "ySuperscriptXOffset", "ySuperscriptYOffset",
            "yStrikeoutSize", "yStrikeoutPosition",
            "sTypoAscender", "sTypoDescender", "sTypoLineGap",
            "usWinAscent", "usWinDescent", "sxHeight", "sCapHeight",
        ):
            if hasattr(os2, attr):
                setattr(os2, attr, sx(getattr(os2, attr)))

        post = font["post"]
        post.underlinePosition = sx(post.underlinePosition)
        post.underlineThickness = sx(post.underlineThickness)

        head = font["head"]
        non_empty = [glyf[n] for n in order if glyf[n].numberOfContours != 0]
        head.xMin = min(g.xMin for g in non_empty)
        head.xMax = max(g.xMax for g in non_empty)

        # 安卓用 head.yMax/yMin 计算 top/bottom：排除私有区大符号，取普通字符真实上下边界
        cmap = font.getBestCmap()
        y_min = 10 ** 9
        y_max = -10 ** 9
        for cp, name in cmap.items():
            if 0xE000 <= cp <= 0xF8FF or cp >= 0xF0000:
                continue
            g = glyf[name]
            if g.numberOfContours == 0:
                continue
            y_min = min(y_min, g.yMin)
            y_max = max(y_max, g.yMax)
        head.yMin = y_min
        head.yMax = y_max

        log(
            f"[android-fix] scale={scale} upem={head.unitsPerEm}; "
            f"hhea ascent/descent={hhea.ascent}/{hhea.descent}; "
            f"OS/2 typo={os2.sTypoAscender}/{os2.sTypoDescender}; "
            f"head yMin/yMax={head.yMin}/{head.yMax}, xMin/xMax={head.xMin}/{head.xMax}"
        )

    scale_glyf()
    scale_gvar()
    scale_variation_tables()
    scale_gpos()
    scale_metrics()

    # 防止保存时 maxp 编译按全部字形重算并覆盖 head 包围盒
    font.recalcBBoxes = False
    font.recalcTimestamp = False
    log("[android-fix] 安卓度量修复与整体缩放完成")
