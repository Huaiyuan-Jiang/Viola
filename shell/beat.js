/* 一个心跳带起页面里所有一秒以上的定时活，少叫醒渲染进程。
   原来十来个 setInterval（每秒取快照、每 4 秒读最近项目、每 5 秒核对文件还在不在、预览层每 0.8 秒看该不该关……）各自叫醒渲染进程，
   空闲时每秒五六次；合成一个以后每秒一次。间隔按整秒取整（800 毫秒的算 1 秒，1500 的算 2 秒），不到 1 秒的照旧自己 setInterval。
   用法：CreatorBeat.every(毫秒, 函数)，返回的东西交给 CreatorBeat.stop 就停。测试里没有这个文件时各处退回 setInterval，行为不变。 */
(function (root) {
  'use strict';
  var jobs = [], id = 0;
  function run(j) {
    try { var r = j.fn(); if (r && typeof r.catch === 'function') r.catch(function (e) { console.error(e); }); } catch (e) { console.error(e); }
  }
  // 到点的才跑；到点的判断留 50 毫秒余量，免得心跳早到几毫秒就整整错过一拍
  function beat() { var now = Date.now(); jobs.slice().forEach(function (j) { if (now >= j.due) { j.due = now + j.ms - 50; run(j); } }); }
  function every(ms, fn) {
    ms = Number(ms) || 1000;
    if (ms < 1000) return root.setInterval(fn, ms);
    var step = Math.round(ms / 1000) * 1000, j = {ms: step, fn: fn, due: Date.now() + step - 50};
    jobs.push(j);
    if (!id) id = root.setInterval(beat, 1000);
    return j;
  }
  function stop(j) {
    var i = jobs.indexOf(j);
    if (i >= 0) jobs.splice(i, 1); else if (j) root.clearInterval(j);
    if (!jobs.length && id) { root.clearInterval(id); id = 0; }
  }
  root.CreatorBeat = {every: every, stop: stop};
})(typeof window === 'undefined' ? globalThis : window);
