/* 项目里的图和音视频交给页面放的地址：creator-media://<f|p>/<相对路径>?f=<项目记号>[&v=<这一版>]。
   f 是看片页、对话里的小图和播放器、检查页的证据图（review.cjs 放），p 是预览（preview.cjs 放）。
   项目记号由项目文件夹的写法算出来：页面拿到的项目文件夹（snapshot.folder）和主进程的 showing() 是同一串，两边各算各的，结果一样。
   主进程放之前核对记号，和现在打开的项目对不上就不给：换了项目以后，旧播放器、旧图再来读，读不到另一个项目里同路径的文件。
   记号不是密码，只用来分开不同的项目文件夹。页面和主进程都载入这一份。 */
(function (root) {
  'use strict';
  // 两路 32 位混合拼成 16 位十六进制（cyrb53 的做法）：同一串字永远得到同一个记号，不同的项目文件夹几乎不会撞
  function key(folder) {
    var s = String(folder || ''), h1 = 0xdeadbeef ^ s.length, h2 = 0x41c6ce57 ^ s.length;
    for (var i = 0; i < s.length; i++) { var c = s.charCodeAt(i); h1 = Math.imul(h1 ^ c, 2654435761); h2 = Math.imul(h2 ^ c, 1597334677); }
    h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
    h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
    return ('0000000' + (h2 >>> 0).toString(16)).slice(-8) + ('0000000' + (h1 >>> 0).toString(16)).slice(-8);
  }
  function url(host, rel, folder, v) {
    return 'creator-media://' + host + '/' + String(rel || '').split('/').map(encodeURIComponent).join('/') + '?f=' + key(folder) + (v ? '&v=' + encodeURIComponent(v) : '');
  }
  // 这个地址（URL 对象）是不是这个项目的；没开项目一律不是
  function mine(u, folder) { return !!folder && !!u && u.searchParams.get('f') === key(folder); }
  var api = {key: key, url: url, mine: mine};
  root.CreatorMedia = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
