#!/usr/bin/env python3
"""字体结合脚本：以 base 字体为基底，从 donor 字体补充或替换字形。

支持 TrueType (glyf) 静态字体。默认策略 fill-missing：
主字体已有的码位保持不变，仅从 donor 补充主字体缺失的码位。
"""

import argparse
import copy
import json
import sys
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

FONT_EXTS = {".ttf", ".otf"}

DEFAULT_CONFIG = {
    "output_name": "Merged-Regular",
    "family_name": "",
    "style_name": "Regular",
    "strategy": "fill-missing",
    "formats": ["ttf", "woff2"],
    "donors": {},
}


def parse_ranges(ranges):
    """解析 ["U+0020-007E", "U+4E00"] 形式的码位范围。"""
    result = []
    for item in ranges or []:
        for part in str(item).split(","):
            part = part.strip().upper()
            if not part:
                continue
            if part.startswith("U+"):
                part = part[2:]
            if "-" in part:
                start, end = part.split("-", 1)
                result.append((int(start, 16), int(end, 16)))
            else:
                value = int(part, 16)
                result.append((value, value))
    return result


def in_ranges(codepoint, ranges):
    return not ranges or any(start <= codepoint <= end for start, end in ranges)


def list_fonts(directory):
    path = Path(directory)
    if not path.is_dir():
        return []
    fonts = [
        p for p in path.iterdir()
        if p.is_file() and p.suffix.lower() in FONT_EXTS and not p.name.startswith(".")
    ]
    return sorted(fonts, key=lambda p: p.name.lower())


def load_font(path):
    font = TTFont(str(path))
    if "fvar" in font:
        raise SystemExit(f"[错误] {path.name} 是可变字体，目前仅支持静态 TTF，请提供静态实例。")
    if "glyf" not in font:
        raise SystemExit(f"[错误] {path.name} 不是 TrueType (glyf) 字体，目前仅支持 TTF。")
    return font


def add_cmap_mapping(font, codepoint, glyph_name):
    """把码位映射写入 base 字体的所有合适 Unicode cmap 子表。"""
    cmap = font["cmap"]
    has_full_table = False
    for table in cmap.tables:
        if not table.isUnicode():
            continue
        if table.format == 4:
            if codepoint <= 0xFFFF:
                table.cmap[codepoint] = glyph_name
        elif table.format in (12, 13):
            table.cmap[codepoint] = glyph_name
            has_full_table = True
    if codepoint > 0xFFFF and not has_full_table:
        subtable = CmapSubtable.newSubtable(12)
        subtable.platformID = 3
        subtable.platEncID = 10
        subtable.language = 0
        subtable.cmap = dict(font.getBestCmap())
        subtable.cmap[codepoint] = glyph_name
        cmap.tables.append(subtable)


class GlyphMerger:
    def __init__(self, base):
        self.base = base
        self.glyf = base["glyf"]
        self.order = list(base.getGlyphOrder())
        self.used_names = set(self.order)
        self.hmtx = base["hmtx"].metrics
        self.vmtx = base["vmtx"].metrics if "vmtx" in base else None
        self.donor = None
        self.donor_cache = {}

    def begin_donor(self, donor):
        self.donor = donor
        self.donor_cache = {}

    def _unique_name(self, source_name, codepoint=None):
        candidates = []
        if codepoint is not None:
            candidates.append(f"uni{codepoint:04X}" if codepoint <= 0xFFFF else f"u{codepoint:X}")
        candidates.append(source_name)
        for name in candidates:
            if name not in self.used_names:
                return name
        base_name = candidates[-1]
        index = 1
        while f"{base_name}.{index}" in self.used_names:
            index += 1
        return f"{base_name}.{index}"

    def copy_glyph(self, source_name, codepoint=None):
        if source_name == ".notdef":
            return ".notdef"
        if source_name in self.donor_cache:
            return self.donor_cache[source_name]
        donor = self.donor
        if source_name not in donor["glyf"].glyphs:
            raise SystemExit(f"[错误] donor 缺少字形 {source_name}")

        target_name = self._unique_name(source_name, codepoint)
        # 先登记名称，防止复合字形互相引用时递归
        self.donor_cache[source_name] = target_name
        self.used_names.add(target_name)

        glyph = copy.deepcopy(donor["glyf"][source_name])
        if glyph.isComposite():
            for component in glyph.components:
                component.glyphName = self.copy_glyph(component.glyphName)

        self.glyf[target_name] = glyph
        self.order.append(target_name)
        self.hmtx[target_name] = donor["hmtx"][source_name]
        if self.vmtx is not None and "vmtx" in donor:
            self.vmtx[target_name] = donor["vmtx"][source_name]
        return target_name

    def finalize(self):
        self.base.setGlyphOrder(self.order)
        self.base["glyf"].glyphOrder = self.order
        self.base["maxp"].numGlyphs = len(self.order)
        if "hhea" in self.base:
            self.base["hhea"].numberOfHMetrics = len(self.order)


def rename_font(font, family_name, style_name):
    """写入新的字体家族名，保持其他 name 记录不变。"""
    family_name = family_name.strip()
    if not family_name:
        return
    style_name = (style_name or "Regular").strip() or "Regular"
    full_name = f"{family_name} {style_name}"
    postscript_name = "".join(ch for ch in full_name if ch.isalnum() or ch in "-") or "MergedFont"
    replacements = {
        1: family_name,
        3: f"{full_name};merged",
        4: full_name,
        6: postscript_name,
        16: family_name,
        17: style_name,
    }
    name_table = font["name"]
    for record in list(name_table.names):
        if record.nameID in replacements:
            name_table.setName(
                replacements[record.nameID],
                record.nameID,
                record.platformID,
                record.platEncID,
                record.langID,
            )


def main():
    parser = argparse.ArgumentParser(description="合并字体：以主字体为基底，从补充字体补充/替换字形")
    parser.add_argument("--config", default="config/merge.json")
    parser.add_argument("--base-dir", default="fonts/base")
    parser.add_argument("--donor-dir", default="fonts/donor")
    parser.add_argument("--out-dir", default="dist")
    parser.add_argument("--strategy", choices=["fill-missing", "donor-wins"], default=None)
    parser.add_argument("--output-name", default=None)
    parser.add_argument("--family", default=None)
    args = parser.parse_args()

    config = copy.deepcopy(DEFAULT_CONFIG)
    config_path = Path(args.config)
    if config_path.is_file():
        with config_path.open("r", encoding="utf-8") as fh:
            config.update(json.load(fh))
    else:
        print(f"[提示] 未找到配置文件 {config_path}，使用默认配置。")

    strategy = args.strategy or config.get("strategy", "fill-missing")
    if strategy not in ("fill-missing", "donor-wins"):
        raise SystemExit(f"[错误] 未知策略: {strategy}")

    base_files = list_fonts(args.base_dir)
    donor_files = list_fonts(args.donor_dir)
    if len(base_files) != 1:
        raise SystemExit(
            f"[错误] {args.base_dir} 需要且只能有 1 个主字体文件，当前找到 {len(base_files)} 个: "
            + ", ".join(p.name for p in base_files)
        )
    if not donor_files:
        raise SystemExit(f"[错误] {args.donor_dir} 中没有找到补充字体文件。")

    base_path = base_files[0]
    print(f"[主字体] {base_path.name}")
    print(f"[补充字体] {', '.join(p.name for p in donor_files)}")
    print(f"[策略] {strategy}")

    base = load_font(base_path)
    original_cmap = dict(base.getBestCmap())
    merger = GlyphMerger(base)
    glyph_count_before = len(merger.order)

    donor_configs = config.get("donors") or {}
    assigned_by_donor = set()

    for donor_path in donor_files:
        donor = load_font(donor_path)
        donor_cmap = donor.getBestCmap()
        donor_cfg = donor_configs.get(donor_path.name) or {}
        ranges = parse_ranges(donor_cfg.get("ranges", []))
        replace = bool(donor_cfg.get("replace", strategy == "donor-wins"))

        merger.begin_donor(donor)
        added = 0
        replaced = 0
        for codepoint in sorted(donor_cmap):
            if codepoint in assigned_by_donor:
                continue
            if not in_ranges(codepoint, ranges):
                continue
            existed = codepoint in original_cmap
            if existed and not replace:
                continue
            source_name = donor_cmap[codepoint]
            if source_name == ".notdef":
                continue
            target_name = merger.copy_glyph(source_name, codepoint)
            add_cmap_mapping(base, codepoint, target_name)
            assigned_by_donor.add(codepoint)
            if existed:
                replaced += 1
            else:
                added += 1
        print(f"[合并] {donor_path.name}: 新增 {added} 个码位, 替换 {replaced} 个码位")

    merger.finalize()
    glyph_count_after = len(merger.order)
    print(f"[字形数] {glyph_count_before} -> {glyph_count_after}")

    family_name = args.family if args.family is not None else config.get("family_name", "")
    style_name = config.get("style_name", "Regular")
    output_name = args.output_name or config.get("output_name") or "Merged-Regular"
    formats = [fmt.lower() for fmt in (config.get("formats") or ["ttf", "woff2"])]
    if "ttf" not in formats:
        formats.insert(0, "ttf")

    rename_font(base, family_name, style_name)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ttf_path = out_dir / f"{output_name}.ttf"
    base.save(str(ttf_path))
    print(f"[输出] {ttf_path} ({ttf_path.stat().st_size / 1024 / 1024:.2f} MB)")

    if "woff2" in formats:
        woff2_path = out_dir / f"{output_name}.woff2"
        base.flavor = "woff2"
        base.save(str(woff2_path))
        print(f"[输出] {woff2_path} ({woff2_path.stat().st_size / 1024 / 1024:.2f} MB)")
    if "woff" in formats:
        woff_path = out_dir / f"{output_name}.woff"
        base.flavor = "woff"
        base.save(str(woff_path))
        print(f"[输出] {woff_path} ({woff_path.stat().st_size / 1024 / 1024:.2f} MB)")

    print("[完成] 字体合并成功。")


if __name__ == "__main__":
    sys.exit(main())
