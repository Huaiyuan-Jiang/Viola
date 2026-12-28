/* 审片页里放片子的那一层：一个 <video>，外面一律用第几帧跟它说话，page.js 不直接碰它。
   第 f 帧占 f/fps 到 (f+1)/fps，跳过去时停在正中间，不会因为小数差一点落到隔壁那一帧。
   on(每一帧, 放到头)：只在放着的时候叫，给的是真画出来的那一帧（requestVideoFrameCallback），不是拿时间猜的。 */
(function (root) {
  'use strict';
  root.FilmPlayer = function (url) {
    var v = document.createElement('video'), fps = 30, each = null, ended = null, playing = false, want = null, at = null, late = 0, waits = [], tick = 0;
    v.crossOrigin = 'anonymous'; v.preload = 'auto'; v.playsInline = true; v.disablePictureInPicture = true; v.tabIndex = -1;
    var mid = function (f) { return (f + 0.5) / fps; };

    // 跳：正跳着又要跳，只去最后要的那一帧；拖着找位置时不会排成一长队
    function jump() { var f = want; want = null; if (f === at) return land(); at = f; clearTimeout(late); late = setTimeout(land, 2500); v.currentTime = mid(f); }
    function land() { clearTimeout(late); late = 0; if (want != null) return jump(); var w = waits; waits = []; w.forEach(function (ok) { ok(); }); }
    function seek(f) { want = f; return new Promise(function (ok) { waits.push(ok); if (!late) jump(); }); }
    v.addEventListener('seeked', function () { if (late) land(); });

    function arm() { if (v.requestVideoFrameCallback) { if (tick) v.cancelVideoFrameCallback(tick); tick = v.requestVideoFrameCallback(function (now, m) { tick = 0; if (!playing) return; arm(); if (!v.seeking && each) each(Math.round(m.mediaTime * fps)); }); } }
    // 窗口看不见的时候没有画面可叫，改看时间，不然放过了那一段也不会绕回去
    v.addEventListener('timeupdate', function () { if (playing && !v.seeking && each && (document.hidden || !v.requestVideoFrameCallback)) each(Math.floor(v.currentTime * fps)); });
    v.addEventListener('ended', function () { if (playing && ended) ended(); });
    function play(f, quiet) { v.muted = !!quiet; playing = true; want = null; if (f !== at || v.ended) v.currentTime = mid(f); at = null; arm(); var p = v.play(); if (p) p.catch(function () {}); }

    return {
      el: v,
      // f、sec 是出片记录里的一秒几帧和长度，比文件头上写的准；没有记录的照文件来
      ready: function (f, sec) {
        fps = f || 30;
        return new Promise(function (ok, bad) {
          v.addEventListener('loadeddata', function () { if (v.videoWidth) ok({fps: fps, w: v.videoWidth, h: v.videoHeight, seconds: sec || v.duration}); else bad(Error('没有画面')); }, {once: true});
          v.addEventListener('error', function () { bad(Error('放不了')); }, {once: true}); v.src = url;
        });
      },
      seek: seek, play: play, pause: function () { playing = false; at = null; if (!v.paused) v.pause(); },
      // 两版一起放时跟着另一版：差出两帧多才拉一下，免得一直抖
      near: function (f) { if (playing && !v.seeking && Math.abs(v.currentTime * fps - f - 0.5) > 2.5) v.currentTime = mid(f); },
      draw: function (g, a, b, c, d, x, y, w, h) { g.drawImage(v, a, b, c, d, x, y, w, h); },
      on: function (a, b) { each = a; ended = b; },
      end: function () { playing = false; each = ended = null; want = null; clearTimeout(late); late = 0; land(); v.pause(); v.removeAttribute('src'); v.load(); v.remove(); }
    };
  };
})(window);
