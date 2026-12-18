"""复制时间线片段的指定属性。只处理内存中的字典。"""

from copy import deepcopy
import re
from sys import float_info

from .presets import handles


_GROUPS = {
    "video": ("transform", "opacity", "color", "sound"),
    "audio": ("sound",),
    "text": ("transform", "opacity", "text"),
}
_NAMES = {"transform": "变换", "opacity": "不透明度", "color": "调色",
          "sound": "声音", "text": "文字样式"}
_ANIMATED = {"transform": ("x", "y", "scale", "rotation"),
             "opacity": ("opacity",), "sound": ("volume",)}
_CURVES = ("linear", "in", "out", "in_out", "power_up", "power_down")

# 和剪辑页读入片段时一致。可省略的字段不补值，来源缺省时删除目标上的旧值。
_DEFAULTS = {
    "transform": {"x": 0, "y": 0, "scale": 1, "rotation": 0},
    "opacity": {"opacity": 1},
    "color": {},
    "sound": {"volume": 1, "fade_in": 0, "fade_out": 0},
    "text": {"size": 8, "font": "", "color": "#ffffff", "bold": False,
             "italic": False, "align": "center", "stroke_color": "#000000",
             "stroke_width": 0, "bg_color": "#000000", "bg_alpha": 0,
             "shadow": 0, "line_width": 0.82},
}
_RANGES = {
    "x": (-50, 50), "y": (-50, 50), "rotation": (-36000, 36000),
    "scale": (0.01, 20), "opacity": (0, 1), "volume": (0, 4),
    "brightness": (-1, 1), "contrast": (-1, 1), "saturation": (-1, 1),
    "size": (1, 200), "stroke_width": (0, 1), "bg_alpha": (0, 1),
    "shadow": (0, 1), "line_width": (0.1, 1),
    "letter_spacing": (-0.2, 2), "line_spacing": (-0.5, 3), "shadow_angle": (-360, 360), "bg_radius": (0, 0.5),
    "shadow_distance": (0, 1), "shadow_blur": (0, 1),
}


def _ramp_fields(prefix):
    return (prefix + "_in", prefix + "_in_from", prefix + "_in_curve", prefix + "_in_part",
            prefix + "_out", prefix + "_out_to", prefix + "_out_curve", prefix + "_out_part")


_FIELDS = {
    "transform": tuple(_DEFAULTS["transform"]),
    "opacity": ("opacity",) + _ramp_fields("alpha"),
    "color": ("brightness", "contrast", "saturation"),
    "sound": ("volume",) + _ramp_fields("fade"),
    "text": tuple(_DEFAULTS["text"]) + ("underline", "vertical", "letter_spacing", "line_spacing", "shadow_color",
                                       "shadow_angle", "shadow_distance", "shadow_blur", "bg_radius"),   # 文字新属性：没写就是默认，不补值
}


def _number(name, value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{name} 必须是 {low} 到 {high} 之间的数。")


def _check(name, value):
    if name in _RANGES:
        _number(name, value, *_RANGES[name])
    elif name in ("bold", "italic", "underline", "vertical"):
        if type(value) is not bool:
            raise ValueError(f"{name} 必须是布尔值。")
    elif name == "font":
        if not isinstance(value, str):
            raise ValueError("字体名必须是字符串。")
    elif name in ("color", "stroke_color", "bg_color", "shadow_color"):
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError(f"{name} 必须是形如 #ffffff 的颜色。")
    elif name == "align":
        if value not in ("left", "center", "right"):
            raise ValueError("文字只能左对齐、居中或右对齐。")
    elif name.endswith("_curve"):
        if value not in _CURVES:
            raise ValueError(f"{name} 的曲线名无效。")
    elif name.endswith(("_from", "_to", "_part")):
        _number(name, value, 0, 1)
        if name.endswith("_in_part") and value == 1:
            raise ValueError(f"{name} 必须小于 1。")
        if name.endswith("_out_part") and value == 0:
            raise ValueError(f"{name} 必须大于 0。")
    else:
        _number(name, value, 0, 600)


def _check_clip(kind, clip, groups, side):
    if not isinstance(kind, str) or kind not in _GROUPS or not isinstance(clip, dict):
        raise ValueError(f"{side}必须是画面、音频或文字片段的字典。")
    for group in groups:
        if group not in _GROUPS[kind]:
            raise ValueError(f"{side}不支持复制{_NAMES[group]}。")
    if "sound" in groups and (clip.get("solid") or clip.get("freeze")):
        raise ValueError(f"{side}是纯色或定格片段，没有声音。")
    duration = clip.get("duration")
    # 剪辑页以微秒取整，取整后不超过一微秒的片段会被丢弃。
    if (type(duration) not in (int, float) or not 0 < duration <= float_info.max / 1e6
            or round(duration, 6) <= 1e-6):
        raise ValueError(f"{side}时长无效。")
    keys = clip.get("keys", {})
    if not isinstance(keys, dict):
        raise ValueError(f"{side}的关键帧必须按属性写成字典。")
    allowed = {p for group in _GROUPS[kind] for p in _ANIMATED.get(group, ())}
    if not keys.keys() <= allowed:
        raise ValueError(f"{side}含有不支持打关键帧的属性。")


def _scale_points(prop, points, duration, new_duration):
    if not isinstance(points, list) or not points:
        raise ValueError(f"{prop} 的关键帧必须是非空列表。")
    result = []
    for i, row in enumerate(points, 1):
        label = f"{prop} 的第 {i} 个关键帧"
        if not isinstance(row, list) or len(row) not in (2, 3, 5):
            raise ValueError(f"{label}必须有两项、三项或五项。")
        t, value = row[:2]
        _number(label + "时间", t, 0, duration)
        _number(label + "的值", value, *_RANGES[prop])
        if len(row) > 2 and (i == len(points) or (row[2] not in _CURVES and not handles(row[2]))):
            raise ValueError(f"{label}的曲线无效，最后一个关键帧不能带曲线。")
        if len(row) == 5:
            _number(label + "的曲线起点", row[3], 0, 1)
            _number(label + "的曲线终点", row[4], 0, 1)
            if row[3] >= row[4]:
                raise ValueError(f"{label}的曲线起点必须小于终点。")
        # 先除后乘，避免两个长片段的秒数相乘时溢出。
        scaled = t if duration == new_duration else t / duration * new_duration
        at = new_duration if t == duration else min(round(scaled, 6), new_duration)
        if result and round(at, 6) <= round(result[-1][0], 6):
            raise ValueError(f"{label}时间没有递增，或缩放后与前一个关键帧重合。")
        result.append([at, *row[1:]])
    return result


def paste(source_kind, source, target_kind, target, groups):
    """返回目标片段的独立副本。关键帧按时长缩放，渐变保留秒数和曲线区间。"""
    if not isinstance(groups, list) or not groups:
        raise ValueError("请选择至少一组属性，组名要放在列表里。")
    for group in groups:
        if not isinstance(group, str) or group not in _FIELDS:
            raise ValueError("属性组名无效，可选变换、不透明度、调色、声音或文字样式。")
    groups = tuple(dict.fromkeys(groups))
    _check_clip(source_kind, source, groups, "来源片段")
    _check_clip(target_kind, target, groups, "目标片段")
    out = deepcopy(target)
    src = source.get("keys", {})
    dst = dict(out.get("keys", {}))
    for group in groups:
        for name in _FIELDS[group]:
            if name in source:
                _check(name, source[name])
                out[name] = source[name]
            elif name == "y" and source_kind == "text":
                out[name] = -0.8
            elif name in _DEFAULTS[group]:
                out[name] = _DEFAULTS[group][name]
            else:
                out.pop(name, None)
        for prop in _ANIMATED.get(group, ()):
            dst.pop(prop, None)
            if prop in src:
                dst[prop] = _scale_points(prop, src[prop], source["duration"], target["duration"])
    if dst:
        out["keys"] = dst
    elif any(group in _ANIMATED for group in groups):
        out.pop("keys", None)
    return out
