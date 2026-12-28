// 小薇 3D 播放器：照一份场景说明（JSON）搭 Three.js 场景，给哪个时间就画哪一帧。
// 只用页面上的 window.THREE（three@0.170.0 包成的普通脚本）和要模型时的 window.THREE_LOADERS.GLTFLoader。
// 不用时钟、不用随机数（要散点时用固定种子），同一个时间永远画出同一张图，渲染时一帧一帧地寻。
(function () {
  'use strict';
  if (window.Viola3D) return;
  const T = window.THREE;
  const D2R = Math.PI / 180;

  // ---------- 小工具 ----------
  const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
  const EASE = {
    linear: (x) => x,
    in: (x) => x * x * x,
    out: (x) => 1 - Math.pow(1 - x, 3),
    inout: (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2),
    back: (x) => { const c1 = 1.70158, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); },
    smooth: (x) => x * x * (3 - 2 * x),
  };
  const ease = (name, x) => (EASE[name] || EASE.inout)(clamp(x, 0, 1));
  const lerp = (a, b, k) => a + (b - a) * k;
  const lerpArr = (a, b, k) => a.map((v, i) => lerp(v, b[i], k));
  const col = (c, d) => new T.Color(typeof c === 'string' && c ? c : d || '#cccccc');

  // 关键帧：keys 按 t 排好，每帧可以只写一部分字段；每个字段单独找前后两帧插值，ease 用后一帧写的
  function track(keys, field) {
    if (field === 'scale') {
      keys = (keys || []).map(k => typeof k.scale === 'number' ? {...k, scale: [k.scale, k.scale, k.scale]} : k);
    }
    const pts = (keys || []).filter((k) => k[field] !== undefined).sort((a, b) => a.t - b.t);
    return function (t, def) {
      if (!pts.length) return def;
      if (t <= pts[0].t) return pts[0][field];
      const last = pts[pts.length - 1];
      if (t >= last.t) return last[field];
      for (let i = 1; i < pts.length; i++) {
        const b = pts[i];
        if (t <= b.t) {
          const a = pts[i - 1];
          const k = ease(b.ease || 'inout', (t - a.t) / Math.max(1e-6, b.t - a.t));
          return Array.isArray(a[field]) ? lerpArr(a[field], b[field], k) : lerp(a[field], b[field], k);
        }
      }
      return last[field];
    };
  }

  // 固定种子的随机数（散点、星空用），同一个种子永远同一串
  function rng(seed) {
    let s = (seed >>> 0) || 1;
    return () => { s ^= s << 13; s ^= s >>> 17; s ^= s << 5; return ((s >>> 0) % 100000) / 100000; };
  }

  // ---------- 环境光照：自己搭一个小摄影棚当反射环境，金属和塑料才有高光 ----------
  function studioEnv(renderer, tint) {
    const pm = new T.PMREMGenerator(renderer);
    const room = new T.Scene();
    const box = new T.BoxGeometry(1, 1, 1);
    const wall = new T.MeshBasicMaterial({ color: col(tint, '#3a3f47'), side: T.BackSide });
    const shell = new T.Mesh(box, wall);
    shell.scale.set(20, 12, 20);
    room.add(shell);
    const panels = [
      [[0, 5.5, 0], [8, 0.2, 8], 6],
      [[-9.5, 2, 0], [0.2, 5, 9], 3],
      [[9.5, 1.5, 2], [0.2, 4, 6], 2.2],
      [[0, 2, -9.5], [10, 4, 0.2], 1.4],
    ];
    for (const [p, s, k] of panels) {
      const m = new T.Mesh(box, new T.MeshBasicMaterial({ color: new T.Color(k, k, k) }));
      m.position.set(p[0], p[1], p[2]);
      m.scale.set(s[0], s[1], s[2]);
      room.add(m);
    }
    const tex = pm.fromScene(room, 0.04).texture;
    pm.dispose();
    return tex;
  }

  const LOOKS = {
    // 背景、地面、环境底色、主光、补光、轮廓光
    studio: { bg: '#e9ebee', floor: '#dfe2e6', env: '#4a4f57', key: ['#ffffff', 2.4], fill: ['#dfe8ff', '#8a8f99', 0.9], rim: ['#ffffff', 1.2], fog: true },
    dark: { bg: '#0e1116', floor: '#14181f', env: '#1d222b', key: ['#ffffff', 2.2], fill: ['#9fb4d8', '#1a1d24', 0.6], rim: ['#7fb2ff', 2.2], fog: true },
    warm: { bg: '#f3e6d6', floor: '#ead8c2', env: '#5a4a3c', key: ['#fff1de', 2.6], fill: ['#ffe0c0', '#7a6656', 0.9], rim: ['#ffd7a8', 1.4], fog: true },
    night: { bg: '#05070d', floor: '#0a0d14', env: '#10141d', key: ['#b8c8ff', 1.4], fill: ['#4060a0', '#05070d', 0.5], rim: ['#ff4fa3', 2.6], fog: true },
  };

  // ---------- 文字：用 canvas 画成贴图，中文跟着页面字体走 ----------
  function textCanvas(text, o) {
    const px = o.px || 160, gap = (o.gap || 0) * px;
    const font = `${o.weight || 800} ${px}px ${o.family}`;
    const c = document.createElement('canvas');
    const g = c.getContext('2d');
    g.font = font;
    g.letterSpacing = gap + 'px';
    const lines = String(text).split('\n');
    const w = Math.ceil(Math.max(...lines.map((l) => g.measureText(l).width))) + px * 0.4;
    const lh = px * 1.25;
    c.width = Math.max(4, w);
    c.height = Math.ceil(lh * lines.length + px * 0.3);
    g.font = font;
    g.letterSpacing = gap + 'px';
    g.textAlign = 'center';
    g.textBaseline = 'middle';
    g.fillStyle = o.color || '#ffffff';
    lines.forEach((l, i) => g.fillText(l, c.width / 2 + gap / 2, px * 0.15 + lh * (i + 0.5)));
    return c;
  }

  // 沿字形透明度等值线挤出侧壁。每个小格的交点也供邻格使用，字孔同样封边。
  function glyphWalls(canvas, h, depth) {
    const { width: w, height: rows } = canvas;
    const pixels = canvas.getContext('2d').getImageData(0, 0, w, rows).data;
    const positions = [], normals = [];
    const unit = h / rows;
    // 朝外的方向取附近一小片透明度的坡向：小格自己的朝向是一阶一阶的，金属侧面会映出一道道横条。
    function outward(px, py) {
      let gx = 0, gy = 0;
      const cx = Math.round(px), cy = Math.round(py);
      for (let y = Math.max(0, cy - 6); y <= Math.min(rows - 1, cy + 6); y++) {
        for (let x = Math.max(0, cx - 6); x <= Math.min(w - 1, cx + 6); x++) {
          const k = pixels[(y * w + x) * 4 + 3] * Math.exp(-((x - px) ** 2 + (y - py) ** 2) / 10);
          gx += (x - px) * k;
          gy += (y - py) * k;
        }
      }
      const n = Math.hypot(gx, gy) || 1;
      return [-gx / n, gy / n];
    }
    function wall(a, b) {
      let na = outward(...a), nb = outward(...b);
      if ((b[1] - a[1]) * (na[0] + nb[0]) + (b[0] - a[0]) * (na[1] + nb[1]) < 0) [a, b, na, nb] = [b, a, nb, na];   // 正面一律朝外
      const x = (a[0] + 0.5 - w / 2) * unit, y = (rows / 2 - a[1] - 0.5) * unit;
      const u = (b[0] + 0.5 - w / 2) * unit, v = (rows / 2 - b[1] - 0.5) * unit;
      positions.push(x,y,0, u,v,0, x,y,-depth, u,v,0, u,v,-depth, x,y,-depth);
      normals.push(...na,0, ...nb,0, ...na,0, ...nb,0, ...nb,0, ...na,0);
    }
    for (let y = 0; y < rows - 1; y++) {
      for (let x = 0, i = y * w * 4 + 3; x < w - 1; x++, i += 4) {
        const a = pixels[i] - 89.25, b = pixels[i + 4] - 89.25;
        const c = pixels[i + w * 4] - 89.25, d = pixels[i + w * 4 + 4] - 89.25;
        if (a*b > 0 && a*c > 0 && a*d > 0) continue;
        const pts = [];
        if (a*b < 0) pts.push([x + a/(a-b), y]);
        if (b*d < 0) pts.push([x+1, y + b/(b-d)]);
        if (c*d < 0) pts.push([x + c/(c-d), y+1]);
        if (a*c < 0) pts.push([x, y + a/(a-c)]);
        if (pts.length === 4) {
          if (a > 0) pts.push(pts.shift());
          wall(pts[2], pts[3]);
        }
        wall(pts[0], pts[1]);
      }
    }
    const geo = new T.BufferGeometry();
    geo.setAttribute('position', new T.Float32BufferAttribute(positions, 3));
    geo.setAttribute('normal', new T.Float32BufferAttribute(normals, 3));
    return geo;
  }

  // 字面四周一圈倒角：把字形虚化，虚化后的坡度当成朝向。转到正面以后，厚度靠这一圈亮边暗边看出来。
  function bevelMap(canvas, soft) {
    const { width: w, height: h } = canvas;
    const c = document.createElement('canvas');
    c.width = w;
    c.height = h;
    const g = c.getContext('2d');
    g.filter = `blur(${soft}px)`;
    g.drawImage(canvas, 0, 0);
    const image = g.getImageData(0, 0, w, h), from = image.data;
    const alpha = new Float32Array(w * h);
    for (let i = 0; i < alpha.length; i++) alpha[i] = from[i * 4 + 3] / 255;
    for (let y = 0, i = 0; y < h; y++) {
      for (let x = 0; x < w; x++, i++) {
        const nx = (alpha[i - Math.min(x, 2)] - alpha[i + Math.min(w - 1 - x, 2)]) * soft * 0.8;   // 隔两个像素比：挨着比时 8 位的台阶会起皱
        const ny = (alpha[i + Math.min(h - 1 - y, 2) * w] - alpha[i - Math.min(y, 2) * w]) * soft * 0.8;
        const n = Math.hypot(nx, ny, 1);
        from[i * 4] = 127.5 + 127.5 * nx / n;
        from[i * 4 + 1] = 127.5 + 127.5 * ny / n;
        from[i * 4 + 2] = 127.5 + 127.5 / n;
        from[i * 4 + 3] = 255;
      }
    }
    g.filter = 'none';
    g.putImageData(image, 0, 0);
    const map = new T.CanvasTexture(c);
    map.anisotropy = 4;
    return map;
  }

  // 只在正面的材质上加一道柔光，沿贴图坐标移动，沿用字形的透明度和深度测试。
  // chrome：再压上亮面金属映出来的天、地平线和地面。上半越往上越暗，到地平线最亮，过线一下变暗；倒角朝灯的一边亮、背灯的一边暗。
  // gain：浅色字收着点压，不然一片全白，看不出写的是什么颜色。
  function addShine(material, progress, aspect, chrome, gain) {
    material.onBeforeCompile = (shader) => {
      shader.uniforms.sweepTime = progress;
      shader.uniforms.sweepTilt = { value: Math.min(0.4, 0.32 / aspect) };
      shader.fragmentShader = 'uniform float sweepTime, sweepTilt;\n' + shader.fragmentShader.replace(
        '#include <emissivemap_fragment>',
        `#include <emissivemap_fragment>
         float dist = vMapUv.x - (vMapUv.y - 0.5) * sweepTilt - mix(-0.32, 1.32, sweepTime);
         totalEmissiveRadiance += vec3(1.0, 0.96, 0.86) *
           ${chrome ? '1.3 * exp(-dist*dist*900.0)' : '(2.4 * exp(-dist*dist*540.0) + 0.55 * exp(-dist*dist*70.0))'};` + (chrome ? `
         vec3 flat_ = normalize(vNormal) * faceDirection;
         vec2 tilt = (normal - flat_).xy;
         float up = (vMapUv.y - 0.21) / 0.58 + (vMapUv.x - 0.5) * 0.16 + (1.0 - abs(flat_.z)) * 0.5;
         float sky = mix(1.05, 0.26, smoothstep(0.50, 0.94, up)), ground = mix(0.44, 0.07, smoothstep(0.02, 0.47, up));
         float lit = dot(tilt, vec2(-0.6, 0.8));
         float bands = mix(ground, sky, smoothstep(0.475, 0.505, up));
         bands = bands * (1.0 - 0.85 * smoothstep(0.12, 0.5, -lit)) + 1.5 * smoothstep(0.12, 0.55, lit);
         totalEmissiveRadiance += diffuseColor.rgb * vec3(0.96, 0.98, 1.0) * bands * ${gain.toFixed(3)};` : ''));
    };
  }

  function textMesh(o, family, aspect, progress) {
    const h = (o.size && (o.size.length > 1 ? o.size[1] : o.size[0])) || 0.6;
    const px = o.chrome ? 320 : 160;
    const front = textCanvas(o.text || '', { family, px, gap: o.gap, color: o.color || '#ffffff', weight: o.weight });
    const w = h * front.width / front.height;
    const g = new T.Group();
    const geo = new T.PlaneGeometry(w, h);
    const depth = o.depth === undefined ? 0.12 : Number(o.depth);
    if (o.fitTurn) {
      // fitTurn 是镜头离字多远，垂直视角 34°。按旋转包围球在水平视野内留白，竖屏也按实测字宽缩放。
      const half = Math.atan(0.86 * aspect * Math.tan(17 * D2R));
      const scale = Math.min(1, o.fitTurn * Math.sin(half) / Math.hypot(w / 2, depth),
                             1.35 / (h / 2 + 0.11 * w / 2));
      g.scale.setScalar(scale);
    }
    if (depth > 0) {
      const side = o.side || '#2a2f38';
      const walls = new T.Mesh(glyphWalls(front, h, depth), new T.MeshStandardMaterial({
        color: side, transparent: true, roughness: o.chrome ? 0.28 : 0.55, metalness: o.chrome ? 0.7 : 0, side: T.DoubleSide }));
      walls.castShadow = true;
      g.add(walls);
      const tb = new T.CanvasTexture(textCanvas(o.text || '', { family, px, gap: o.gap, color: side, weight: o.weight }));
      tb.colorSpace = T.SRGBColorSpace;
      const back = new T.Mesh(geo, new T.MeshStandardMaterial({
        map: tb, transparent: true, alphaTest: 0.35, roughness: 0.6, side: T.DoubleSide }));
      back.position.z = -depth;
      back.castShadow = true;
      g.add(back);
    }
    const tf = new T.CanvasTexture(front);
    tf.colorSpace = T.SRGBColorSpace;
    tf.anisotropy = 4;
    const mf = new T.Mesh(geo, new T.MeshStandardMaterial({ map: tf, transparent: true, alphaTest: 0.35, roughness: o.rough ?? 0.35, metalness: o.metal ?? 0, emissive: o.glow ? col(o.glow) : col(o.color || '#ffffff').multiplyScalar(o.chrome ? 0.06 : o.shine ? 0.28 : 0.45), side: T.DoubleSide }));
    if (o.chrome) mf.material.normalMap = bevelMap(front, px * 0.02);
    const c = col(o.color || '#ffffff'), gain = o.chrome ? clamp(0.55 / (0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b), 0.55, 1) : 1;
    if (o.chrome) mf.material.envMapIntensity = gain;
    if (o.shine) addShine(mf.material, progress, w / h, o.chrome, gain);
    mf.castShadow = true;
    g.add(mf);
    g.userData.fades = true;
    return g;
  }

  // 圆角方块：圆角矩形往外挤出，带倒角。倒角会往四周再长 b，截面先缩进 b，整块正好 w×h×d（面上贴的字才不会陷进去）
  function roundBox(w, h, d, r) {
    r = Math.min(r, w / 2 - 1e-3, h / 2 - 1e-3, d / 2 - 1e-3);
    const b = r * 0.98, q = Math.max(r - b, 1e-4);
    const s = new T.Shape();
    const x = -w / 2 + b + q, y = -h / 2 + b + q, ww = w - 2 * (b + q), hh = h - 2 * (b + q);
    s.moveTo(x, y - q);
    s.lineTo(x + ww, y - q); s.quadraticCurveTo(x + ww + q, y - q, x + ww + q, y);
    s.lineTo(x + ww + q, y + hh); s.quadraticCurveTo(x + ww + q, y + hh + q, x + ww, y + hh + q);
    s.lineTo(x, y + hh + q); s.quadraticCurveTo(x - q, y + hh + q, x - q, y + hh);
    s.lineTo(x - q, y); s.quadraticCurveTo(x - q, y - q, x, y - q);
    const geo = new T.ExtrudeGeometry(s, { depth: Math.max(1e-3, d - 2 * r), bevelEnabled: true, bevelThickness: r, bevelSize: b, bevelSegments: 4, curveSegments: 6 });
    geo.translate(0, 0, -(d - 2 * r) / 2);
    geo.computeVertexNormals();
    return geo;
  }

  function material(o) {
    return new T.MeshStandardMaterial({
      color: col(o.color, '#d9dde3'),
      metalness: o.metal === undefined ? 0.1 : clamp(Number(o.metal), 0, 1),
      roughness: o.rough === undefined ? 0.45 : clamp(Number(o.rough), 0, 1),
      emissive: col(o.glow || '#000000'),
      emissiveIntensity: o.glow ? 1.2 : 1,
      transparent: true,
      opacity: 1,
    });
  }

  function shapeMesh(o) {
    const s = o.size || [1, 1, 1];
    const [a, b, c] = [s[0] || 1, s[1] === undefined ? s[0] || 1 : s[1], s[2] === undefined ? s[0] || 1 : s[2]];
    let geo;
    switch (o.shape) {
      case 'box': geo = o.round ? roundBox(a, b, c, Number(o.round)) : new T.BoxGeometry(a, b, c); break;
      case 'sphere': geo = new T.SphereGeometry(a / 2, 64, 40); break;
      case 'cylinder': geo = new T.CylinderGeometry(a / 2, a / 2, b, 64); break;
      case 'cone': geo = new T.ConeGeometry(a / 2, b, 64); break;
      case 'torus': geo = new T.TorusGeometry(a / 2, (c || a * 0.15) / 2, 32, 96); break;
      case 'ring': geo = new T.RingGeometry(a / 2 - (c || 0.05), a / 2, 96); break;
      case 'capsule': geo = new T.CapsuleGeometry(a / 2, Math.max(0.01, b - a), 12, 32); break;
      case 'plane': geo = new T.PlaneGeometry(a, b); break;
      default: geo = new T.BoxGeometry(a, b, c);
    }
    const m = new T.Mesh(geo, material(o));
    if (o.shape === 'plane' || o.shape === 'ring') m.material.side = T.DoubleSide;
    m.castShadow = true;
    m.receiveShadow = true;
    return m;
  }

  // 散点（星空、粒子）：固定种子，count 个小球撒在 size 的盒子里
  function dots(o) {
    const n = clamp(Math.round(o.count || 200), 1, 4000);
    const s = o.size || [10, 6, 10];
    const r = rng(o.seed || 7);
    const geo = new T.BufferGeometry();
    const p = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      p[i * 3] = (r() - 0.5) * s[0];
      p[i * 3 + 1] = (r() - 0.5) * s[1];
      p[i * 3 + 2] = (r() - 0.5) * s[2];
    }
    geo.setAttribute('position', new T.BufferAttribute(p, 3));
    const m = new T.Points(geo, new T.PointsMaterial({ color: col(o.color, '#ffffff'), size: o.dot || 0.04, transparent: true, opacity: 1, depthWrite: false }));
    return m;
  }

  // 模型：glb 放进一个组里，按 size 的高（或最长边）缩放，底面中心对准原点
  function modelGroup(o, ready) {
    const g = new T.Group();
    const L = window.THREE_LOADERS;
    function failed() {
      const message = '模型出不来：' + o.file;
      console.error(message);
      return new Error(message);
    }
    if (!L || !L.GLTFLoader) { ready.push(Promise.reject(failed())); return g; }
    const loader = new L.GLTFLoader();
    ready.push(new Promise((res, reject) => {
      loader.load(o.file, (gl) => {
        const m = gl.scene;
        const box = new T.Box3().setFromObject(m);
        const sz = box.getSize(new T.Vector3());
        const want = (o.size && o.size.length) ? o.size : [1];
        const target = want.length >= 2 ? want[1] : want[0];
        const ref = want.length >= 2 ? sz.y : Math.max(sz.x, sz.y, sz.z);
        const k = ref > 1e-6 ? target / ref : 1;
        const c = box.getCenter(new T.Vector3());
        m.position.set(-c.x * k, -box.min.y * k, -c.z * k);
        m.scale.setScalar(k);
        m.traverse((n) => {
          if (n.isMesh) {
            n.castShadow = true; n.receiveShadow = true;
            const ms = Array.isArray(n.material) ? n.material : [n.material];
            ms.forEach((mt) => { if (mt) { mt.transparent = true; if (o.color) mt.color = col(o.color); } });
          }
        });
        g.add(m);
        res();
      }, undefined, () => reject(failed()));
    }));
    return g;
  }

  function setOpacity(obj, a) {
    obj.visible = a > 0.001;
    obj.traverse((n) => {
      const ms = n.material ? (Array.isArray(n.material) ? n.material : [n.material]) : [];
      for (const m of ms) {
        if (m.userData.baseOpacity === undefined) m.userData.baseOpacity = m.opacity;
        m.opacity = m.userData.baseOpacity * a;
      }
    });
  }

  // ---------- 搭场 ----------
  function mount(root, spec) {
    const W = spec.size[0], H = spec.size[1];
    const canvas = root.querySelector('canvas');
    const look = LOOKS[spec.look] || LOOKS.studio;
    const transparent = spec.bg === 'none';
    const renderer = new T.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(1);
    renderer.setSize(W, H, false);
    renderer.outputColorSpace = T.SRGBColorSpace;
    renderer.toneMapping = T.ACESFilmicToneMapping;
    renderer.toneMappingExposure = spec.exposure || 1.0;
    renderer.shadowMap.enabled = spec.shadows !== false;
    renderer.shadowMap.type = spec.stage ? T.VSMShadowMap : T.PCFSoftShadowMap;   // 背景墙上的影子边是虚的

    const scene = new T.Scene();
    const bg = transparent ? null : col(spec.bg || look.bg);
    if (bg) scene.background = bg;
    renderer.setClearColor(bg || new T.Color(0), transparent ? 0 : 1);
    scene.environment = studioEnv(renderer, spec.stage ? '#23262b' : look.env);
    if (bg && look.fog && spec.fog !== false) scene.fog = new T.Fog(bg, 12, 40);

    const hemi = new T.HemisphereLight(col(look.fill[0]), col(look.fill[1]), look.fill[2]);
    scene.add(hemi);
    const key = new T.DirectionalLight(col(look.key[0]), look.key[1]);
    key.position.set(4, 7, 5);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    key.shadow.camera.left = -6; key.shadow.camera.right = 6; key.shadow.camera.top = 6; key.shadow.camera.bottom = -6;
    key.shadow.bias = -0.0004;
    key.shadow.radius = 4;
    scene.add(key);
    const rim = new T.DirectionalLight(col(look.rim[0]), look.rim[1]);
    rim.position.set(-5, 3, -6);
    scene.add(rim);

    let settle = () => {};
    if (spec.stage) {   // 立体标题的背景墙：侧面一盏聚光灯照亮墙和字，影子落在字的另一侧
      hemi.intensity *= 0.45;
      hemi.color.set('#ffffff');   // 灯都用白的：金属侧面照什么色就是什么色，夜那一套的粉色轮廓光会把字染粉
      key.color.set('#ffffff');
      key.intensity *= 0.3;
      rim.color.set('#ffffff');
      rim.intensity = 1.2;
      key.castShadow = false;
      scene.fog = null;
      const wall = new T.Mesh(new T.PlaneGeometry(240, 80), transparent
        ? new T.ShadowMaterial({ opacity: 0.45 })   // 叠在实拍或别的场上：不立墙，只留字的影子，底下的画面照样看得见
        : new T.MeshStandardMaterial({ color: col(spec.stage.wall), roughness: 0.95, metalness: 0, envMapIntensity: 0.35, dithering: true }));
      wall.position.set(0, 1.2, -1.0);
      wall.receiveShadow = true;
      scene.add(wall);
      const lamp = new T.SpotLight('#fff6ea', spec.stage.power, 0, 0.55, 0.95, 0);
      lamp.position.set(...spec.stage.lamp);
      lamp.target.position.set(0.4, 1.0, -1);
      lamp.castShadow = true;
      lamp.shadow.mapSize.set(2048, 2048);
      lamp.shadow.bias = -0.0004;
      lamp.shadow.radius = 9;
      lamp.shadow.blurSamples = 20;
      lamp.shadow.camera.near = 2;
      lamp.shadow.camera.far = 30;
      scene.add(lamp, lamp.target);
      settle = (text) => {   // 字多、竖屏时字会缩小，墙跟着靠近，影子才落在字旁边、不出画
        const k = Math.max(0.35, text.scale.x);
        wall.position.z = -k;
        lamp.shadow.radius = 9 * k;
      };
    }

    if (spec.floor !== false && !transparent) {
      const f = new T.Mesh(new T.CircleGeometry(30, 96), new T.MeshStandardMaterial({ color: col(spec.floorColor || look.floor), roughness: 0.85, metalness: 0 }));
      f.rotation.x = -Math.PI / 2;
      f.receiveShadow = true;
      scene.add(f);
    } else if (spec.floor !== false && transparent) {
      const f = new T.Mesh(new T.PlaneGeometry(30, 30), new T.ShadowMaterial({ opacity: 0.25 }));
      f.rotation.x = -Math.PI / 2;
      f.receiveShadow = true;
      scene.add(f);
    }

    const family = (getComputedStyle(root).fontFamily || 'sans-serif');
    const ready = [];
    // 中文字要等页面字体真的载入再画进贴图，不然画出来是备用字体
    const fontFor = (o) => {
      if (!document.fonts || !document.fonts.load) return Promise.resolve();
      return document.fonts.load(`${o.weight || 800} 100px ${family}`, String(o.text || '')).catch(() => {});
    };
    const progress = { value: 0 };
    const items = [];
    for (const o of spec.objects || []) {
      let obj;
      if (o.shape === 'text') {
        const g = new T.Group();
        ready.push(fontFor(o).then(() => { const text = textMesh(o, family, W / H, progress); settle(text); g.add(text); }));
        obj = g;
      }
      else if (o.shape === 'model') obj = modelGroup(o, ready);
      else if (o.shape === 'dots') obj = dots(o);
      else obj = shapeMesh(o);
      const base = { pos: o.pos || [0, 0, 0], rot: o.rot || [0, 0, 0], scale: o.scale === undefined ? 1 : o.scale, show: 1 };
      const keys = (o.keys || []).slice();
      const tr = { pos: track(keys, 'pos'), rot: track(keys, 'rot'), scale: track(keys, 'scale'), show: track(keys, 'show') };
      const wrap = new T.Group();
      wrap.add(obj);
      // on：挂在前面那个 id 的物体上，跟着它动、跟着它转（字印在方块面上）；pos、rot 按那个物体自己的位置和朝向算
      const parent = o.on ? items.find((x) => x.o.id === o.on) : null;
      (parent ? parent.wrap : scene).add(wrap);
      items.push({ o, wrap, base, tr, face: !!o.face && !parent, parent, alpha: 1 });
    }

    const cam = new T.PerspectiveCamera((spec.camera && spec.camera.fov) || 35, W / H, 0.05, 200);
    const ck = (spec.camera && spec.camera.keys) || [{ t: 0, pos: [0, 1.6, 6], look: [0, 0.6, 0] }];
    const cpos = track(ck, 'pos'), clook = track(ck, 'look'), cfov = track(ck, 'fov');
    const orbit = spec.camera && spec.camera.orbit;
    // shift：把主体在画面里往右（x>0）、往上（y>0）挪，留出写字的地方；按画幅的比例
    const shift = (spec.camera && spec.camera.shift) || null;
    if (shift) cam.setViewOffset(W, H, -shift[0] * W, shift[1] * H, W, H);

    function camAt(t) {
      if (orbit) {
        const k = ease(orbit.ease || 'inout', t / Math.max(1e-6, spec.dur));
        const a = lerp(orbit.from || 0, orbit.to === undefined ? 60 : orbit.to, k) * D2R;
        const r = lerp(orbit.radius || 6, orbit.radiusTo || orbit.radius || 6, k);
        const h = lerp(orbit.height || 1.6, orbit.heightTo === undefined ? orbit.height || 1.6 : orbit.heightTo, k);
        const c = orbit.center || [0, 0.6, 0];
        cam.position.set(c[0] + Math.sin(a) * r, h, c[2] + Math.cos(a) * r);
        cam.lookAt(c[0], c[1], c[2]);
      } else {
        const p = cpos(t, [0, 1.6, 6]);
        const l = clook(t, [0, 0.6, 0]);
        cam.position.set(p[0], p[1], p[2]);
        cam.lookAt(l[0], l[1], l[2]);
      }
      const f = cfov(t, (spec.camera && spec.camera.fov) || 35);
      if (f !== cam.fov) { cam.fov = f; cam.updateProjectionMatrix(); }
    }

    const caps = Array.from(root.querySelectorAll('[data-v3d-cap]')).map((el) => ({
      el, t0: Number(el.dataset.t || 0), t1: Number(el.dataset.t || 0) + Number(el.dataset.dur || spec.dur),
    }));

    let last = null;
    function render(t, force) {
      t = clamp(Number(t) || 0, 0, spec.dur);
      if (t === last && !force) return;
      last = t;
      progress.value = t / spec.dur;
      camAt(t);
      for (const it of items) {
        const p = it.tr.pos(t, it.base.pos), r = it.tr.rot(t, it.base.rot);
        const s = it.tr.scale(t, it.base.scale), a = it.tr.show(t, it.base.show);
        const sp = it.o.spin || [0, 0, 0];
        it.wrap.position.set(p[0], p[1], p[2]);
        it.wrap.rotation.set((r[0] + sp[0] * t) * D2R, (r[1] + sp[1] * t) * D2R, (r[2] + sp[2] * t) * D2R);
        if (Array.isArray(s)) it.wrap.scale.set(Math.max(1e-4, s[0]), Math.max(1e-4, s[1]), Math.max(1e-4, s[2]));
        else it.wrap.scale.setScalar(Math.max(1e-4, s));
        if (it.face) it.wrap.quaternion.copy(cam.quaternion);
        it.alpha = clamp(a, 0, 1) * (it.parent ? it.parent.alpha : 1);   // 挂着的跟着主体一起淡入淡出
        setOpacity(it.wrap, it.alpha);
      }
      for (const c of caps) {
        const fin = clamp((t - c.t0) / 0.45, 0, 1), fout = clamp((c.t1 - t) / 0.35, 0, 1);
        const a = ease('out', Math.min(fin, fout));
        c.el.style.opacity = String(a);
        c.el.style.transform = `translateY(${((1 - ease('out', fin)) * 24).toFixed(2)}px)`;
      }
      renderer.render(scene, cam);
    }

    // 模型和字读完以后按上一次寻到的时间重画一遍（读完之前画的那张缺东西）
    const done = Promise.all(ready).then(() => render(last === null ? 0 : last, true));
    render(0);
    return { seek: (ms) => render(ms / 1000), render, ready: done };
  }

  window.Viola3D = { mount };
})();
