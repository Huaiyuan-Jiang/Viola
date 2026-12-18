"""导入的模型（kind: "model"）：读项目 白模/模型/ 下的 .obj 和 .glb，只用标准库。
读出来的三角面先转成 Z 朝上（glb 一律、obj 默认按 Y 朝上转，写了 up: "z" 的 obj 不转），再在 polygons 里按 size 拉伸、底面中心对准 pos。
文件超过 20 MB、三角面超过 20 万、压缩过的 glb（Draco、meshopt）、外挂 .bin、读不了或坏了，一律回 None，画的地方画成灰方块。"""
import json
import math
import os
import struct
from pathlib import Path

from . import scene as sc

MAX_BYTES = 20 * 1024 * 1024
MAX_TRIS = 200_000
FOLDER = '白模/模型'
_CACHE = {}


def model_path(work, rel):
    """场景里 file 写的路径：只认 白模/模型/ 下的 .obj、.glb，查绝对路径、..、链接和联接、真实位置出没出这个文件夹。不合规矩回 None。"""
    raw = str(rel or '').replace('\\', '/').strip()
    if not raw.lower().endswith(('.obj', '.glb')) or not raw.startswith(FOLDER + '/'):
        return None
    try:
        p = sc.inside(work, raw, '模型文件')
        root = (Path(work).resolve() / FOLDER).resolve()
    except (sc.Bad, OSError):
        return None
    if root not in p.parents:
        return None
    return p


def load(work, rel, up='y'):
    """回 (三角面列表 [((x,y,z),(x,y,z),(x,y,z)), …]，外框 (lo, hi))，Z 朝上；不行就回 None。按文件和修改时间缓存。"""
    p = model_path(work, rel)
    if p is None:
        return None
    try:
        st = p.stat()
    except OSError:
        return None
    if st.st_size > MAX_BYTES or st.st_size == 0:
        return None
    key = (str(p), st.st_mtime_ns, st.st_size, up)
    if key in _CACHE:
        return _CACHE[key]
    try:
        data = p.read_bytes()
        tris = _glb(data) if p.suffix.lower() == '.glb' else obj_tris(data, up)
    except (ValueError, KeyError, IndexError, TypeError, struct.error, OverflowError, UnicodeDecodeError, RecursionError, MemoryError):
        tris = None
    out = None
    if tris:
        pts = [v for t in tris for v in t]
        xs, ys, zs = zip(*pts)
        out = (tris, ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))))
    if len(_CACHE) > 8:
        _CACHE.clear()
    _CACHE[key] = out
    return out


def y_up(v):
    """Y 朝上的坐标换成 Z 朝上（和 Blender 导入 glTF 一样）：(x, y, z) → (x, -z, y)。模型原来朝 +Z 的正面换过来朝 -Y，对着默认镜头。"""
    return (v[0], -v[2], v[1])


def _obj(data):
    text = data.decode('utf-8', 'replace')
    verts, tris = [], []
    for line in text.splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == 'v' and len(parts) >= 4:
            v = (float(parts[1]), float(parts[2]), float(parts[3]))
            if not all(math.isfinite(x) for x in v):
                raise ValueError('坏顶点')
            verts.append(v)
        elif parts[0] == 'f' and len(parts) >= 4:
            idx = []
            for tok in parts[1:]:
                i = int(tok.split('/')[0])
                i = i - 1 if i > 0 else len(verts) + i
                if not 0 <= i < len(verts):
                    raise ValueError('面指到了不存在的顶点')
                idx.append(i)
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
                if len(tris) > MAX_TRIS:
                    return None
    return [tuple(verts[i] for i in t) for t in tris]


def obj_tris(data, up='y'):
    tris = _obj(data)
    if tris is None or up == 'z':
        return tris
    return [tuple(y_up(v) for v in t) for t in tris]


_COMP = {5120: ('b', 1), 5121: ('B', 1), 5122: ('h', 2), 5123: ('H', 2), 5125: ('I', 4), 5126: ('f', 4)}
_NUM = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}


def _glb(data):
    if len(data) < 20 or data[:4] != b'glTF':
        raise ValueError('不是 glb')
    _, length = struct.unpack_from('<II', data, 4)
    pos, js, binary = 12, None, b''
    while pos + 8 <= min(length, len(data)):
        clen, ctype = struct.unpack_from('<II', data, pos)
        chunk = data[pos + 8:pos + 8 + clen]
        if ctype == 0x4E4F534A:
            js = json.loads(chunk.decode('utf-8'))
        elif ctype == 0x004E4942:
            binary = chunk
        pos += 8 + clen + ((4 - clen % 4) % 4)
    if not isinstance(js, dict):
        raise ValueError('没有 JSON 块')
    if set(js.get('extensionsRequired') or []) & {'KHR_draco_mesh_compression', 'EXT_meshopt_compression', 'KHR_meshopt_compression'}:
        return None
    buffers = js.get('buffers') or []
    if any(isinstance(b, dict) and b.get('uri') for b in buffers):
        return None   # 外挂的 .bin 不读（只读项目里这一个文件）
    views, accs = js.get('bufferViews') or [], js.get('accessors') or []

    def pick(seq, i):
        """按文件里写的编号取一项：负数和超出的都当坏文件，不让 Python 从尾巴倒着取。"""
        i = int(i)
        if not 0 <= i < len(seq):
            raise ValueError('编号越界')
        return seq[i]

    def read(ai):
        a = pick(accs, ai)
        if a.get('sparse'):
            raise ValueError('稀疏访问器')
        fmt, size = _COMP[a['componentType']]
        n = _NUM[a['type']]
        count = int(a['count'])
        if not 0 <= count <= MAX_TRIS * 3:   # 先卡个数，不先造几百万个元组再嫌面多
            raise OverflowError('面太多')
        if count == 0:
            return []
        v = pick(views, a['bufferView'])
        v_off, v_len = int(v.get('byteOffset') or 0), int(v['byteLength'])
        a_off = int(a.get('byteOffset') or 0)
        stride = int(v.get('byteStride') or size * n)
        if min(v_off, v_len, a_off) < 0 or stride < size * n:
            raise ValueError('越界')
        start = v_off + a_off
        end = start + stride * (count - 1) + size * n
        if end > len(binary) or end > v_off + v_len:
            raise ValueError('越界')
        out = []
        for i in range(count):
            out.append(struct.unpack_from('<' + fmt * n, binary, start + i * stride))
        return out
    tris = []

    def mat_of(node):
        if 'matrix' in node:
            m = [float(x) for x in node['matrix']]
            return [[m[c * 4 + r] for c in range(4)] for r in range(4)]   # glTF 是按列存的
        tx, ty, tz = [float(x) for x in node.get('translation', (0, 0, 0))]
        qx, qy, qz, qw = [float(x) for x in node.get('rotation', (0, 0, 0, 1))]
        sx, sy, sz = [float(x) for x in node.get('scale', (1, 1, 1))]
        r = [[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
             [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
             [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]]
        return [[r[0][0] * sx, r[0][1] * sy, r[0][2] * sz, tx], [r[1][0] * sx, r[1][1] * sy, r[1][2] * sz, ty],
                [r[2][0] * sx, r[2][1] * sy, r[2][2] * sz, tz], [0, 0, 0, 1]]

    def mul4(a, b):
        return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]

    def apply(m, v):
        return tuple(m[i][0] * v[0] + m[i][1] * v[1] + m[i][2] * v[2] + m[i][3] for i in range(3))
    nodes, meshes = js.get('nodes') or [], js.get('meshes') or []
    scenes = js.get('scenes') or []
    roots = (pick(scenes, js.get('scene', 0)).get('nodes') if scenes else None) or [i for i in range(len(nodes))]
    seen = set()

    def walk(ni, parent, depth):
        if ni in seen or depth > 64:
            return
        seen.add(ni)
        node = pick(nodes, ni)
        m = mul4(parent, mat_of(node))
        if 'mesh' in node:
            for prim in pick(meshes, node['mesh']).get('primitives') or []:
                if int(prim.get('mode', 4)) != 4 or 'POSITION' not in (prim.get('attributes') or {}):
                    continue
                if prim.get('extensions'):
                    raise ValueError('压缩过的网格')
                vs = [apply(m, v) for v in read(prim['attributes']['POSITION'])]
                idx = [i[0] for i in read(prim['indices'])] if 'indices' in prim else list(range(len(vs)))
                for k in range(0, len(idx) - 2, 3):
                    a_, b_, c_ = idx[k], idx[k + 1], idx[k + 2]
                    if min(a_, b_, c_) < 0 or max(a_, b_, c_) >= len(vs):
                        raise ValueError('索引越界')
                    tris.append((y_up(vs[a_]), y_up(vs[b_]), y_up(vs[c_])))
                    if len(tris) > MAX_TRIS:
                        raise OverflowError('面太多')
        for ci in node.get('children') or []:
            walk(int(ci), m, depth + 1)
    ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    for ni in roots:
        walk(int(ni), ident, 0)
    if any(not all(math.isfinite(c) for v in t for c in v) for t in tris):
        raise ValueError('坏坐标')
    return tris
