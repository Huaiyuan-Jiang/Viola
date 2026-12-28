// 自定义订阅的入口：设置「订阅接入」和新手引导用同一套。用户只填地址和 Key；
// 格式由软件探（routes 的 probe），探不出再让用户选；模型名能列就给他挑，列不出再填；存的时候后台先真发一句（routes 的 save 自己试），
// 通了才是启用，不通当场说是地址、Key、模型名、格式、网络还是额度不对，按钮就是改那一样。结论字段归后台（shell/routes_store.py、tools/relay_check.py）。
// Key 只在框里，按下按钮时读出来交给后台；存好了才清空，没试通时留在框里好改了再试，不进这里的任何状态。后台还没有 probe 时退一步：让用户自己选格式、填模型名。
(function (root) {
  'use strict';

  // 字原样给用户看
  // probeOk 有「{protocol}」「{n}」两处填空；列不出模型时只说前半句（认出了哪种格式），后面接 probeNoModels
  const W = {
    title: "接入自定义订阅",
    lead: "中转站和自己买的 API 都可尝试接入，先填服务地址和 API Key，软件会自动识别。",
    cardName: "自定义订阅",
    cardPay: "由你的服务商按套餐或用量收费",
    cardStatus: "填地址和 API Key 开始接入",
    addressLabel: "服务地址",
    addressHint: "填服务商给的 API 地址，公网以 https 开头，本机或局域网可用 http，使用时会向这个地址发请求。",
    keyLabel: "API Key",
    keyHint: "只保存在这台电脑上，使用时会随请求发给你填的服务地址。",
    probeBtn: "识别格式和模型",
    probing: "正在识别格式和模型……",
    probeOk: (protocol, n) => n ? "已识别接口格式为 {protocol}，找到 {n} 个模型，选好模型后请试发验证。".replace('{protocol}', protocol).replace('{n}', n) : "已识别接口格式为 {protocol}".replace('{protocol}', protocol) + '。',
    probeNoProtocol: "没识别出接口格式，请在下面手动选一种。",
    probeNoModels: "列不出可选模型，请手动填写服务商给的准确模型名。",
    modelLabel: "模型名称",
    modelPick: "请从列表里选一个模型",
    tryBtn: "试发一句通过后保存",
    trying: "正在试发一句……",
    tryOk: "试发成功并已保存，自定义订阅已接好，新项目里就能选它。",
    failAddress: "连不上这个服务地址，可能是地址填错了，或服务暂不可用。请核对服务商给的地址再试。",
    failKey: "没通过验证，可能是 API Key 填错了，或没有对应权限。请检查后重填再试。",
    failModel: "这个模型没法用，可能是模型名不对，或你的账号还没开通。请核对服务商给的模型名后修改再试。",
    failProtocol: "当前接口格式可能不匹配这个服务，请换成另一种接口格式再试一次。",
    failNetwork: "网络不通或连接超时，可能是当前网络不稳定，或服务商响应较慢。请检查网络后重试。",
    failQuota: "请求没通过，可能是服务商那边的余额或额度不够了。请到服务商后台确认余额后再试。",
    failUnknown: "暂时没查出具体原因，可能是服务商那边临时出错。你可以先重试一次，或逐项核对地址、API Key 和模型名。",
    fixAddressBtn: "修改服务地址",
    fixKeyBtn: "重填 API Key",
    fixModelBtn: "更换模型名",
    fixProtocolBtn: "换一种格式再试",
    retryBtn: "重试",
    protocolLabel: "服务商接口类型",
    protocolOpenai: "OpenAI 兼容，大多数服务商用这种接口",
    protocolAnthropic: "Anthropic 兼容，Claude 官方用的接口",
    protocolResponses: "OpenAI Responses，服务商要求用 Responses 或 /v1/responses 时选这种",
    metered: "消息和 API Key 会发往这个地址，按对方规则计费。",
  };
  const PROTOCOLS = ['openai-chat', 'anthropic', 'openai-responses'];   // openai-responses：只认 /v1/responses 的中转站
  // 后台的结论 code（tools/relay_check.py 的 WHY）对到给用户看的那一句和改那一样的按钮；busy、unchecked（只跑替身时）算试通了
  const FAIL = {'bad-address': ['failAddress', 'fixAddressBtn'], 'not-api': ['failAddress', 'fixAddressBtn'], 'bad-key': ['failKey', 'fixKeyBtn'],
    'bad-model': ['failModel', 'fixModelBtn'], 'need-model': ['probeNoModels', 'fixModelBtn'], 'pick-model': ['modelPick', null], 'wrong-protocol': ['failProtocol', 'fixProtocolBtn'],
    offline: ['failNetwork', 'retryBtn'], unreachable: ['failUnknown', 'retryBtn'], 'no-balance': ['failQuota', null], unknown: ['failUnknown', 'retryBtn']};
  const PASSED = ['ok', 'busy', 'unchecked'];
  const PROGRAM = /\[(?:Errno|WinError) ?-?\d+\]|Traceback|\b[A-Za-z_]*(?:Error|Exception)\b|(?:^|[^A-Za-z])[A-Za-z]:[\\/]|\\|\/(?:Users|home|tmp|var|private)\//;
  const human = t => { const s = String(t || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').trim(); return s && /[一-鿿]/.test(s) && !PROGRAM.test(s) ? s : ''; };
  // 地址看起来像 OpenAI 那一种（/v1 结尾、域名里有 openai）还是 Anthropic（anthropic、/messages）：探不出时先替用户选上这一个，用户能改
  const guess = endpoint => /anthropic|\/messages\b/i.test(endpoint) ? 'anthropic' : 'openai-chat';
  const nameOf = endpoint => { try { return new URL(endpoint).hostname; } catch (e) { return W.cardName || W.title; } };
  const LABEL = {'openai-chat': 'protocolOpenai', anthropic: 'protocolAnthropic', 'openai-responses': 'protocolResponses'};
  const protoName = p => W[LABEL[p] || 'protocolOpenai'].split('，')[0];

  // opts：el(tag, cls, text) 造元素；call(op, payload) 走 creator.routes；saved(row) 存好以后（代装、重读清单）
  function form(opts) {
    const o = opts || {}, el = o.el, call = o.call;
    const S = {stage: 'fill', protocol: null, models: null, model: '', result: null, probed: false, failedId: null, baseUrl: ''};
    const box = el('div', 'cr-form');
    const field = (text, control, hint) => { const n = el('label', 'cr-field'); n.append(el('span', 'cr-label', text), control); if (hint) n.append(el('span', 'cr-hint', hint)); return n; };
    const address = el('input', 'cr-input'); address.type = 'url'; address.placeholder = '填写服务地址'; address.spellcheck = false;   // 只写提示，不预填 https://
    const key = el('input', 'cr-input'); key.type = 'password'; key.placeholder = '粘贴 API Key'; key.autocomplete = 'new-password'; key.spellcheck = false; key.maxLength = 2560;
    const protocol = el('select', 'cr-input');
    protocol.append(...PROTOCOLS.map(p => Object.assign(el('option', '', W[LABEL[p]]), {value: p})));
    const modelPick = el('select', 'cr-input'), modelText = el('input', 'cr-input'); modelText.type = 'text'; modelText.maxLength = 128; modelText.spellcheck = false;
    const status = el('p', 'cr-status'); status.setAttribute('role', 'status');
    const probeBtn = el('button', 'btn sm', W.probeBtn), tryBtn = el('button', 'btn sm accent', W.tryBtn), fixBtn = el('button', 'btn sm', '');
    for (const b of [probeBtn, tryBtn, fixBtn]) b.type = 'button';
    const protocolRow = field(W.protocolLabel, protocol), pickRow = field(W.modelPick, modelPick), textRow = field(W.modelLabel, modelText);
    const acts = el('div', 'cr-acts');
    box.append(el('p', 'cr-lead', W.lead), field(W.addressLabel, address, W.addressHint), field(W.keyLabel, key, W.keyHint), protocolRow, pickRow, textRow,
      el('p', 'cr-hint', W.metered), status, acts);
    const filled = () => !!(address.value.trim() && key.value.trim());
    const model = () => (S.models && S.models.length ? modelPick.value : modelText.value).trim();
    const busy = () => S.stage === 'probing' || S.stage === 'trying';
    function paint() {
      for (const field of [address, key, protocol, modelPick, modelText]) field.disabled = busy();
      protocolRow.hidden = !S.probed || !!S.protocol && S.stage !== 'fail-protocol';
      pickRow.hidden = !(S.models && S.models.length);
      textRow.hidden = !S.probed || !!(S.models && S.models.length);
      acts.replaceChildren();
      if (!S.probed) { probeBtn.disabled = busy() || !filled(); acts.append(probeBtn); }
      else { tryBtn.disabled = busy() || !filled() || !model(); acts.append(tryBtn); }
      if (S.result && S.result.fix && !busy()) { fixBtn.textContent = W[S.result.fix]; acts.append(fixBtn); }
      // 试的时候最多等 90 秒（后台 save、probe 的上限）：按钮灰着，这一行一直写「正在…」
      status.textContent = S.stage === 'probing' ? W.probing : S.stage === 'trying' ? W.trying : S.stage === 'ok' ? W.tryOk : S.result ? S.result.text : S.note || '';
      status.className = 'cr-status' + (S.stage === 'ok' ? ' ok' : busy() ? ' busy' : S.result ? ' bad' : '');
      box.setAttribute('aria-busy', busy() ? 'true' : 'false');
    }
    address.oninput = key.oninput = () => { if (S.probed && address.dataset.was !== address.value.trim()) { S.probed = false; S.protocol = null; S.models = null; } S.result = null; S.note = ''; paint(); };
    modelText.oninput = modelPick.onchange = () => { S.result = null; paint(); };
    protocol.onchange = () => { S.protocol = protocol.value; S.suggested = null; S.result = null; paint(); };   // 露出来让用户选的时候，用户选的算数
    function useModels(list, pick) {
      S.models = Array.isArray(list) && list.length ? list.map(String) : null;
      if (S.models) { modelPick.replaceChildren(...S.models.map(m => Object.assign(el('option', '', m), {value: m}))); modelPick.value = pick && S.models.includes(pick) ? pick : S.models[0]; }
    }
    function failOf(r) {
      const code = r && r.code, f = FAIL[code] || FAIL.unknown;
      return {code: code || 'unknown', text: FAIL[code] ? W[f[0]] : (human(r && r.why) || W.failUnknown), fix: f[1]};
    }
    // 识别：探格式、列模型（routes 的 probe，不带模型时只探不发）。后台没有 probe（老版本）：退一步让用户自己选格式、填模型名
    probeBtn.onclick = async () => {
      if (!filled() || busy()) return;
      S.stage = 'probing'; S.result = null; paint();
      const endpoint = address.value.trim(), secret = key.value;
      let r = null;
      try { r = await call('probe', {data: {base_url: endpoint}, key: secret}); } catch (e) { r = null; }
      if (endpoint !== address.value.trim() || secret !== key.value) { S.stage = 'fill'; paint(); return; }
      S.probed = true; address.dataset.was = endpoint;
      S.protocol = r && PROTOCOLS.includes(r.protocol) ? r.protocol : null;
      S.baseUrl = r && typeof r.base_url === 'string' ? r.base_url : '';
      protocol.value = S.protocol || guess(endpoint);
      useModels(r && r.models, r && r.model);
      const code = r && r.code;
      if (r && code && !PASSED.includes(code) && !['pick-model', 'need-model'].includes(code)) S.result = failOf(r);
      S.note = S.protocol ? W.probeOk(protoName(S.protocol), S.models ? S.models.length : 0) + (S.models ? '' : W.probeNoModels) : W.probeNoProtocol + (S.models ? '' : W.probeNoModels);
      S.stage = 'fill'; paint();
      const focus = S.result && S.result.code === 'bad-key' ? key : S.result && /address|not-api/.test(S.result.code) ? address : !S.protocol ? protocol : S.models ? tryBtn : modelText;
      if (focus && focus.focus) focus.focus();
    };
    // 试发一句并保存：routes 的 save 带 enabled，后台先真发一句，通了才是启用（回的那一行多 check）。没通：这一行存成没启用，
    // 下次再按先把它去掉、照框里现在的地址、Key、模型重新存一条（换地址、换 Key 都不用另走「换 API Key」那一套）
    tryBtn.onclick = async () => {
      if (!filled() || !model() || busy()) return;
      S.stage = 'trying'; S.result = null; paint();
      const endpoint = address.value.trim(), secret = key.value, want = S.protocol || protocol.value, m = model();
      S.tried = want; S.suggested = null;
      const base = S.baseUrl && address.dataset.was === endpoint ? S.baseUrl : endpoint;
      let row;
      try {
        if (S.failedId) { await call('remove', {id: S.failedId}).catch(() => {}); S.failedId = null; }
        row = await call('save', {data: {name: nameOf(endpoint), preset_id: 'custom', harness: 'claude_route', base_url: base, model: m, enabled: true, protocol: want},
          key: secret, approve_metered: true});
      } catch (e) { S.stage = 'fail'; S.result = {code: 'unknown', text: human(e && e.message) || W.failUnknown, fix: 'retryBtn'}; paint(); return; }
      const check = row && row.check, fix = row && row.fix && typeof row.fix === 'object' ? row.fix : null;
      const failed = check ? !check.ok && !PASSED.includes(check.code) : !!(fix && fix.kind === 'check') || (row && row.enabled === false && !!row.checked && !PASSED.includes(row.checked));
      if (failed) {
        const r = check || {code: (fix && fix.code) || row.checked, why: row.why};
        S.failedId = row && row.id || null;
        if (r.code === 'wrong-protocol' && PROTOCOLS.includes(r.protocol)) { S.protocol = r.protocol; protocol.value = r.protocol; S.suggested = r.protocol; }
        if (Array.isArray(r.models) && r.models.length) useModels(r.models, m);
        S.stage = 'fail' + (r.code === 'wrong-protocol' ? '-protocol' : ''); S.result = failOf(r); paint(); return;
      }
      key.value = '';
      S.stage = 'ok'; S.result = null; paint();
      if (o.saved) o.saved(row || null);
    };
    // 不通时的按钮：改哪一样就把焦点放到哪一格；格式不对换成后台说能用的那种（没说就换另一种）再试；网络、没说清的再试一次
    fixBtn.onclick = () => {
      const fix = S.result && S.result.fix; if (!fix || busy()) return;
      if (fix === 'fixAddressBtn') { S.probed = false; S.result = null; S.stage = 'fill'; paint(); if (address.focus) address.focus(); return; }
      if (fix === 'fixKeyBtn') { key.value = ''; S.result = null; S.stage = 'fill'; paint(); if (key.focus) key.focus(); return; }
      if (fix === 'fixModelBtn') { S.result = null; S.stage = 'fill'; if (!(S.models && S.models.length)) S.models = null; paint(); const f = S.models ? modelPick : modelText; if (f.focus) f.focus(); return; }
      // 后台没说哪种能用时按 OpenAI 兼容 → Anthropic 兼容 → Responses 轮着换
      if (fix === 'fixProtocolBtn') { if (!S.suggested) { const next = PROTOCOLS[(PROTOCOLS.indexOf(S.tried || S.protocol || protocol.value) + 1) % PROTOCOLS.length]; S.protocol = next; protocol.value = next; }
        S.result = null; S.stage = 'fill'; tryBtn.onclick(); return; }
      S.result = null; S.stage = 'fill'; (S.probed ? tryBtn : probeBtn).onclick();
    };
    paint();
    box.state = () => ({stage: S.stage, protocol: S.protocol, models: S.models, result: S.result, probed: S.probed});   // 测试和截图看
    return box;
  }

  root.CreatorCustomRoute = {form, W, guess};
  if (typeof module !== 'undefined' && module.exports) module.exports = root.CreatorCustomRoute;
})(typeof window !== 'undefined' ? window : globalThis);
