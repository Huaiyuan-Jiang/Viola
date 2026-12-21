// Key 只放在这个对话框的密码框里。首页和接入页会随时重画，不把它放进页面状态或 HTML。
'use strict';
Object.assign(window.LITE_TEXT, {
  "home.key.title": "填 DeepSeek API Key",
  "home.key.paste": "粘贴 DeepSeek API Key",
  "home.key.help": "API Key 只保存在本机，只发给 DeepSeek 官方验证和调用。缺少 DeepSeek Harness 时，小薇会自动安装（约 60 MB）。",
  "home.key.save": "保存并使用",
  "home.key.cancel": "取消",
  "home.key.long": "API Key 太长了，请只粘贴密钥。",
  "home.key.empty": "先填好 API Key。",
  "home.key.find": "正在查找 DeepSeek Harness…",
  "home.key.queued": "正在排队等待安装…",
  "home.key.download": "正在下载 DeepSeek Harness…",
  "home.key.install": "正在安装 DeepSeek Harness…",
  "home.key.verify": "正在验证 API Key…",
  "home.key.applying": "正在接入 DeepSeek…",
  "home.key.installFailed": "DeepSeek Harness 没装上，原因不明。点「重试安装」再试一次。",
  "home.key.retry": "重试安装",
  "home.key.saveFailed": "API Key 没存下来，再试一次。",
  "home.key.applyFailed": "API Key 已保存，但没接上 DeepSeek。不用重填，再试一次。",
  "home.key.use": "重新接入",
  "home.key.cancelled": "已取消安装 DeepSeek Harness。需要时再点「保存并使用」。",
  "home.key.cancelFailed": "没能确认安装是否停止。小薇不会继续保存 API Key。",
  "home.key.projectFailed": "API Key 已保存，这个项目还没换成 DeepSeek。"
});

window.openHomeKey = function ({C, t, esc, lock, connected, useProject, cancelShared}) {
  const dialog = document.createElement('dialog');
  dialog.className = 'home-key';
  // 由按键处理决定何时能关闭。验证和写入期间不让第二次 Esc 绕过取消逻辑。
  dialog.setAttribute('closedby', 'none');
  dialog.setAttribute('aria-labelledby', 'hkTitle');
  const label = k => esc(t('home.key.' + k));
  dialog.innerHTML = '<h2 id="hkTitle">' + label('title') + '</h2><p id="hkHelp">' + label('help') + '</p>' +
    '<label class="keybox">' + lock + '<input autofocus type="password" autocomplete="off" spellcheck="false" aria-label="DeepSeek API Key" aria-describedby="hkHelp hkStatus" placeholder="' + label('paste') + '"></label>' +
    '<progress hidden aria-labelledby="hkStatus"></progress><div role="status" id="hkStatus"></div>' +
    '<footer><button class="btn soft sm">' + label('cancel') + '</button><button class="btn lime sm">' + label('save') + '</button></footer>';
  document.body.appendChild(dialog);
  const input = dialog.querySelector('input'), progress = dialog.querySelector('progress');
  const [cancel, submit] = dialog.querySelectorAll('button');
  const status = dialog.querySelector('[role=status]');
  let attempt = null, saved = false, warning = '';
  function display(stage, text, bad) {
    const busy = !!attempt;
    status.textContent = text;
    status.classList.toggle('bad', !!bad);
    progress.hidden = !busy;
    progress.removeAttribute('value');
    input.disabled = busy || saved;
    submit.disabled = busy;
    submit.textContent = t('home.key.' + (saved ? 'use' : stage === 'failed' ? 'retry' : 'save'));
    cancel.disabled = busy && !attempt.installing;
    cancel.textContent = t(busy && attempt.installing ? 'ai.cancelInstall' : 'home.key.cancel');
  }
  function finish(stage, text, bad = true) {
    attempt = null;
    display(stage, text, bad);
    (saved ? submit : input).focus();
  }
  function close() {
    input.value = '';
    unsubscribe();
    dialog.close();
    dialog.remove();
  }
  function stop() {
    if (!attempt) return close();
    if (!attempt.installing) return;
    attempt = null;
    cancelShared();
    C.onboard('cancel-install', {program: 'dsh'}).catch(() => {
      if (dialog.open && !attempt) display('', t('home.key.cancelFailed'), true);
    });
    finish('', t('home.key.cancelled'), false);
  }
  function reason(message, fallback) {
    // 只展示用户可读的说明。不要把异常对象、参数或输入内容带回界面。
    const key = input.value.trim();
    if (typeof message !== 'string' || !/[一-龥]/.test(message) || (key && message.includes(key)) || /sk-[a-z0-9_-]+/i.test(message)) return t(fallback);
    return message.replace(/^Error invoking remote method .*?: Error: /, '');
  }
  async function use(job) {
    if (attempt !== job || !job.installing) return;
    job.installing = false;
    try {
      if (!saved) {
        display('', t('home.key.verify'));
        const result = await C.onboard('key', {provider: 'deepseek', billing: 'metered', key: input.value.trim()});
        if (!result || !result.ok) return finish('', reason(result && result.why, 'home.key.saveFailed'));
        warning = result.why ? reason(result.why, 'lite.keySaved') : '';
        input.value = '';
        saved = true;
      }
      display('', t('home.key.applying'));
      const applied = await C.onboard('apply', {providers: ['deepseek'], billings: {deepseek: 'metered'}});
      if (!applied || !applied.ok) return finish('', reason(applied && applied.why, 'home.key.applyFailed'));
      const project = await useProject();
      if (project && project.ok === false) return finish('', reason(project.error, 'home.key.projectFailed'));
      await C.onboard('mark', {state: 'done'}).catch(() => {});
    } catch (e) {
      return finish('', reason(e.message, saved ? 'home.key.applyFailed' : 'home.key.saveFailed'));
    }
    close();
    connected(warning);
  }
  async function start() {
    if (attempt) return;
    if (!saved && !input.value.trim()) return finish('', t('home.key.empty'));
    if (!saved && input.value.trim().length > 4096) return finish('', t('home.key.long'));
    const job = attempt = {installing: true};
    display('', t('home.key.find'));
    cancel.focus();
    try {
      const result = await C.onboard('install', {program: 'dsh'});
      if (attempt !== job || !job.installing) return;
      if (result.already) return use(job);
      if (!result.started) finish('', t('home.key.cancelled'), false);
    } catch (e) {
      if (attempt === job && job.installing) finish('failed', reason(e.message, 'home.key.installFailed'));
    }
  }
  const unsubscribe = C.onOnboard(e => {
    if (!attempt || !attempt.installing || !e || e.type !== 'install' || e.program !== 'dsh') return;
    if (e.stage === 'done') return use(attempt);
    if (e.stage === 'failed') {
      if (e.code === 'cancelled') return; // 上一次取消后立刻重试，旧的通知不能终止新任务
      return finish('failed', reason(e.why, 'home.key.installFailed'));
    }
    if (['queued', 'download', 'install'].includes(e.stage)) {
      display('', t('home.key.' + e.stage));
      if (e.stage === 'download' && e.total > 0) progress.value = e.received / e.total;
    }
  });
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
