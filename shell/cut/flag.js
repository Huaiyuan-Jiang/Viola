// 时间线开关的读法只在这一处：设置里的 timeline，默认开（默认值在 prefs.cjs，这里不另定）。
// 没有 window.creator.pref / onPref 的老窗口、或者读出错时，一律当关：不确定时不摆半截的入口。
(function(root){
  'use strict';
  function read(api){return api&&typeof api.pref==='function'?Promise.resolve(api.pref('timeline')).then(v=>v===true,()=>false):Promise.resolve(false);}
  // 变了就叫 listener(true/false)；返回一个函数，调用就不再收
  function watch(api,listener){if(api&&typeof api.onPref==='function')return api.onPref((k,v)=>{if(k==='timeline')listener(v===true);});return()=>{};}
  root.CutFlag={read,watch};
})(window);
