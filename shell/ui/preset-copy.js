/* 预设入口上用户看得到的字，只写在这一份里，改字只改这里。
   name 是预设名。 */
(function (root) {
  'use strict';
  root.PresetCopy = {
    button: '预设',
    buttonTip: '选一个预设，一键开工',
    title: '选一个预设，一键开工',
    hint: '先用 @ 或把文件拖进说话框放好素材，再点下面的预设就能开工。',
    loading: '正在加载预设…',
    empty: '没找到预设，小薇可能没装完整。重新安装后再试试。',
    readFailed: '预设没加载出来，再点一次试试。',
    noProject: '先打开一个项目，再选预设。',
    notSent: function (why) { return '没发出去：' + String(why).replace(/[。.\s]+$/, '') + '，再试一次。'; },
    // 发出去以后对话里显示的那句（算用户说的话）
    say: function (name) { return '用预设「' + name + '」开工。'; },
    material: '素材：'
  };
})(window);
