// 状态词一处定：首页卡片、汇总条、计划视图、小人状态格、桥接给的 pill 都读这一张表，不各写一份。
// 下面 JSON 开头和 END 结尾两个注释记号之间必须是严格的 JSON：interface_bridge.py 按记号把它读出来（STATUS_WORDS），页面和 node 测试直接用这个对象。
// pill：首页卡片上的那一个字眼；end：一件活怎么结束的（成员栏、计划视图、头像状态格）。改字只改这里。
(function (root) {
  'use strict';
  var WORDS = /*JSON*/{
    "pill": {"unreadable": "读不出来", "missing": "找不到文件夹", "wait": "等你回复", "doing": "在干活", "quota": "额度用完", "done": "做完", "failed": "没做完", "idle": "空闲"},
    "end": {"done": "做完", "unfinished": "没做完", "quota": "额度用完", "blocked": "被拦", "broken": "断了"},
    "stopped": "你停掉了。",
    "resume": "接着做"
  }/*END*/;
  // 字眼 → 代号（首页卡片和汇总条认桥接给的 pill 用）
  WORDS.pillCode = function (word) { for (var k in WORDS.pill) if (WORDS.pill[k] === word) return k; return null; };
  if (typeof module === 'object' && module.exports) module.exports = WORDS;
  root.CreatorStatus = WORDS;
})(typeof window !== 'undefined' ? window : globalThis);
