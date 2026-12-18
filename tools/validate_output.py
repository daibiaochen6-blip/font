#!/usr/bin/env python3
"""在 Actions 中校验合并后的可变字体：结构与字重插值精度。"""
from fontTools.ttLib import TTFont
from fontTools.varLib import iup

OUTPUT = "dist/SFPro-PingFangSC.ttf"
BASE = "fonts/base/SF-Pro.ttf"
DONOR = "fonts/donor/PingFangUI.ttc"


def normalize_axis(value, axis):
    if value < axis.defaultValue:
        return (value - axis.defaultValue) / (axis.defaultValue - axis.minValue)
    if value > axis.defaultValue:
        return (value - axis.defaultValue) / (axis.maxValue - axis.defaultValue)
    return 0.0


def apply_avar(font, tag, value):
    if "avar" not in font:
        return value
    segments = font["avar"].segments.get(tag)
    if not segments:
        return value
    keys = sorted(segments)
    if value <= keys[0]:
        return segments[keys[0]]
    if value >= keys[-1]:
        return segments[keys[-1]]
    for i in range(len(keys) - 1):
        left, right = keys[i], keys[i + 1]
        if left <= value <= right:
            t = 0.0 if right == left else (value - left) / (right - left)
            return segments[left] + t * (segments[right] - segments[left])
    return value


def tent(q, triple):
    start, peak, end = triple
    if q < start or q > end:
        return 0.0
    if q == peak:
        return 1.0
    if q < peak:
        if peak == start:
            return 1.0
        return (q - start) / (peak - start)
    if end == peak:
        return 1.0
    return (end - q) / (end - peak)


def find_tv(tvs, target):
    for tv in tvs:
        axes = tv.axes or {}
        if set(axes) == {"wght"}:
            vals = axes["wght"]
            if all(abs(a - b) < 1e-4 for a, b in zip(vals, target)):
                return tv
    return None


def expand_delta(tv, orig_full, ends):
    n = len(orig_full)
    if tv is None or tv.coordinates is None:
        return [(0, 0)] * n
    raw = list(tv.coordinates)
    if len(raw) < n:
        raw = raw + [(0, 0)] * (n - len(raw))
    elif len(raw) > n:
        raw = raw[:n]
    if any(c is None for c in raw):
        raw = list(iup.iup_delta(raw, orig_full, ends))
    return [(int(round(c[0])) if c else 0, int(round(c[1])) if c else 0) for c in raw]


def main():
    out = TTFont(OUTPUT)
    print("[输出] 文件加载成功")
    print("  tables:", sorted(out.keys()))
    fvar = out["fvar"]
    print("  fvar axes:", [(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in fvar.axes])
    print("  numGlyphs:", out["maxp"].numGlyphs, "upem:", out["head"].unitsPerEm)
    print("  names:", {nid: out["name"].getDebugName(nid) for nid in (1, 2, 4, 6)})

    cmap = out.getBestCmap()
    counts = {
        "CJK基本区": sum(1 for cp in cmap if 0x4E00 <= cp <= 0x9FFF),
        "扩展A": sum(1 for cp in cmap if 0x3400 <= cp <= 0x4DBF),
        "中文标点": sum(1 for cp in cmap if 0x3000 <= cp <= 0x303F),
        "全角形式": sum(1 for cp in cmap if 0xFF00 <= cp <= 0xFFEF),
    }
    print("  cmap 中文覆盖:", counts, "总 cmap:", len(cmap))
    for cp in (0x4E2D, 0x9FA5, 0x3002, 0xFF01):
        print(f"  U+{cp:04X} -> {cmap.get(cp)}")

    # 加载 donor 计算参考轮廓
    donor = TTFont(DONOR, fontNumber=0)
    d_glyf = donor["glyf"]
    d_gvar = donor["gvar"]
    d_cmap = donor.getBestCmap()
    d_axis = next(a for a in donor["fvar"].axes if a.axisTag == "wght")
    d_p0 = apply_avar(donor, "wght", normalize_axis(400.0, d_axis))

    out_glyf = out["glyf"]
    out_gvar = out["gvar"]
    out_hmtx = out["hmtx"]
    out_axis = next(a for a in fvar.axes if a.axisTag == "wght")

    for cp in (0x4E2D, 0x9FA5, 0x3002):
        src_name = d_cmap[cp]
        dst_name = cmap[cp]
        src_glyph = d_glyf[src_name]
        src_glyph.expand(d_glyf)
        s_coords = list(src_glyph.coordinates)
        s_ends = list(src_glyph.endPtsOfContours)
        adv = donor["hmtx"][src_name][0]
        orig_full = s_coords + [(0, 0), (adv, 0), (0, 0), (0, 0)]
        tvs = d_gvar.variations[src_name]
        dmin = expand_delta(find_tv(tvs, (-1.0, -1.0, 0.0)), orig_full, s_ends)
        dmax = expand_delta(find_tv(tvs, (0.0, 1.0, 1.0)), orig_full, s_ends)
        npts = len(s_coords)

        exp_total = []
        for i in range(npts):
            x = s_coords[i][0] + max(-d_p0, 0) * dmin[i][0] + max(d_p0, 0) * dmax[i][0]
            y = s_coords[i][1] + max(-d_p0, 0) * dmin[i][1] + max(d_p0, 0) * dmax[i][1]
            exp_total.append((x * 2.048, y * 2.048))

        dst_glyph = out_glyf[dst_name]
        dst_glyph.expand(out_glyf)
        o_coords = list(dst_glyph.coordinates)
        o_ends = list(dst_glyph.endPtsOfContours)
        o_adv = out_hmtx[dst_name][0]
        print(f"\n字形 U+{cp:04X}: src={src_name} dst={dst_name} 点数={npts} 输出点数={len(o_coords)} "
              f"advance={o_adv} 输出tuples={len(out_gvar.variations.get(dst_name, []))}")

        # 默认轮廓(对应 base wght=400) 与期望对比
        max_default_err = max(
            max(abs(o_coords[i][0] - exp_total[i][0]), abs(o_coords[i][1] - exp_total[i][1]))
            for i in range(min(npts, len(o_coords)))
        )
        print(f"  默认(wght=400) 轮廓最大误差: {max_default_err:.2f} 字体单位")

        o_orig_full = o_coords + [(0, 0), (o_adv, 0), (0, 0), (0, 0)]
        o_tvs = out_gvar.variations.get(dst_name, [])
        for w in (1, 100, 300, 400, 500, 600, 700, 800, 900, 1000):
            clamped_w = min(max(w, d_axis.minValue), d_axis.maxValue)
            p_true = apply_avar(donor, "wght", normalize_axis(clamped_w, d_axis))
            q = apply_avar(out, "wght", normalize_axis(float(w), out_axis))
            cur = [list(pt) for pt in o_coords]
            for tv in o_tvs:
                scalar = tent(q, tv.axes["wght"])
                if scalar == 0:
                    continue
                delta = expand_delta(tv, o_orig_full, o_ends)
                for i in range(len(cur)):
                    cur[i][0] += scalar * delta[i][0]
                    cur[i][1] += scalar * delta[i][1]
            err = 0.0
            for i in range(len(cur)):
                ex = (s_coords[i][0] + max(-p_true, 0) * dmin[i][0] + max(p_true, 0) * dmax[i][0]) * 2.048
                ey = (s_coords[i][1] + max(-p_true, 0) * dmin[i][1] + max(p_true, 0) * dmax[i][1]) * 2.048
                err = max(err, abs(cur[i][0] - ex), abs(cur[i][1] - ey))
            print(f"  wght={w:4d} q={q:+.4f} donor_p={p_true:+.4f} 与同重量PingFang轮廓最大误差: {err:.1f} units")

    # HVAR 映射检查
    hvar = out["HVAR"].table
    mapping = getattr(hvar.AdvWidthMap, "mapping", None)
    if isinstance(mapping, dict):
        print("\nHVAR 新字形映射:", {n: mapping.get(n) for n in (cmap[0x4E2D], cmap[0x9FA5], cmap[0x3002])})

    # 用 HarfBuzz 实际排版，检查字重变化下的步进宽度与字形映射
    try:
        import uharfbuzz as hb
        blob = hb.Blob.from_file_path(OUTPUT)
        face = hb.Face(blob)
        hb_font = hb.Font(face)
        text = "中文字体测试ABC"
        for w in (100, 400, 900):
            hb_font.set_variations({"wght": w, "wdth": 100, "opsz": 28})
            buf = hb.Buffer()
            buf.add_str(text)
            buf.guess_segment_properties()
            hb.shape(hb_font, buf, {"kern": True, "liga": True})
            gids = [info.codepoint for info in buf.glyph_infos]
            advs = [pos.x_advance for pos in buf.glyph_positions]
            print(f"\nHarfBuzz wght={w} text={text}")
            print("  gids:", gids)
            print("  advances:", advs)
    except Exception as exc:
        print("HarfBuzz 校验不可用:", type(exc).__name__, exc)
    print("[校验完成]")


if __name__ == "__main__":
    main()
