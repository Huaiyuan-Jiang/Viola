'use strict';
// 反馈要拍窗口（main.cjs 的 creator:feedback）：对话里摆着审片单、开着审片页的时候，单子上的截图、右栏的小图不能跟着发出去，要求打码的脸就在那上面。
// 照位置在拍下来的那张图上盖成灰块，页面一下也不动，用户那边没有东西会闪。在哪由页面量（chat.js 的 covers），拍以前、拍完各量一次：中间滚动过，经过的地方都盖上；图多了少了、窗口大小变了，重拍。
// 问不到、几次都对不上就抛错，这次反馈不带截图：宁可少一张，也不能带出去。剪辑页、旧界面上没有审片单，照原样拍。
const WAIT = 1500, TRIES = 4, PAD = 2, GREY = Buffer.from([128, 128, 128, 255]);

module.exports = async function shoot(page, nativeImage) {
  const ask = still => {
    let timer = 0; const late = new Promise((_, bad) => { timer = setTimeout(bad, WAIT, Error('页面没答上来')); });
    return Promise.race([page.executeJavaScript(`window.FilmChat&&FilmChat.covers?FilmChat.covers(${still}):null`), late]).finally(() => clearTimeout(timer));
  };
  for (let i = 0; i < TRIES; i++) {
    const a = await ask(true), img = await page.capturePage(), b = await ask(false);
    if (!a && !b) return img;
    if (a && b && a.w === b.w && a.h === b.h && a.boxes.length === b.boxes.length) return a.boxes.length ? hide(img, a, b, nativeImage) : img;
  }
  throw Error('画面一直在变，没拍成');
};

// 每张图记着 at 在哪、within 露在哪一块里（滚出去的那截不盖，不然会盖到标题栏上）；都是 [左, 上, 右, 下]，页面里的像素
function hide(img, a, b, nativeImage) {
  const {width, height} = img.getSize(), px = img.toBitmap(), kx = width / a.w, ky = height / a.h;
  if (px.length !== width * height * 4) throw Error('画面的大小对不上');
  const wide = (p, q) => p[2] <= p[0] || p[3] <= p[1] ? q : q[2] <= q[0] || q[3] <= q[1] ? p : [Math.min(p[0], q[0]), Math.min(p[1], q[1]), Math.max(p[2], q[2]), Math.max(p[3], q[3])];
  a.boxes.forEach((one, i) => {
    const at = wide(one.at, b.boxes[i].at), within = wide(one.within, b.boxes[i].within), edge = (v, k, max) => Math.max(0, Math.min(max, v * k));
    const x = Math.floor(edge(Math.max(at[0], within[0]), kx, width)), y = Math.floor(edge(Math.max(at[1], within[1]), ky, height)), x2 = Math.ceil(edge(Math.min(at[2], within[2]), kx, width)), y2 = Math.ceil(edge(Math.min(at[3], within[3]), ky, height));
    if (x2 <= x || y2 <= y) return;
    const l = Math.max(0, x - PAD), r = Math.min(width, x2 + PAD); for (let row = Math.max(0, y - PAD); row < Math.min(height, y2 + PAD); row++) px.fill(GREY, (row * width + l) * 4, (row * width + r) * 4);
  });
  return nativeImage.createFromBitmap(px, {width, height});
}
