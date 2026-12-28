// Key 只放在这个对话框的密码框里。首页和接入页会随时重画，不把它放进页面状态或 HTML。
'use strict';
Object.assign(window.LITE_TEXT, (window.CreatorMac ? window.CreatorMac.all : x => x)({   // 苹果上的说法不一样（ui/os-mac.js）
  "home.key.title": "填 DeepSeek API Key",
  "home.key.what": "API Key 是一串字母和数字，相当于你 DeepSeek 账号的钥匙。填进来，小薇才能用你的账号请 DeepSeek 干活。",
  "home.key.how": "去 DeepSeek 官网注册，先充值，再新建一个 Key，复制回来粘贴在下面。钱直接付给 DeepSeek，小薇不经手。",
  // 价钱照官网写，改价了这里和 ui/onboard.js 的 keyCost 一起改。来源 https://api-docs.deepseek.com/zh-cn/quick_start/pricing ，北京时间 2026-12-24 05:26 看的；两三块钱是自己跑剪辑量的
  "home.key.cost": "用多少扣多少。我们自己试过剪片，一件大约两三块钱，片子长、改得多会更贵。按官网 2026 年 12 月 24 日的价格，每百万 tokens（AI 计字数的单位）平时读 1 元、写 4 元，工作日白天是读 2 元、写 8 元，具体以官网当天为准。",
  "home.key.site": "去 DeepSeek 官网拿 Key",
  "home.key.siteFail": "没能打开浏览器，请自己打开浏览器访问 platform.deepseek.com。",
  "home.key.paste": "粘贴 DeepSeek API Key",
  "home.key.help": "Key 只存在这台电脑上，只发给 DeepSeek。缺配套的 DeepSeek 程序会自动装上，约 60 MB。",
  "home.key.scope": "以后新建项目会优先用你原来接好的 AI，没有别的可用时才用这把 Key。如果你存过默认团队，只有这次从首页新建的下一个项目会用这把 Key；你原来的默认团队和已有的项目都不会变。",
  "home.key.save": "同意按量收费并接入",
  "home.key.ready": "DeepSeek 已接入。新项目仍会自动选择 AI。",
  "home.key.next": "已保存。下一个从首页新建的项目会让小薇用这把 Key。关闭软件后恢复原设置。",
  "home.key.balance": "API Key 已保存。DeepSeek 账户余额不足，请到官网充值。",
  "home.key.invalid": "这把 API Key 用不了，请检查是否复制完整。",
  "home.key.network": "连不上网，暂时无法验证 API Key。恢复网络后再试。",
  "home.key.verifyFailed": "暂时无法验证这把 API Key，请稍后重试。",
  "home.key.cancel": "取消",
  "home.key.long": "API Key 太长了，请只粘贴密钥。",
  "home.key.empty": "先填好 API Key。",
  "home.key.find": "正在查找 DeepSeek Harness…",
  "home.key.queued": "正在排队等待安装…",
  "home.key.download": "正在下载 DeepSeek Harness…",
  "home.key.install": "正在安装 DeepSeek Harness…",
  "home.key.verify": "正在验证 API Key…",
  "home.key.installFailed": "DeepSeek Harness 没装上，原因不明。点「重试安装」再试一次。",
  "home.key.offline": "连不上网，下载停了。恢复网络后再试。",
  "home.key.downloadFailed": "下载失败，请稍后再试。",
  "home.key.busy": "另一个安装正在进行，等它结束后再试。",
  "home.key.disk": "磁盘空间不够，清出一些空间后再试。",
  "home.key.blocked": "系统或杀毒软件拦截了安装，请检查拦截记录。",
  "home.key.cancelling": "正在取消安装…",
  "home.key.late": "取消时程序已经装好，但没有保存 API Key。",
  "home.key.retry": "重试安装",
  "home.key.saveFailed": "API Key 没存下来，再试一次。",
  "home.key.cancelled": "已取消安装 DeepSeek Harness。",
  "home.key.cancelFailed": "没能确认安装是否停止。小薇不会继续保存 API Key。",
}));

window.openHomeKey = function ({C, t, esc, lock, connected, cancelShared}) {
  const dialog = document.createElement('dialog');
  dialog.className = 'home-key';
  // 由按键处理决定何时能关闭。验证和写入期间不让第二次 Esc 绕过取消逻辑。
  dialog.setAttribute('closedby', 'none');
  dialog.setAttribute('aria-labelledby', 'hkTitle');
  const label = k => esc(t('home.key.' + k));
  dialog.innerHTML = '<h2 id="hkTitle">' + label('title') + '</h2><p id="hkHelp">' + label('what') + '</p><p>' + label('how') + '</p>' +
    '<button type="button" class="btn soft sm" data-k="site">' + label('site') + '</button>' +
    '<label class="keybox">' + lock + '<input autofocus type="password" autocomplete="off" spellcheck="false" aria-label="DeepSeek API Key" aria-describedby="hkHelp hkStatus" placeholder="' + label('paste') + '"></label>' +
    '<progress hidden aria-labelledby="hkStatus"></progress><div role="status" id="hkStatus"></div>' +
    '<div class="hk-more"><p>' + label('cost') + '</p><p>' + label('help') + '</p><p>' + label('scope') + '</p></div>' +
    '<footer><button class="btn soft sm" data-k="cancel">' + label('cancel') + '</button><button class="btn lime sm" data-k="save">' + label('save') + '</button></footer>';
  document.body.appendChild(dialog);
  const input = dialog.querySelector('input'), progress = dialog.querySelector('progress');
  const [site, cancel, submit] = ['site', 'cancel', 'save'].map(k => dialog.querySelector('[data-k=' + k + ']'));
  const status = dialog.querySelector('[role=status]');
  let attempt = null;
  function display(stage, text, bad) {
    const busy = !!attempt;
    status.textContent = text;
    status.classList.toggle('bad', !!bad);
    progress.hidden = !busy;
    progress.removeAttribute('value');
    input.disabled = busy;
    submit.disabled = busy;
    submit.textContent = t('home.key.' + (stage === 'failed' ? 'retry' : 'save'));
    cancel.disabled = busy && (!attempt.installing || attempt.stopping);
    cancel.textContent = t(busy && attempt.installing ? 'ai.cancelInstall' : 'home.key.cancel');
  }
  function finish(stage, text, bad = true) {
    attempt = null;
    display(stage, text, bad);
    input.focus();
  }
  function close() {
    input.value = '';
    unsubscribe();
    dialog.close();
    dialog.remove();
  }
  function stop() {
    if (!attempt) return close();
    const job = attempt;
    if (!job.installing || job.stopping) return;
    job.stopping = true;
    cancelShared();
    display('', t('home.key.cancelling'));
    // 查找阶段等 install 返回 started:false，排队或安装阶段等子进程的最终事件。
    C.onboard('cancel-install', {program: 'dsh'}).catch(() => {
      if (attempt === job) finish('', t('home.key.cancelFailed'));
    });
  }
  function reason(message, fallback) {
    // 只展示用户可读的说明。不要把异常对象、参数或输入内容带回界面。
    const key = input.value.trim();
    if (typeof message !== 'string' || !/[一-龥]/.test(message) || (key && message.includes(key)) || /sk-[a-z0-9_-]+/i.test(message)) return t(fallback);
    return message.replace(/^Error invoking remote method .*?: Error: /, '');
  }
  async function use(job) {
    if (attempt !== job || !job.installing || job.stopping) return;
    job.installing = false;
    display('', t('home.key.verify'));
    let result;
    try {
      result = await C.onboard('home-key', {key: input.value.trim()});
      if (!result.ok) {
        const code = result.code === 'bad-key' ? 'invalid' : result.code === 'offline' ? 'network' : 'verifyFailed';
        return finish('', t('home.key.' + code));
      }
    } catch {
      return finish('', t('home.key.saveFailed'));
    }
    input.value = '';
    await C.onboard('mark', {state: 'done'}).catch(() => {});
    close();
    connected(t(result.next ? 'home.key.next' : 'home.key.ready'), result.code === 'no-balance' ? t('home.key.balance') : '');
  }
  async function start() {
    if (attempt) return;
    if (!input.value.trim()) return finish('', t('home.key.empty'));
    if (input.value.trim().length > 4096) return finish('', t('home.key.long'));
    const job = attempt = {installing: true};
    display('', t('home.key.find'));
    cancel.focus();
    try {
      const result = await C.onboard('install', {program: 'dsh'});
      if (attempt !== job || !job.installing) return;
      if (result.already) return job.stopping ? finish('', t('home.key.cancelled'), false) : use(job);
      if (!result.started) finish('', t('home.key.cancelled'), false);
    } catch (e) {
      if (attempt === job && job.installing) finish('failed', reason(e.message, 'home.key.installFailed'));
    }
  }
  const unsubscribe = C.onOnboard(e => {
    if (!attempt || !attempt.installing || !e || e.type !== 'install' || e.program !== 'dsh') return;
    if (attempt.stopping) {
      if (e.stage === 'done' || e.stage === 'failed') finish('', t(e.stage === 'done' ? 'home.key.late' : 'home.key.cancelled'), false);
      return;
    }
    if (e.stage === 'done') return use(attempt);
    if (e.stage === 'failed') {
      if (e.code === 'cancelled') return finish('', t('home.key.cancelled'), false);
      const code = ['offline', 'busy', 'blocked', 'disk'].includes(e.code) ? e.code : e.code === 'download' ? 'downloadFailed' : 'installFailed';
      return finish('failed', reason(e.why, 'home.key.' + code));
    }
    if (['queued', 'download', 'install'].includes(e.stage)) {
      display('', t('home.key.' + e.stage));
      if (e.stage === 'download' && e.total > 0) progress.value = e.received / e.total;
    }
  });
  // 用电脑自己的浏览器打开官网建 Key 的那一页（没登录的先到注册登录）；打不开就把网址说出来
  site.onclick = async () => {
    let opened = null;
    try { opened = await C.openLink('https://platform.deepseek.com/api_keys'); } catch { /* 下面照没打开说 */ }
    if (attempt) return;
    if (opened && opened.ok) { if (status.textContent === t('home.key.siteFail')) display('', ''); } else display('', t('home.key.siteFail'), true);
    input.focus();
  };
  cancel.onclick = stop;
  submit.onclick = start;
  dialog.onkeydown = e => {
    if (e.key === 'Escape' && !e.isComposing) { e.preventDefault(); e.stopPropagation(); if (!e.repeat) stop(); }
  };
  input.onkeydown = e => {
    if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); start(); }
  };
  dialog.showModal();
};
