#!/usr/bin/env python3
"""字体结合脚本。

两种模式：
1. mode = "static"（默认）：静态 TTF 合并，主字体为基底，从 donor 补充/替换字形。
2. mode = "variable-cjk"：把 TTC/可变字体 donor 中的字形（含变体数据）合并进
   可变字体 base，输出保留 base 可变轴（多字重）的 TTF。
"""

import argparse
import copy
import json
import sys
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable
from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates
from fontTools.ttLib.tables._g_v_a_r import TupleVariation
from fontTools.varLib import iup

FONT_EXTS = {".ttf", ".otf", ".ttc"}

DEFAULT_CONFIG = {
    "mode": "static",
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


def rename_font(font, family_name, style_name):
    """写入新的字体家族名，保持其他 name 记录不变。"""
    family_name = (family_name or "").strip()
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


def save_outputs(font, out_dir, output_name, formats):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    formats = [fmt.lower() for fmt in (formats or ["ttf"])]
    if "ttf" not in formats:
        formats.insert(0, "ttf")
    ttf_path = out_dir / f"{output_name}.ttf"
    font.flavor = None
    font.save(str(ttf_path))
    print(f"[输出] {ttf_path} ({ttf_path.stat().st_size / 1024 / 1024:.2f} MB)")
    for fmt in formats:
        if fmt == "ttf":
            continue
        path = out_dir / f"{output_name}.{fmt}"
        font.flavor = fmt
        font.save(str(path))
        print(f"[输出] {path} ({path.stat().st_size / 1024 / 1024:.2f} MB)")
    font.flavor = None


# ============================================================================
# 静态合并模式
# ============================================================================

def load_static_font(path):
    font = TTFont(str(path))
    if "fvar" in font:
        raise SystemExit(f"[错误] {path.name} 是可变字体，目前静态模式仅支持静态 TTF。")
    if "glyf" not in font:
        raise SystemExit(f"[错误] {path.name} 不是 TrueType (glyf) 字体，目前仅支持 TTF。")
    return font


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


def merge_static(args, config, strategy):
    base_files = list_fonts(args.base_dir)
    donor_files = list_fonts(args.donor_dir)
    donor_files = [p for p in donor_files if p.suffix.lower() != ".ttc"]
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

    base = load_static_font(base_path)
    original_cmap = dict(base.getBestCmap())
    merger = GlyphMerger(base)
    glyph_count_before = len(merger.order)

    donor_configs = config.get("donors") or {}
    assigned_by_donor = set()

    for donor_path in donor_files:
        donor = load_static_font(donor_path)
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
    print(f"[字形数] {glyph_count_before} -> {len(merger.order)}")

    family_name = args.family if args.family is not None else config.get("family_name", "")
    style_name = config.get("style_name", "Regular")
    output_name = args.output_name or config.get("output_name") or "Merged-Regular"
    rename_font(base, family_name, style_name)
    save_outputs(base, args.out_dir, output_name, config.get("formats") or ["ttf", "woff2"])
    print("[完成] 字体合并成功。")


# ============================================================================
# 可变字体 CJK 合并模式
# ============================================================================

def normalize_axis(value, axis):
    if value < axis.defaultValue:
        return (value - axis.defaultValue) / (axis.defaultValue - axis.minValue)
    if value > axis.defaultValue:
        return (value - axis.defaultValue) / (axis.maxValue - axis.defaultValue)
    return 0.0


def apply_avar(font, axis_tag, value):
    if "avar" not in font:
        return value
    segments = font["avar"].segments.get(axis_tag)
    if not segments:
        return value
    keys = sorted(segments.keys())
    if value <= keys[0]:
        return segments[keys[0]]
    if value >= keys[-1]:
        return segments[keys[-1]]
    for i in range(len(keys) - 1):
        left, right = keys[i], keys[i + 1]
        if left <= value <= right:
            if right == left:
                return segments[right]
            t = (value - left) / (right - left)
            return segments[left] + t * (segments[right] - segments[left])
    return value


def get_axis(font, tag):
    for axis in font["fvar"].axes:
        if axis.axisTag == tag:
            return axis
    raise SystemExit(f"[错误] 字体缺少 {tag} 轴")


def axis_value_to_normalized(font, tag, user_value):
    axis = get_axis(font, tag)
    return apply_avar(font, tag, normalize_axis(user_value, axis))


def find_wght_tuple(tuple_variations, target_axes):
    for tv in tuple_variations:
        axes = tv.axes or {}
        if set(axes.keys()) == {"wght"}:
            values = axes["wght"]
            if all(abs(float(a) - float(b)) < 1e-4 for a, b in zip(values, target_axes)):
                return tv
    return None


def expand_tuple_delta(tv, orig_full, ends):
    count = len(orig_full)
    if tv is None or tv.coordinates is None:
        return [(0, 0)] * count
    raw = list(tv.coordinates)
    if len(raw) < count:
        raw = raw + [(0, 0)] * (count - len(raw))
    elif len(raw) > count:
        raw = raw[:count]
    if any(coord is None for coord in raw):
        raw = list(iup.iup_delta(raw, orig_full, ends))
    result = []
    for coord in raw:
        if coord is None:
            result.append((0, 0))
        else:
            result.append((int(round(coord[0])), int(round(coord[1]))))
    return result


def merge_variable_cjk(args, config, strategy):
    base_files = list_fonts(args.base_dir)
    donor_files = list_fonts(args.donor_dir)
    if len(base_files) != 1:
        raise SystemExit(f"[错误] {args.base_dir} 需要且只能有 1 个主字体，当前找到 {len(base_files)} 个。")
    if not donor_files:
        raise SystemExit(f"[错误] {args.donor_dir} 中没有找到补充字体文件。")

    base_path = base_files[0]
    base = TTFont(str(base_path))
    if "fvar" not in base or "glyf" not in base or "gvar" not in base:
        raise SystemExit(f"[错误] {base_path.name} 需要是 glyf 轮廓的可变 TTF。")

    donor_configs = config.get("donors") or {}
    donor_path = donor_files[0]
    donor_cfg = donor_configs.get(donor_path.name) or {}
    font_number = int(donor_cfg.get("font_number", 0))
    ranges = parse_ranges(donor_cfg.get("ranges", []))
    if not ranges:
        raise SystemExit("[错误] variable-cjk 模式需要在 donors 配置中提供 ranges。")

    print(f"[主字体] {base_path.name} (upem={base['head'].unitsPerEm})")
    print(f"[补充字体] {donor_path.name} #{font_number}")
    if donor_path.suffix.lower() == ".ttc":
        donor = TTFont(str(donor_path), fontNumber=font_number)
    else:
        donor = TTFont(str(donor_path))
    if "fvar" not in donor or "glyf" not in donor or "gvar" not in donor:
        raise SystemExit("[错误] donor 需要是 glyf 轮廓的可变字体。")

    scale = base["head"].unitsPerEm / donor["head"].unitsPerEm
    print(f"[缩放] {donor['head'].unitsPerEm} -> {base['head'].unitsPerEm} (x{scale})")

    base_axis = get_axis(base, "wght")
    donor_axis = get_axis(donor, "wght")
    base_avar = base["avar"].segments.get("wght") if "avar" in base else None
    donor_avar = donor["avar"].segments.get("wght") if "avar" in donor else None
    print(f"[主字体 wght 轴] {base_axis.minValue} / {base_axis.defaultValue} / {base_axis.maxValue} avar={'有' if base_avar else '无'}")
    print(f"[补充字体 wght 轴] {donor_axis.minValue} / {donor_axis.defaultValue} / {donor_axis.maxValue} avar={'有' if donor_avar else '无'}")

    def donor_internal_p(user_weight):
        norm = normalize_axis(user_weight, donor_axis)
        if donor_avar:
            keys = sorted(donor_avar.keys())
            if norm <= keys[0]:
                return donor_avar[keys[0]]
            if norm >= keys[-1]:
                return donor_avar[keys[-1]]
            for i in range(len(keys) - 1):
                left, right = keys[i], keys[i + 1]
                if left <= norm <= right:
                    t = 0.0 if right == left else (norm - left) / (right - left)
                    return donor_avar[left] + t * (donor_avar[right] - donor_avar[left])
        return norm

    def base_q(user_weight):
        norm = normalize_axis(user_weight, base_axis)
        if base_avar:
            keys = sorted(base_avar.keys())
            if norm <= keys[0]:
                return base_avar[keys[0]]
            if norm >= keys[-1]:
                return base_avar[keys[-1]]
            for i in range(len(keys) - 1):
                left, right = keys[i], keys[i + 1]
                if left <= norm <= right:
                    t = 0.0 if right == left else (norm - left) / (right - left)
                    return base_avar[left] + t * (base_avar[right] - base_avar[left])
        return norm

    # 关键权重（用户重量）：把 donor 的可变设计空间重映射到 base 的 wght 轴
    default_pf_weight = donor_axis.defaultValue
    # base 默认重量对应的 donor 内部坐标
    base_default_user = base_axis.defaultValue
    if base_axis.minValue <= base_default_user <= base_axis.maxValue and donor_axis.minValue <= base_default_user <= donor_axis.maxValue:
        p0 = donor_internal_p(base_default_user)
    else:
        p0 = donor_internal_p(default_pf_weight)
    print(f"[对齐] base 默认重量 {base_default_user} -> donor 内部坐标 p0={p0:.6f}")

    q100 = base_q(max(100.0, base_axis.minValue))
    q300 = base_q(300.0)
    q800 = base_q(800.0)
    q900 = base_q(min(900.0, base_axis.maxValue))
    p100 = donor_internal_p(100.0)
    p300 = donor_internal_p(300.0)
    p800 = donor_internal_p(800.0)
    p900 = donor_internal_p(900.0)

    tuple_specs = [
        ((-1.0, -1.0, q100), p100),
        ((-1.0, q100, q300), p100),
        ((q100, q300, 0.0), p300),
        ((0.0, q800, q900), p800),
        ((q800, q900, 1.0), p900),
        ((q900, 1.0, 1.0), p900),
    ]
    for axes_triple, p_value in tuple_specs:
        coeff_min = max(-p_value, 0.0) - max(-p0, 0.0)
        coeff_max = max(p_value, 0.0) - max(p0, 0.0)
        print(f"  tuple wght={tuple((round(v, 4) for v in axes_triple))} p={p_value:.4f} "
              f"delta=({coeff_min:.4f})*Dmin + ({coeff_max:.4f})*Dmax")

    base_glyf = base["glyf"]
    base_hmtx = base["hmtx"].metrics
    base_gvar = base["gvar"]
    donor_glyf = donor["glyf"]
    donor_hmtx = donor["hmtx"]
    donor_gvar = donor["gvar"]
    donor_cmap = donor.getBestCmap()

    order = list(base.getGlyphOrder())
    used_names = set(order)
    variations = base_gvar.variations
    base_gvar_glyph_count = len(order)

    target_codepoints = sorted(cp for cp in donor_cmap if in_ranges(cp, ranges))
    print(f"[目标码位] {len(target_codepoints)} 个")

    copied = {}
    added_codepoints = 0
    skipped = 0
    new_names = []

    for cp in target_codepoints:
        src_name = donor_cmap[cp]
        if src_name == ".notdef":
            skipped += 1
            continue
        if src_name in copied:
            add_cmap_mapping(base, cp, copied[src_name])
            added_codepoints += 1
            continue

        base_name = f"uni{cp:04X}" if cp <= 0xFFFF else f"u{cp:X}"
        dst_name = base_name
        suffix = 1
        while dst_name in used_names:
            dst_name = f"{base_name}.{suffix}"
            suffix += 1
        used_names.add(dst_name)
        copied[src_name] = dst_name

        src_glyph = donor_glyf[src_name]
        if src_glyph.isComposite():
            raise SystemExit(f"[错误] 目标字形 {src_name} 是复合字形，当前可变合并脚本尚未支持复合字形。")
        glyph = copy.deepcopy(src_glyph)
        donor_advance = donor_hmtx[src_name][0]
        n_contours = glyph.numberOfContours
        if n_contours > 0:
            glyph.expand(donor_glyf)
            coords = list(glyph.coordinates)
            ends = list(glyph.endPtsOfContours)
        else:
            coords = []
            ends = []

        n_points = len(coords)
        if n_points > 0:
            orig_full = coords + [(0, 0), (donor_advance, 0), (0, 0), (0, 0)]
            tvs = donor_gvar.variations.get(src_name, [])
            tv_left = find_wght_tuple(tvs, (-1.0, -1.0, 0.0))
            tv_right = find_wght_tuple(tvs, (0.0, 1.0, 1.0))
            dmin = expand_tuple_delta(tv_left, orig_full, ends)
            dmax = expand_tuple_delta(tv_right, orig_full, ends)

            base_coeff_min = max(-p0, 0.0)
            base_coeff_max = max(p0, 0.0)
            new_coords = []
            for i in range(n_points):
                x = coords[i][0] + base_coeff_min * dmin[i][0] + base_coeff_max * dmax[i][0]
                y = coords[i][1] + base_coeff_min * dmin[i][1] + base_coeff_max * dmax[i][1]
                new_coords.append((int(round(x * scale)), int(round(y * scale))))
            glyph.coordinates = GlyphCoordinates(new_coords)
            try:
                glyph.recalcBounds(base_glyf)
            except TypeError:
                glyph.recalcBounds()
        else:
            new_coords = []
            dmin = dmax = []

        lsb = getattr(glyph, "xMin", 0) if n_points > 0 else 0
        base_glyf[dst_name] = glyph
        order.append(dst_name)
        new_names.append(dst_name)
        base_hmtx[dst_name] = (int(round(donor_advance * scale)), int(lsb))

        if n_points > 0:
            new_orig_full = new_coords + [(0, 0), (int(round(donor_advance * scale)), 0), (0, 0), (0, 0)]
            new_tvs = []
            for axes_triple, p_value in tuple_specs:
                coeff_min = max(-p_value, 0.0) - max(-p0, 0.0)
                coeff_max = max(p_value, 0.0) - max(p0, 0.0)
                full_deltas = []
                for i in range(n_points):
                    dx = coeff_min * dmin[i][0] + coeff_max * dmax[i][0]
                    dy = coeff_min * dmin[i][1] + coeff_max * dmax[i][1]
                    full_deltas.append((int(round(dx * scale)), int(round(dy * scale))))
                full_deltas.extend([(0, 0)] * 4)
                optimized = list(iup.iup_delta_optimize(full_deltas, new_orig_full, ends, tolerance=0.0))
                tv = TupleVariation(axes={"wght": axes_triple}, coordinates=optimized)
                new_tvs.append(tv)
            variations[dst_name] = new_tvs

        add_cmap_mapping(base, cp, dst_name)
        added_codepoints += 1
        if len(new_names) % 5000 == 0:
            print(f"  已处理 {len(new_names)} 个字形 ...")

    print(f"[合并] 新增/替换码位: {added_codepoints}, 跳过: {skipped}, 新字形: {len(new_names)}")

    # 更新字体全局结构
    base.setGlyphOrder(order)
    base_glyf.glyphOrder = order
    base["maxp"].numGlyphs = len(order)
    if hasattr(base["maxp"], "recalc"):
        try:
            base["maxp"].recalc(base)
        except Exception as exc:
            print(f"[提示] maxp.recalc 失败，忽略: {exc}")
    base["hhea"].numberOfHMetrics = len(order)
    print(f"[字形数] {base_gvar_glyph_count} -> {len(order)}")

    # 扩展 HVAR 映射：新字形无宽度变化（常量宽度）
    hvar = base["HVAR"].table if "HVAR" in base else None
    if hvar is not None and getattr(hvar, "AdvWidthMap", None) is not None:
        mapping = getattr(hvar.AdvWidthMap, "mapping", None)
        if isinstance(mapping, dict):
            for name in new_names:
                mapping[name] = 0xFFFFFFFF
            print(f"[HVAR] 已为 {len(new_names)} 个新字形写入无宽度变化的映射")

    family_name = args.family if args.family is not None else config.get("family_name", "")
    style_name = config.get("style_name", "Regular")
    output_name = args.output_name or config.get("output_name") or "Merged-Variable"
    rename_font(base, family_name, style_name)
    save_outputs(base, args.out_dir, output_name, config.get("formats") or ["ttf"])
    print("[完成] 可变字体合并成功。")


def main():
    parser = argparse.ArgumentParser(description="合并字体：主字体为基底，从补充字体补充/替换字形")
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

    mode = config.get("mode", "static")
    if mode == "variable-cjk":
        merge_variable_cjk(args, config, strategy)
    elif mode == "static":
        merge_static(args, config, strategy)
    else:
        raise SystemExit(f"[错误] 未知 mode: {mode}")


if __name__ == "__main__":
    sys.exit(main())
