// 小薇「图形动画」模板的网页端：用 ThorVG 官方网页版（@thorvg/lottie-player 的 gl 版，WebGL）画 Lottie，给哪个时间就画哪一帧。
// 不用它自己的播放（它按时钟走），渲染时一帧一帧寻：seek(毫秒) 里按帧号叫 TVG.frame、update、render，画完才返回。
// 字体：Lottie 里只写了字体文件的路径（素材/thorvg/…ttf），这里读进来换成 data:font/ttf;base64 再交给 ThorVG（网页里的 ThorVG 只认嵌进去的字体）。
// wasm 由播放器自己从 素材/thorvg/thorvg.wasm 读（本机地址，渲染不联网也读得到）；读之前先确认文件在、WebGL 开得起来，不然播放器会一直等下去。
(function () {
  'use strict';
  if (window.ViolaLottie) return;
  var WASM = '素材/thorvg/thorvg.wasm', LIMIT_MS = 60000;

  function toBase64(buf) {
    var bytes = new Uint8Array(buf), out = '', step = 0x8000;
    for (var i = 0; i < bytes.length; i += step) out += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
    return btoa(out);
  }

  function need(url, what) {
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error(what + '读不到：' + url + '（' + r.status + '）');
      return r;
    });
  }

  var fonts = new Map();
  function embedFonts(data) {
    var list = (data.fonts && data.fonts.list) || [];
    return Promise.all(list.filter(function (f) { return f.fPath && f.fPath.indexOf('data:') !== 0; }).map(function (f) {
      var path = f.fPath;
      if (!fonts.has(path)) {
        fonts.set(path, need(path, '字体').then(function (r) { return r.arrayBuffer(); })
          .then(function (buf) { return 'data:font/ttf;base64,' + toBase64(buf); })
          .catch(function (err) { fonts.delete(path); throw err; }));
      }
      return fonts.get(path).then(function (url) { f.fPath = url; f.origin = 3; });
    }));
  }

  function webglOk() {
    var c = document.createElement('canvas');
    return !!(c.getContext('webgl2') || c.getContext('webgl'));
  }

  // src：这一场的 Lottie 数据文件（素材/thorvg/图形-场号.json），也可以直接给对象。size：{width, height, duration（毫秒）}
  function mount(host, src, size) {
    var W = size.width, H = size.height, dur = size.duration || 0, fps = 30;
    var el = document.createElement('lottie-player');
    el.wasmUrl = WASM;
    el.renderConfig = { enableDevicePixelRatio: false };
    el.style.cssText = 'position:absolute;left:0;top:0;width:' + W + 'px;height:' + H + 'px;display:block';
    var last = 0, failed = null, sized = false;

    function draw(ms) {
      var t = el.TVG;
      if (!t) return;
      var c = el.shadowRoot && el.shadowRoot.querySelector('canvas');
      if (!sized || (c && (c.width !== W || c.height !== H))) {   // 画布大小只在对不上时重设，不用每帧都设
        if (c) { c.width = W; c.height = H; }
        t.resize(W, H);
        if (typeof t.viewport === 'function') t.viewport(0, 0, W, H);   // 播放器自己会按窗口大小裁，这里一直用整张画布
        sized = true;
      }
      var n = (typeof t.totalFrame === 'function' ? t.totalFrame() : 0) || 0;   // el.totalFrame 只在它自己播放时更新，这样用一直是 0
      var cap = n > 0 ? Math.max(0, n - 1e-3) : 0;   // 停在场尾时停在最后一帧，不落到出点（出点那一帧所有图层都已经下场）
      t.frame(Math.max(0, Math.min(cap, ms / 1000 * fps)));
      t.update();
      t.render();   // 每次都画：WebGL 画布换过缓冲就空了，同一帧也要重画
    }

    var loading = Promise.resolve().then(function () {
      if (!(window.customElements && customElements.get('lottie-player'))) throw new Error('ThorVG 播放器没载入（素材/thorvg/lottie-player.js）');
      if (!webglOk()) throw new Error('这台电脑的浏览器开不了 WebGL，图形动画画不了');
      return Promise.all([need(WASM, 'ThorVG 的 wasm'), typeof src === 'string' ? need(src, '图形数据').then(function (r) { return r.json(); }) : src]);
    }).then(function (got) {
      var data = got[1];
      fps = data.fr || 30;
      return embedFonts(data).then(function () { return data; });
    }).then(function (data) {
      return new Promise(function (ok, no) {
        el.addEventListener('load', function () { ok(); }, { once: true });
        el.addEventListener('error', function () { no(new Error('ThorVG 载入图形失败')); }, { once: true });
        el.src = JSON.stringify(data);
        host.appendChild(el);
      });
    });
    var timer = null;
    var guard = new Promise(function (ok, no) {   // 播放器偶尔既不报 load 也不报 error：一分钟还没好就当失败，渲染照实报错，不一直等下去（只管载入，不碰画面时间）
      timer = setTimeout(function () { no(new Error('ThorVG 一分钟还没载完')); }, LIMIT_MS);
    });
    var ready = Promise.race([loading, guard]).then(function () { clearTimeout(timer); draw(last); }, function (e) {
      clearTimeout(timer);
      failed = e;
      console.error('[图形动画] ' + e.message);
      throw e;
    });

    // HyperFrames 每寻一帧都发 hf-seek（整段的秒数）；换成本场的毫秒数，等载完再画这一帧
    var sec = host.closest('[data-start]');
    window.addEventListener('hf-seek', function (e) {
      if (!e.detail) return;
      var t = Number(e.detail.time) || 0, st = sec ? parseFloat(sec.dataset.start) || 0 : 0;
      last = Math.max(0, Math.min(dur || Infinity, (t - st) * 1000));
      if (e.detail.waitUntil) e.detail.waitUntil(ready.then(function () { draw(last); }));
    });

    return {
      ready: ready,
      seek: function (ms) { last = ms; if (!failed) draw(ms); }
    };
  }

  window.ViolaLottie = { mount: mount };
})();
