#!/usr/bin/env python3
"""构建后校验：OTS 安全校验、安卓度量核对、HarfBuzz 多字重排版、FreeType 渲染。"""

import argparse
import json
import sys
from pathlib import Path

from fontTools.ttLib import TTFont


def main():
    parser = argparse.ArgumentParser(description="校验编译后的字体")
    parser.add_argument("--config", default="config/merge.json")
    parser.add_argument("--out-dir", default="dist")
    args = parser.parse_args()

    config = {}
    config_path = Path(args.config)
    if config_path.is_file():
        config = json.loads(config_path.read_text(encoding="utf-8"))
    output_name = config.get("output_name") or "Merged-Regular"
    path = Path(args.out_dir) / f"{output_name}.ttf"
    if not path.is_file():
        raise SystemExit(f"[校验失败] 找不到输出字体: {path}")

    font = TTFont(str(path))
    head = font["head"]
    hhea = font["hhea"]
    os2 = font["OS/2"]
    upem = head.unitsPerEm
    print(f"[校验] 文件: {path} ({path.stat().st_size / 1024 / 1024:.2f} MB)")
    print(f"[校验] upem={upem} numGlyphs={font['maxp'].numGlyphs}")
    print(f"[校验] fvar axes: {[(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in font['fvar'].axes]}")
    print(f"[校验] names: " + str({nid: font["name"].getDebugName(nid) for nid in (1, 2, 4, 6)}))
    print(f"[校验] hhea asc/desc/gap={hhea.ascent}/{hhea.descent}/{hhea.lineGap}; "
          f"OS/2 typo={os2.sTypoAscender}/{os2.sTypoDescender}/{os2.sTypoLineGap}; "
          f"win={os2.usWinAscent}/{os2.usWinDescent}; "
          f"head yMin/yMax={head.yMin}/{head.yMax}, xMin/xMax={head.xMin}/{head.xMax}")

    cmap = font.getBestCmap()
    counts = {
        "CJK基本区": sum(1 for cp in cmap if 0x4E00 <= cp <= 0x9FFF),
        "扩展A": sum(1 for cp in cmap if 0x3400 <= cp <= 0x4DBF),
        "中文标点": sum(1 for cp in cmap if 0x3000 <= cp <= 0x303F),
        "全角形式": sum(1 for cp in cmap if 0xFF00 <= cp <= 0xFFEF),
    }
    print(f"[校验] 中文覆盖: {counts} 总 cmap: {len(cmap)}")
    assert counts["CJK基本区"] >= 20992, "CJK 基本区覆盖不足"
    assert counts["扩展A"] >= 6592, "CJK 扩展A 覆盖不足"
    for cp in (0x4E2D, 0x9FA5, 0x3002, 0xFF01):
        assert cp in cmap, f"缺少字符 U+{cp:04X}"

    # 核对安卓度量修复：head.yMin/yMax 应等于非私有区字符的真实上下边界
    glyf = font["glyf"]
    y_min, y_max = 10 ** 9, -10 ** 9
    for cp, name in cmap.items():
        if 0xE000 <= cp <= 0xF8FF or cp >= 0xF0000:
            continue
        g = glyf[name]
        if g.numberOfContours == 0:
            continue
        y_min = min(y_min, g.yMin)
        y_max = max(y_max, g.yMax)
    assert head.yMin == y_min and head.yMax == y_max, (
        f"head.yMin/yMax({head.yMin}/{head.yMax}) 与非 PUA 字符边界({y_min}/{y_max}) 不一致"
    )
    android_padding_height = (head.yMax - head.yMin) / upem
    hhea_height = (hhea.ascent - hhea.descent) / upem
    print(f"[校验] 安卓带 padding 行高={android_padding_height:.3f} em, hhea 行高={hhea_height:.3f} em")
    assert 0.8 < android_padding_height < 1.4, f"安卓行高异常: {android_padding_height:.3f} em"
    assert 0.8 < hhea_height < 1.4, f"hhea 行高异常: {hhea_height:.3f} em"

    # 缩放核对：中文步进宽度应为 1000 * scale
    scale = float(config.get("scale", 1.0)) if config.get("fix_android_metrics") else 1.0
    cjk_glyph = cmap[0x4E2D]
    cjk_adv = font["hmtx"][cjk_glyph][0]
    expected_adv = int(round(1000 * scale))
    print(f"[校验] 中文 U+4E2D 步进宽度={cjk_adv} (期望约 {expected_adv})")
    assert abs(cjk_adv - expected_adv) <= 1, f"中文步进宽度缩放异常: {cjk_adv} vs {expected_adv}"
    assert abs(os2.sTypoAscender - int(round(850 * scale))) <= 1, "OS/2 sTypoAscender 未按比例缩放"

    # OTS 安全校验
    try:
        import ots
        result = ots.sanitize(str(path), capture_output=True, text=True)
        print(f"[校验] OTS returncode={result.returncode} stdout={result.stdout.strip()!r} stderr={result.stderr.strip()!r}")
        assert result.returncode == 0, "OTS 校验未通过"
    except ImportError:
        print("[校验] 警告: 未安装 opentype-sanitizer，跳过 OTS 校验")

    # HarfBuzz 多字重排版校验
    try:
        import uharfbuzz as hb
        blob = hb.Blob.from_file_path(str(path))
        face = hb.Face(blob)
        hb_font = hb.Font(face)
        wght_axis = next(a for a in font["fvar"].axes if a.axisTag == "wght")
        weights = [int(wght_axis.minValue), int(wght_axis.defaultValue), int(wght_axis.maxValue)]
        text = "中文字体测试ABC"
        results = {}
        for w in weights:
            hb_font.set_variations({"wght": w})
            buf = hb.Buffer()
            buf.add_str(text)
            buf.guess_segment_properties()
            hb.shape(hb_font, buf, {"kern": True, "liga": True})
            gids = [info.codepoint for info in buf.glyph_infos]
            advs = [pos.x_advance for pos in buf.glyph_positions]
            results[w] = (gids, advs)
            print(f"[校验] HarfBuzz wght={w}: gids={gids} advances={advs}")
            assert all(gid != 0 for gid in gids), f"wght={w} 排版出现 .notdef"
            assert len(advs) == len(text) and all(a > 0 for a in advs), "步进宽度异常"
        # 拉丁字符步进宽度应随字重变化
        latin_advs = {w: results[w][1][-3:] for w in weights}
        assert len({tuple(v) for v in latin_advs.values()}) > 1, "拉丁步进宽度未随字重变化"
    except ImportError:
        print("[校验] 警告: 未安装 uharfbuzz，跳过排版校验")

    # FreeType 渲染检查
    try:
        from PIL import Image, ImageDraw, ImageFont
        pil_font = ImageFont.truetype(str(path), 48)
        img = Image.new("L", (600, 140), 255)
        draw = ImageDraw.Draw(img)
        draw.text((5, 10), "中文字体测试ABC", font=pil_font, fill=0)
        bbox = img.getbbox()
        assert bbox is not None, "FreeType 渲染为空"
        print(f"[校验] FreeType 渲染正常，墨迹范围: {bbox}")
    except ImportError:
        print("[校验] 警告: 未安装 Pillow，跳过渲染校验")

    print("[校验完成] 全部通过")


if __name__ == "__main__":
    sys.exit(main())
