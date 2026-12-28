"""Premiere 读的 xmeml。Center 以未缩放素材的宽高为单位，默认锚点在中心。"""
import math
import xml.etree.ElementTree as ET
from fractions import Fraction

from . import curves

MAX_LEVEL = 3.98109  # +12 dB
PIXELS = {'square': 1, 'HD-(1440x1080)': 4/3, 'HD-(960x720)': 4/3,
          'HD-(1280x1080)': 1.5, 'NTSC-601': 10/11, 'PAL-601': 12/11}


def pixels(raw, width):
    if isinstance(raw, str) and raw in PIXELS:
        return raw
    try:
        ratio = float(Fraction(str(raw).replace(':', '/')))
    except (ValueError, ZeroDivisionError, OverflowError):
        return 'square' if raw == 'N/A' else None
    if width == 960 and abs(ratio - 4/3) < .0001:
        return 'HD-(960x720)'
    return next((k for k, r in PIXELS.items() if abs(ratio - r) < .0001), None)


def add(parent, tag, text=None, **attrs):
    e = ET.SubElement(parent, tag, **attrs)
    if text is not None:
        e.text = str(text)
    return e


def effect(item, name, eid, category, kind, media):
    e = add(item, 'effect')
    for k, v in zip(('name', 'effectid', 'effectcategory', 'effecttype', 'mediatype'),
                    (name, eid, category, kind, media)):
        add(e, k, v)
    return e


def parameter(e, key, name, value, frames=(), limits=None):
    p = add(e, 'parameter', authoringApp='PremierePro')
    add(p, 'parameterid', key)
    add(p, 'name', name)
    if limits:
        add(p, 'valuemin', limits[0])
        add(p, 'valuemax', limits[1])

    def put(node, val):
        if isinstance(val, tuple):
            xy = add(node, 'value')
            add(xy, 'horiz', round(val[0], 12))
            add(xy, 'vert', round(val[1], 12))
        else:
            add(node, 'value', f'{val:.5f}' if key == 'level' else round(val, 9))

    if frames:
        for when, val in frames:
            k = add(p, 'keyframe')
            add(k, 'when', when)
            put(k, val)
        add(add(p, 'interpolation'), 'name', 'Linear')
    else:
        put(p, value)


def retime(it, speed, media):
    e = effect(add(it, 'filter'), 'Time Remap', 'timeremap', 'motion', 'motion', media)
    parameter(e, 'speed', 'speed', speed * 100, limits=(-100000, 100000))
    parameter(e, 'variablespeed', 'variablespeed', 0)
    parameter(e, 'reverse', 'reverse', 0)
    parameter(e, 'frameblending', 'frameblending', 0)


def speed_map(it, speed, offset):
    """在转场定完入出点后写 graphdict。when 是片段帧，value 是未变速的素材帧。"""
    effect = it.find("filter/effect[effectid='timeremap']")
    graph = add(effect, 'parameter', authoringApp='PremierePro')
    add(graph, 'parameterid', 'graphdict')
    add(graph, 'name', 'graphdict')
    add(graph, 'value', 0)
    first, last, duration = (int(it.findtext(k)) for k in ('in', 'out', 'duration'))
    points = {0: 'start', duration: 'end', first: 'in', last: 'out'}
    for frame, label in sorted(points.items()):
        key = add(graph, 'keyframe')
        add(key, 'when', frame)
        add(key, 'value', round(offset + frame*speed, 9))
        add(key, 'speedvirtualkf', 'TRUE' if label in ('start', 'end') else 'FALSE')
        add(key, 'speedkf'+label, 'TRUE')


class Animation:
    def __init__(self, c, fps, src_in, length, warn):
        self.c, self.fps, self.origin, self.length = c, fps, src_in, length
        self.duration, self.warn = float(c['duration']), warn
        self.keys = {p: curves.parse_keys(raw, p) for p, raw in (c.get('keys') or {}).items()
                     if raw and p in ('x', 'y', 'rotation', 'scale', 'opacity', 'volume')}

    def at(self, prop, t):
        if prop in self.keys:
            return curves.interp(self.keys[prop], t, prop)
        return float(self.c[prop]) if self.c.get(prop) is not None else int(prop in ('scale', 'volume', 'opacity'))

    def frames(self, props, value, ramp=None):
        # 横纵坐标合成一个参数，保留两轴全部原点。原点按原秒数求值，时间才取整。
        marks, spans = set(), []
        for prop in props:
            keys = self.keys.get(prop, [])
            marks.update(k[0] for k in keys)
            spans.extend((a[0], b[0]) for a, b in zip(keys, keys[1:]) if a[2] != 'linear')
        if ramp:
            for side in ('in', 'out'):
                name = ramp + '_' + side
                d = float(self.c.get(name) or 0)
                if d <= 0:
                    continue
                a, b = (0, min(self.duration, d)) if side == 'in' else (max(0, self.duration-d), self.duration)
                marks.update((a, b))
                if props[0] in self.keys or self.c.get(name + '_curve', 'linear') != 'linear' or (
                        d + float(self.c.get(ramp + ('_out' if side == 'in' else '_in')) or 0) > self.duration):
                    spans.append((a, b))
        times = {}
        for t in sorted(marks):
            f = max(0, min(self.length, round(t * self.fps)))
            if f in times and abs(times[f] - t) > 1e-6:
                self.warn('同一帧内的多个关键帧只保留最后一个')
            times[f] = t
        # 只给弯曲段和相乘的淡变补点。极长的曲线限制补点数，避免生成上百万个 XML 节点。
        for a, b in spans:
            lo, hi = max(0, round(a*self.fps)), min(self.length, round(b*self.fps))
            step = max(1, math.ceil((hi-lo)/2000))
            for f in range(lo+step, hi, step):
                times.setdefault(f, f/self.fps)
        return [(self.origin + f, value(t)) for f, t in sorted(times.items())]

    def level(self, it, audio):
        prop, ramp = ('volume', 'fade') if audio else ('opacity', 'alpha')
        c = self.c
        if prop not in self.keys and self.at(prop, 0) == 1 and not (c.get(ramp+'_in') or c.get(ramp+'_out')):
            return

        def value(t):
            v = self.at(prop, t)
            v *= curves.ramp_in(t, c.get(ramp+'_in', 0), c.get(ramp+'_in_from', 0),
                                c.get(ramp+'_in_curve', 'linear'), c.get(ramp+'_in_part', 0))
            v *= curves.ramp_out(self.duration-t, c.get(ramp+'_out', 0), c.get(ramp+'_out_to', 0),
                                 c.get(ramp+'_out_curve', 'linear'), c.get(ramp+'_out_part', 1))
            if audio and v > MAX_LEVEL:
                self.warn('音量超过 +12 dB 的部分已压到上限')
            return min(MAX_LEVEL, max(0, v)) if audio else 100 * min(1, max(0, v))

        points = self.frames((prop,), value, ramp)
        if audio:
            e = effect(add(it, 'filter'), 'Audio Levels', 'audiolevels', 'audiolevels', 'audiolevels', 'audio')
            parameter(e, 'level', 'Level', value(0), points, (0, MAX_LEVEL))
        else:
            e = effect(add(it, 'filter'), 'Opacity', 'opacity', 'motion', 'motion', 'video')
            parameter(e, 'opacity', 'Opacity', value(0), points, (0, 100))

    def motion(self, it, w, h, info):
        mw, mh = info['w'] * PIXELS[info['par']], info['h']
        fit = min(w/mw, h/mh)
        moved = any(p in self.keys or self.at(p, 0) != default for p, default in
                    (('x', 0), ('y', 0), ('rotation', 0), ('scale', 1)))
        fading = 'opacity' in self.keys or self.at('opacity', 0) != 1 or self.c.get('alpha_in') or self.c.get('alpha_out')
        if not moved and not (fit != 1 and fading):
            return

        def scale(t):
            return self.at('scale', t) * fit * 100

        def center(t):
            return self.at('x', t) * w/(2*mw), -self.at('y', t) * h/(2*mh)

        def rotation(t):
            return self.at('rotation', t)

        e = effect(add(it, 'filter'), 'Basic Motion', 'basic', 'motion', 'motion', 'video')
        points = self.frames(('scale',), scale)
        peak = max((value for _, value in points), default=scale(0))
        if peak > 1000:
            self.warn(f'缩放最高为 {peak:g}%，超过常用上限 1000%，请检查是否被截小')
        parameter(e, 'scale', 'Scale', scale(0), points, (0, max(1000, math.ceil(peak))))
        parameter(e, 'rotation', 'Rotation', rotation(0), self.frames(('rotation',), rotation), (-8640, 8640))
        parameter(e, 'center', 'Center', center(0), self.frames(('x', 'y'), center))
        parameter(e, 'centerOffset', 'Anchor Point', (0, 0))
