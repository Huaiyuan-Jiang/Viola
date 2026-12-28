// 首次引导：第一次打开软件时带用户接好 AI。先认出电脑上已有的 AI 程序（认出来的写在每一家的卡片上），选用哪几家（可多选），
// 缺的程序马上从官网装，填 API Key，装的那几分钟看新手教程（ui/tour.js），装好、测通就开第一个项目。
// 和后端之间只走 creator.onboard(op, payload) 和 creator.onOnboard(listener)。
// 后端还没接时没有 creator.onboard：不自动弹，首页那张卡照旧（renderer.js 的 drawOnboard）。测试和演示用 useBackend 换成假后端（tests/onboard-fake.cjs）。
(function (root) {
  'use strict';
  const doc = root.document;

  // 界面上的字都在这里，改字的规矩（不用破折号和箭头，整句，按钮是「动词加对象」，结尾不加句号）
  // 原来第一屏单独列「这台电脑上的 AI 程序」，下一屏再列各家，同一件事看两遍（AF 12 章说的额外工作）：现在认程序的结果直接写在每一家的卡片上
  // 第二步原来叫「接上账号」，这一屏实际填的是 API Key（同一件事几种叫法），步骤名照屏上要做的事写
  // 第三步原来叫「装好开用」，亮着时正文却写「还在装」：照这一步实际在做的写，做完了三步都打勾
  const STEPS = ['选哪几家', '填 API Key 或登录', '安装和检查'];
  const WORDS = {
    // 右上角和表单里的「这家先不接」原来都像退出：按钮写去向
    skip: '以后再接，先去首页',
    skipTip: '正在下载的程序会接着装完。以后在设置「通用」的「新手入门」里接着接入',
    scanning: '正在找这台电脑上装了哪些 AI 程序…',
    scanFail: '没找完，再找一次试试。',
    offline: '这台电脑现在连不上网。后面下载程序、检查 API Key 都要联网。',
    rescan: '再找一次',
    // 第一次打开先问要不要看电脑上装了哪些 AI：看的时候做什么、不做什么照实说
    lookAsk: '先看看你电脑上装了哪些 AI 吗？',
    lookLead: '看的话，会在后台找已装的 AI 程序，问版本和是否登录，不弹窗，也不读 Claude 等登录凭证；查额度时只取 Codex 记录里的额度数，不看对话，本地有 DeepSeek Key 会去官网查余额。不看也行，这些都不做，直接挑要用哪几家，之后还能再看。',
    lookYes: '看看已装的',
    lookNo: '不用看，直接选',
    lookAgain: '看看我电脑上装了哪些',
    lookFail: '刚才的选择没存下来，请再点一次。',
    lookSet: '查找电脑上装好的 AI',
    lookSetDesc: '开着会在后台问已装 AI 版本和是否登录，不弹窗、不读 Claude 等登录凭证；查额度只取 Codex 额度数，有本地 DeepSeek Key 会查余额。关掉后已接好的照常用。',
    // Claude、ChatGPT、Gemini 靠电脑上登录好的程序：还用不了时卡上说差什么，点一下只看这一个
    lookCard: {
      unseen: t => '点一下，只看这台电脑上的 ' + t + ' 装没装、登录没有',
      missing: t => '这台电脑上没找到 ' + t + '。装好、登录以后再点一下',
      'signed-out': t => t + ' 还没登录。登录好以后再点一下',
      'api-key': t => t + ' 现在用 API Key 登录，软件只能用 ChatGPT 账号登录的。换成账号登录以后再点一下',
      unknown: t => '看不出 ' + t + ' 登录没有，再点一下试试'},
    // 认出了但接不了的桌面软件（选家那一屏下面一块）：没有挂在哪张卡上说过的，都在这里照实说，各自该改用哪一家
    deskTitle: '电脑上还认出了这些，但接不进小薇',
    deskLead: '它们各自独立运行，没有留给外部软件接入的口子。小薇不会打开它们，也不读里面的内容。',
    deskOther: '目前只支持在它自己的窗口里用，小薇暂时接不上。',
    desk: {
      'claude-desktop': '桌面聊天窗口没法直接连，装好 Claude Code 登录同一个 Claude 账号，再选上面的 Claude 卡片就行。',
      'minimax-desktop': '桌面窗口没法由外部调用，直接选上面的 MiniMax 卡片，小薇会改用它的命令行版来接。',
      'antigravity-ide': '编辑器本身只供写代码使用，小薇走的是它的命令行版。选上面的「Gemini（Antigravity）」卡片就能接上。',
      'cursor-ide': '编辑器窗口不能被外部程序调用。想用你的 Cursor 订阅，装上 Cursor 命令行版后再回到这里就能认出。',
      'vscode-copilot': '它只在 VS Code 里面作为插件运行，小薇连不到。装上 GitHub Copilot 命令行版并登录同一个 GitHub 账号就能接。',
      'kiro-ide': '编辑器界面没留给外部软件的入口，装好 Kiro 命令行版后，小薇就能认出并接入。',
      'qoder-ide': '小薇没法直接操作编辑器窗口，改装 Qoder 命令行版后就能接入。',
      'tongyi': '桌面客户端只供自己聊天使用，装好 Qwen Code 并用同一个账号登录后，小薇就能接上。',
      chatgpt: '它的聊天窗口接不进来，小薇连的是配套的 Codex。选上面的 ChatGPT 卡片，用 ChatGPT 账号登录就行。',
      zcode: '它存的 API Key 是加密的，小薇不会去读。选上面的智谱 GLM 卡片，填同一把 API Key 就行，共用同一份额度。'},
    // 卡上多说的一句：Gemini CLI 能选，但 Google 不再让个人账号用它（core/bases/gemini.py），开工时才知道；CodeBuddy 提醒 Coding Plan 规则
    cardNote: {
      gemini: 'Google 已不再让个人账号使用 Gemini 命令行版，开工时才知道你的账号能不能用。能用 Antigravity 的话，优先选「Gemini（Antigravity）」那张卡片。',
      codebuddy: '腾讯云 Coding Plan 套餐规则不支持自动调用，用小薇时建议改用按量付费的 Key。',
    },
    pickTitle: '想用哪几家的 AI？',
    // 选哪几家的引导语：写清点卡片就能选上、选一家就能开工、有哪家的账号就选哪家，钱直接付给那一家
    pickLead: '点卡片选一家就能开始，以后在设置「通用」的「新手入门」里还能加。有哪家的账号或 Key 就选哪家；一家都没有就选 DeepSeek，后面会带你去官网注册。钱直接付给对方，不经过小薇。',
    pickNone: '点一张卡片选上，再点一下就取消。',
    pickReady: '选的这几家这台电脑上都能用了。',
    // 点了就开始下载：按钮旁边先说清这一步会往电脑上下载程序
    // 代装的程序叫真名（原来写「智谱 GLM 用的程序」，看不出装的是 OpenCode）；names 是程序名，用顿号连起来
    // 这几句原样给用户看；不知道多大（mb 为 0 或没给）时「，大约 {mb} 兆」「，约 {mb} 兆」那一截不说
    pickGet: (names, mb, todo) => (mb ? "点击后，软件会从官网下载 {names}，大约 {mb} 兆，同时你可以{todo}。" : "点击后，软件会从官网下载 {names}，大约 {mb} 兆，同时你可以{todo}。".replace('，大约 {mb} 兆', '')).replace('{names}', names).replace('{mb}', mb).replace('{todo}', todo),
    cardHas: (program, how) => "这台电脑已有 {program}，{how}".replace('{program}', program).replace('{how}', how),
    cardGet: (program, mb) => (mb ? "软件会从官网装好 {program}，约 {mb} 兆" : "软件会从官网装好 {program}，约 {mb} 兆".replace('，约 {mb} 兆', '')).replace('{program}', program).replace('{mb}', mb),
    rowNotInstalled: program => "{program} 没装上。".replace('{program}', program), skipOneTip: "如果程序还在下载，跳过后会停下来。",
    // 装了 OpenCode，选模型列表里会多出一批它自带的模型（容易以为是 MiniMax 套餐里的）：当场说哪来的、要不要登录、能不能用
    opencodeNote: "装好后，选模型列表里会多出 OpenCode 自带的模型。它们和你填的 API Key 无关，要不要登录、能不能用要试过才知道，软件没有替你试过。",
    keyLead: title => 'API Key 是服务商给你的一串字符，软件凭它用你在 ' + title + ' 的额度。',
    // 填 Key 的框放前面；去网站那一行写明是还没有 Key 时才需要去新建
    keyHint: '还没有 API Key 才需要去：在浏览器里登录，新建一个，复制回来。',
    keyHintMetered: '还没有 API Key 才需要去：没账号先注册，登录后充值，再新建一个复制回来。',   // 按量付费的：没账号要先注册、要先充值
    // 大概多少钱：和新界面 lite/home-key.js 的 home.key.cost 同一句，价钱照官网，改价两处一起改（tests/home-key.test.cjs 对着）
    keyCost: {deepseek: '用多少扣多少。我们自己试过剪片，一件大约两三块钱，片子长、改得多会更贵。按官网 2026 年 12 月 24 日的价格，每百万 tokens（AI 计字数的单位）平时读 1 元、写 4 元，工作日白天是读 2 元、写 8 元，具体以官网当天为准。'},
    keyStore: '只存在这台电脑上，加密保存，不放进项目文件夹。',
    keyEmpty: '先把 API Key 粘贴进来。',
    keyChecking: '正在检查…',
    // 原来写「能用，已经存好了」，最后一屏又说「正在检查每一家能不能用」，像第一次没存成。这里只说 Key 对、存好了，能不能用留到最后一屏试
    keyOk: 'API Key 是对的，已经存好了。',
    keySaved: 'API Key 已经存好，只存在这台电脑上。',
    keyLater: '先存下了，联网以后再检查。',
    keyLaterUnreach: '先存下了。最后一步会再试一次这家能不能用。',
    keyUntested: '存好了。这家没法免费检查，第一次干活时才知道这个 API Key 能不能用。',
    // 最后一屏（check 的回法）：unverified 是 Key 存好了、只有花钱才问得出，一次都没问；own-key 是程序里配的是你自己的 Key，要点头一次。
    // 保存以后、还没试过时的字
    doneUnverifiedChip: "已保存", ownKeyBtn: "去同意使用",
    // 付费方式只用来对上手里已有的那种：写清这里不收钱，也不替人买套餐
    payLabel: '你的 API Key 是哪种付费方式的？',
    payLabelApp: '你用的是哪种付费方式？',
    payNote: title => '两种都是在 ' + title + ' 的网站上买的，这里不收钱，也不会替你买。分不清就到它的网站上看你买的是哪种。',
    payOther: (title, name) => title + ' 要填' + name + '的 API Key，用的是' + name + '里的额度。',
    payApp: '登录就能用，不用 API Key',
    plan: '先按月或按年付钱，额度内随便用',
    metered: '用多少扣多少，账户里要先充值',
    planCoding: '名字里有 Coding，剪视频一样能用',
    appLead: (title, prog) => '在 ' + prog + ' 里登录你的 ' + title + ' 账号，不用 API Key。',
    appWait: '装好以后才能登录。',
    appOpened: () => '登录页面打开了，可能在这个窗口后面。登录以后切回这个窗口。',
    appNotYet: () => '还没登录上。在打开的页面里登录，再点一次「我登录好了」。',
    appOk: '登录好了。',
    // 卡上原来只写「后台安装」和一行行「装好了」，看不出装的是什么，这些程序也不进开始菜单。现在说清是什么、装在哪、以后在哪看和怎么删
    installsLabel: '自动安装的配套程序',
    installsNote: '这些程序帮 AI 成员干活或给软件自己用，由软件调用，只装在软件自己的文件夹里，不会出现在开始菜单。之后可以在设置的「AI 服务」最下方查看，想删除时打开所在文件夹，只删除对应的程序文件夹。',
    rowName: (program, who) => program + '，给 ' + who + ' 用',
    rowNameOwn: program => program + '，给小薇自己用',
    waitTitle: '还在装，要几分钟',
    // 唯一亮着的按钮是「看新手教程」，像必须做的一步：说清装好了自己往下走，教程看不看都行、以后在哪看
    waitLead: '装好了会自己往下走，不用点。等的时候可以看看新手教程，不看也行，以后在首页还能看。',
    waitNote: '装好了会自己往下走。',
    doneChecking: who => '正在试这台电脑能不能用上 ' + who + '…',
    teamLabel: '新项目里的成员',
    // 成员默认共用刚接好的服务：只接一家时列出几位成员，也写清不用另开账号，以后在设置里能换
    teamNote: (n, title) => (title ? '这 ' + n + ' 位都用你刚接好的 ' + title + '，' : '成员用的都是你刚接好的这几家，') + '不用另外开账号。以后在设置的「AI 服务」里能换。',
    doneTitle: '可以开工了',
    doneLead: n => '已接好【数量】家 AI，可以新建项目，也能打开已有素材的文件夹。'.replace('【数量】', String(n)),
    openExisting: '打开已有文件夹', opening: '正在处理文件夹，稍等一下。', finishHint: '手上有素材就打开已有文件夹，从零开始就新建项目。',
    backToChat: '回到对话', backToChatHint: '接好后回到刚才的对话，刚才那句话还在。',
    folderExpired: '刚才选的文件夹失效了，请重新选一次。', checking: '正在检查，试完就能新建或打开。',
    noneTitle: '还没有能用的 AI',
    // 一家都没用上时，最后一屏说清每一家差哪一步、给去做那一步的按钮
    noneLead: '下面按服务列出了还差什么，旁边的按钮能带你补上。',
    keyBtn: '填 API Key', loginBtn: '去登录', retryBtn: '再试一次',
    homeIdleTitle: n => '已安装 ' + n + ' 个 AI 程序，还没测试', homeIdleText: names => '电脑里装有 ' + names + '，开始后会当场逐个测试，把结果直接显示出来。', homeIdleBtn: '检测能不能用',
    // 要试一次才知道：程序用它自己登录的账号、又没有不花钱的查法（CodeBuddy Code 不填 Key 时），
    // 真试一次会花用户账号的额度：这里只说清为什么，不放会花额度的按钮
    whyUntried: title => "{title}要实际试一次才知道能不能用。".replace('{title}', title), untriedWhy: "软件看不出它有没有登录账号，可能已经登录过，也可能还需要填 CodeBuddy 的 API Key。不花钱查不出来，真试一次又会用掉一点额度，所以软件没有替你试。",
    untriedChip: "要试一次才知道", homeUntriedTitle: "还有服务要试一次才知道能不能用",
    // 首页「试一下」OpenCode 自带的免费模型时那一句；试的结果照后台的 why 说
    homeTrying: "正在检测…", homeTryFailed: "OpenCode 自带的模型这次没试通，可以稍后再试，或换用其他 AI 服务。",
    homeMissingTitle: '已测试，AI 接入还有步骤没完成', homeMissingBtn: '去完成接入',
    // 本地转写工具（可选的一块，最后一屏）。
    // 做口播的人不知道它是不是必需的、跳过会怎样、以后去哪补装，开头先说「可选」，再说以后在哪装（设置「通用」的「转写」那一节）
    // 开始下载以后用途说明一起没了，装好时只有一行灰字。用途一直留着，状态像上面接好的那几家一样用绿色「能用」，能不能先建项目单独一句
    asrName: '本地转写工具', asrOptional: '可选', asrUse: mb => mb ? '语音转写在本机完成，录音不会上传，约需下载' + mb + ' 兆。'
      : '把讲话转成文字，做字幕和剪口播都用得上。在这台电脑上转，录音不上传、不花钱。',
    asrChoice: '要做口播或加字幕可以装上，拿不准就先不装，也能直接开工。', asrLater: '以后可以在设置的「通用」里找到「转写」再装。',
    asrStarting: '正在连接，准备下载', asrSmall: '已开始下载，不到 1%', asrBackground: '可以先开项目，转写工具会在后台接着装，不用等。',
    asrGet: '下载安装', asrAgain: '重新安装',
    // 右上角「某某没装上」那一条（原来一直挂着）：点开看原因和怎么办，能稍后再说
    pillHow: '怎么办', pillHide: '收起', pillLater: '稍后再说', pillRetry: '重新下载',
    asrDone: '已经能用了，以后转写会优先用它，除非你在设置里另选了转写程序。',
    // 会说 ACP 的 AI 程序（tools/acp_seats.py）：装在用户电脑上的别家程序，用之前要用户看过完整的启动命令、自己点头
    acpPay: '装在这台电脑上的 AI 程序',
    acpTitle: t => '让 ' + t + ' 在这台电脑上运行？',
    acpLead: t => t + ' 是装在你电脑上的另一个程序，不是这个软件自带的。同意以后，它当成员干活时，软件会照下面这条命令启动它。它能读写项目文件夹里的文件、运行命令，和别的成员一样。以后这条命令有一点变化，软件会停下来再问你一次。',
    acpLoading: '正在读它的启动命令…',
    acpProgram: '要运行的程序',
    acpCommand: '完整的启动命令',
    acpEnv: '交给它的设置（不是秘密）',
    acpNoEnv: '不另外交给它别的设置。',
    acpKeys: '要你填的 API Key（只存在这台电脑上，只交给这一个程序）',
    acpNoKeys: '不用填 API Key，它用自己的登录。',
    acpYes: '同意运行',
    acpConfirmed: '你同意过了，它可以当成员。',
    acpTry: '试一下',
    acpTrying: '正在启动它试一下，最多等半分钟…',
    acpTried: (who, ver) => '它回话了：' + who + (ver ? ' ' + ver : '') + '，能用。',
    acpTriedSave: '存好了，再试一下就行。',
    // 子 Agent 并行意愿三档（设置里同一个开关 prefs 的 parallelism）：字和设置页共用，键名也一样
    par: {question: '你的 AI 额度多不多？', intro: '任务能拆分时，AI 按这个决定多愿意请帮手分头做，多请通常更耗额度，之后随时能在设置里改。',
      low: '不愿意', normal: '正常', high: '超级愿意',
      lowHint: '适合 AI 额度偏紧时，尽量少请帮手，真需要时仍可能请人分头做。',
      normalHint: '默认选项，适合 AI 额度够用时，遇到能拆分的任务会按需请帮手分头做。',
      highHint: '适合 AI 额度宽裕时，遇到能拆分的任务更愿意多请帮手，通常会更快消耗额度。',
      lowBudget: '额度偏紧', normalBudget: '额度够用', highBudget: '额度宽裕',
      later: '先保持默认', next: '保存并继续', failed: '没能保存这个档位，请稍后再试。'},
    // 认出来的已装 AI 程序怎么用、为什么用不了
    found: {
      // 认出能用的 AI 程序时说的这几句，原样给用户看
      readyTitle: '马上就能用',
      readyLead: names => names + '已经装好、登录好了，不用重新下载程序，也不用再填 API Key。',
      readyGo: n => n > 1 ? '直接用这几家' : '直接用这一家',
      ownCard: '程序里已配好你的 API Key，同意一次就能用',
      ownTitle: prog => prog + '里已有你配的 API Key，可能按用量收费，要直接用吗？',
      ownLead: prog => '同意后，软件才会照' + prog + '里的设置使用已配好的线路。这样用可能按用量收费，费用由 API Key 对应的服务商收取。',
      ownYes: '同意使用',
      ownBusy: '正在保存',
      ownFail: '没保存成功，再试一次。',
      problem: {
        slow: prog => prog + '超过 20 秒没回复，这次看不出有没有登录。',
        failed: prog => prog + '回复时出了错，这次看不出有没有登录。',
        format: prog => '软件认不出' + prog + '的回复，可能是它更新了版本，这次看不出有没有登录。'},
      problemFix: '重新检测',
      // 首页那张「还没有可用的 AI 服务」卡（renderer.js 的 drawOnboard 用 peek、useNow）：认出来有马上能用的时换成这三样
      homeTitle: '电脑上已有能用的 AI 服务',
      homeText: names => names + '已经装好、登录好了，不用重装，也不用再填 API Key。',
      homeGo: n => n > 1 ? '直接接入这几家' : '直接接入这一家',
      // 软件没认出来、用户自己指一次程序在哪（引导里正在下载它的那几屏，和设置里「在哪找过」那一节）。下面这几句原样给用户看，
      // pickOk 没有版本号时去掉版本号和它前面那个空格
      pickAsk: prog => '电脑上已经装了' + prog + '吗？',
      pickGo: '选择程序文件',
      pickBusy: '正在核对程序',
      pickOk: (prog, ver) => ver ? prog + ' ' + ver + '已认出，不用再下载。如果有正在下载的会停掉，以后优先用你选的这份。' : prog + '已认出，不用再下载。如果有正在下载的会停掉，以后优先用你选的这份。',
      pickFail: '这个文件用不了，再选一次试试。',
      // 一定要另装时，为什么不用电脑上已有的：卡片上和填 Key、登录那一屏。have 是电脑上已有的那几个程序名
      why: {
        broken: (prog, have) => '试着启动电脑上这份' + have + '没成功，需要重新装一份' + prog + '。',
        'own-first': (prog, have) => '这一家优先用自家的' + prog + '，装不上也能改用电脑上的' + have + '。',
        terms: (prog, have) => '这一家的套餐限定了能用的程序，不包括电脑上的' + have + '，所以要装' + prog + '。',
        unsupported: (prog, have) => '电脑上的' + have + '不支持这一家，需要装' + prog + '。'},
      alt: (name, prog) => '如果改选' + name + '，可以直接用电脑上的' + prog + '，不用再下载。',
      // 填 Key 那一屏的两种付费方式（接入时查实）：每一种会用哪个程序（真名）；买过套餐就选套餐，选错了扣的是账户余额
      payProgram: (prog, here) => here ? '会用电脑上已有的' + prog + '，不用下载' : '会用' + prog + '，软件会从官网装好',
      payWrong: title => '买过' + title + '套餐的请选套餐。选了按量付费会直接扣账户余额，套餐额度用不上。',
      // 后台安装那一块里，在用户电脑上找到、没有下载的那一行（和真下载装好的分开）
      foundHere: where => where ? '已在你电脑的' + where + '找到，没重新下载' : '已在你电脑上找到，没重新下载',
      justInstalled: '刚从官网下载装好',
      // 设置「AI 服务」里「软件在哪找过」那一节
      whereTitle: '软件在哪找过',
      whereSub: '这是上一次查找的结果。已经装了却没找到的，可以自己选一次。',
      whereFound: (where, via) => '在' + where + '找到，来自' + via,
      whereMissing: '没找到能用的程序',
      whereBroken: n => '还查到' + n + '，但没能启动',
      whereNone: '还没找过，打开接入引导时软件会找一遍',
      via: {own: '你自己指定的位置', remembered: '你之前选过的位置', path: '软件直接能用的命令位置', login: '系统登记的命令位置', places: '官方默认安装位置', managers: '安装工具装出来的位置', registry: '系统已安装软件列表', 'start-menu': '开始菜单里的快捷方式', bundled: '软件替你装的那一份'},
      seen: {
        zhipu: '电脑上认出了 Zcode，但它没有给别的软件接入的入口，存的 API Key 也是加密的，软件不会去读。Zcode 用的是你的智谱 API Key 或 GLM Coding Plan，填同一把 Key 就行，共用同一份额度。',
        codex: '电脑上认出了 ChatGPT 桌面版。它的聊天窗口接不了，软件用的是它带的 Codex，用 ChatGPT 账号登录就能用。'},
    },
  };
  // 后端没给原因、或者给的像程序报错时，照 code 说
  const KEY_WHY = {
    'bad-key': '这个 API Key 用不了，可能复制漏了几个字，或者在网站上已经删掉了。重新复制，或者去网站新建一个再试。',
    'wrong-kind': '这个 API Key 和选的付费方式对不上。套餐要用套餐专用的那个，按量付费用普通的那个。',
    'no-balance': 'API Key 是对的，但账户里没有余额，或者套餐没买。充值或者买好套餐再试。',
    offline: '连不上网，暂时检查不了这个 API Key。',
    unreachable: title => title + ' 那边没有回应，过几分钟再试。',
  };
  // check 回的这几种原因照界面的话说，不照后端的原话（装好了程序没登录、没填 Key 时，最后一屏和首页都要说清差哪一步）
  const CODE_WHY = {
    'no-key': title => title + ' 的 API Key 还没填。',
    'signed-out': title => title + ' 还没登录。',
    'quota-unknown': title => title + ' 的额度暂时没读到，还不确定能不能用。',
    untried: title => WORDS.whyUntried(title),
  };
  // 没装上：先说原因（后端给的那句，没给照 code 说），旁边按钮做不到的事才再说一步（旁边有「重新下载」就不写「重试一次」）
  const INSTALL_WHY = {offline: '连不上网，下载停了。', download: '下载断了。', disk: '电脑上的空间不够。', blocked: '被杀毒软件或者系统拦下了。',
    cancelled: '下载已经停下了。', busy: '软件正在后台装它，过几分钟再回来看。', unknown: '没装上，原因不明。'};
  const INSTALL_FIX = {offline: '网通了会自己接着下。', download: '', disk: '清出一些空间再重新下载。',
    blocked: root.CreatorMac ? '也可能是文件夹写不进去或程序没跑起来。可以打开「系统设置」，点「隐私与安全性」往下看，有「仍要打开」就点；没有就退出小薇重新打开再试，也可以去官网下载自己装。还不行就把这句话发给我们，或先不用这个功能。' : '在杀毒软件里放行这个程序，或者去官网下载自己装。', cancelled: '', busy: '', unknown: ''};
  // 像程序报错的原因不摆（和 routes-settings.js 同一条）
  const PROGRAM = /\[(?:Errno|WinError) ?-?\d+\]|Traceback|\b[A-Za-z_]*(?:Error|Exception)\b|(?:^|[^A-Za-z])[A-Za-z]:[\\/]|\\|\/(?:Users|home|tmp|var|private)\//;
  function human(text) { const s = String(text || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').trim(); return s && /[一-鿿]/.test(s) && !PROGRAM.test(s) ? s : ''; }
  let RETRY_MS = 4000;   // 最后一屏测一家时那边没回应，等多久自己再试（测试里改短）
  const why = (table, code, title) => { const f = table[code]; return typeof f === 'function' ? f(title) : f; };

  // ---- 后端 ----
  let override = null;
  function backend() {
    if (override) return {call: override.onboard, on: override.onOnboard};
    const c = root.creator; return c && typeof c.onboard === 'function' ? {call: c.onboard, on: typeof c.onOnboard === 'function' ? c.onOnboard : null} : null;
  }
  function available() { return !!backend(); }
  let unlisten = null;
  function listen() {
    if (unlisten) unlisten(); unlisten = null;
    const b = backend(); if (b && b.on) unlisten = b.on(onEvent);
  }
  // 会说 ACP 的 AI 程序：看启动命令、同意运行、存 API Key、试一下都走 creator.acp（shell/acp-ipc.cjs、tools/acp_seats.py），和设置「接其他 AI 程序」是同一套
  // 自定义订阅走 creator.routes（设置「订阅接入」同一个口子）；测试换成假后端上的 routes
  const CUSTOM = 'custom-route';
  function routes() { const f = override ? override.routes : root.creator && typeof root.creator.routes === 'function' ? root.creator.routes : null; return typeof f === 'function' ? f : null; }
  function acpCall(op, payload) {
    const f = override ? override.acp : root.creator && typeof root.creator.acp === 'function' ? root.creator.acp : null;
    if (typeof f !== 'function') return Promise.reject(Error('这一版还接不了这类程序。'));
    return Promise.resolve().then(() => f(op, payload || {}));
  }
  // 并行意愿：读 pref('parallelism')、用户点了才 setPref、onPref 收到别处改了跟着换（preload 的 creator.pref、setPref、onPref；测试换成假后端上的同名函数）
  const PAR = ['low', 'normal', 'high'];
  function prefApi() {
    const c = override || root.creator || {};
    return typeof c.pref === 'function' && typeof c.setPref === 'function' ? c : null;
  }
  let unPref = null;
  function listenPref() {
    if (unPref) unPref(); unPref = null;
    const c = prefApi();
    if (c && typeof c.onPref === 'function') { const off = c.onPref((key, value) => { if (key === 'parallelism') { S.par = PAR.includes(value) ? value : null; if (S.open && S.screen === 'done') draw(); } }); unPref = typeof off === 'function' ? off : null; }
  }
  // 读现在的设置，只用来标出选中的那一个；读不到、读到别的值都当没选，也不写
  async function loadPar() {
    const c = prefApi(); if (!c) return;
    let v = null; try { v = await c.pref('parallelism'); } catch (e) { v = null; }
    S.par = PAR.includes(v) ? v : null;
    if (S.open && S.screen === 'done') draw();
  }
  // 点一档只是选中；按「保存并继续」才 setPref，按「先保持默认」什么都不写（不选不覆盖旧设置）
  function pickPar(v) { if (!PAR.includes(v) || S.parBusy) return; S.parPick = v; S.parBad = false; S.focus = '.ob-par .ob-opt[data-par="' + v + '"]'; draw(); }
  async function savePar() {
    const c = prefApi(), v = S.parPick; if (!c || !PAR.includes(v) || S.parBusy) return;
    S.parBusy = true; S.parBad = false; draw();
    try { await c.setPref('parallelism', v); S.par = v; S.parPick = null; S.parClosed = true; }
    catch (e) { S.parBad = true; }
    S.parBusy = false; draw();
  }
  function keepPar() { S.parPick = null; S.parBad = false; S.parClosed = true; draw(); }
  function call(op, payload) { const b = backend(); if (!b) return Promise.reject(Error('引导还不能用。')); return Promise.resolve().then(() => b.call(op, payload)); }

  // ---- 状态 ----
  const S = {open: false, screen: 'pick', scan: null, scanning: false, scanError: '', picked: [], queue: [], later: [], at: 0,
    keys: {}, installs: {}, logins: {}, own: {}, picks: {}, done: null, from: 'first', focus: null, pillOff: false, asr: null, acp: {}, par: null, parPick: null, parBad: false, parBusy: false, parClosed: false, asking: false, also: []};
  let hooks = {};
  function reset() {
    customForm = null; S.customSaved = null;
    Object.assign(S, {screen: 'pick', scan: null, scanning: false, scanError: '', picked: [], queue: [], later: [], at: 0, keys: {}, logins: {}, own: {}, picks: {}, done: null, focus: null, pillOff: false, asr: null, acp: {}, par: null, parPick: null, parBad: false, parBusy: false, parClosed: false, asking: false, also: []});
  }
  // 用户让不让看电脑上装了哪些 AI 程序：'1' 让看，'0' 不让，没选过是 ''。以后台记的那份为准（status 的 look，新界面、设置、核心同一份）；
  // localStorage 里那份是旧版留下的，只在后台没记过时用来补上
  const LOOK = 'creator.onboard.look';
  let told;   // 后台记的回答：true、false，没答过是 null；还没读过是 undefined
  function lookKept() { try { return String(root.localStorage.getItem(LOOK) || ''); } catch (e) { return ''; } }
  function lookChoice() { return told === undefined ? lookKept() : told === null ? '' : told ? '1' : '0'; }
  function setLook(yes) { try { root.localStorage.setItem(LOOK, yes ? '1' : '0'); } catch (e) { /* 记不下来下次再问 */ } }
  // 记下回答：后台记住了才算（两套界面、核心、额度都照它），没记住就留在这一问上再点一次
  async function saveLook(yes) { await call('look', {look: yes}); told = yes; setLook(yes); peeked = null; askedDone(); }
  async function look(yes) {
    try { await saveLook(yes); } catch (e) { S.askFail = true; draw(); return; }
    S.asking = false; S.askFail = false; if (hooks.refresh) hooks.refresh(); return scan();
  }
  // 从后台读一次状态和回答。旧版只记在这个窗口里、后台没有的：「不用看」补给后台；「看」只在后台那份正是旧版写下的「看」时才补（两边对得上，他真点过），别的可能是后来改过、记录坏了，重新问一次
  async function readLook() {
    const st = await call('status');
    if (st && typeof st.look === 'boolean') { told = st.look; setLook(st.look); }
    else if (st && st.look === null && !st.checking && told === undefined && (lookKept() === '0' || lookKept() === '1' && st.unasked)) { const yes = lookKept() === '1'; try { await call('look', {look: yes}); told = yes; if (hooks.refresh) hooks.refresh(); } catch (e) { told = null; } }
    else if (st && st.look === null) told = null;
    return st;
  }
  // 打开软件以后、用户答「看不看」之前，首页别的东西（成员清单、用量）也先不去问电脑上的 AI 程序（renderer.js 等它）
  let askFirst = false, askedDone = () => {};
  const asked = new Promise(r => { askedDone = r; });
  function whenAsked() { if (lookChoice()) askedDone(); return asked; }
  const providers = () => (S.scan && S.scan.providers) || [];
  const provider = id => providers().find(p => p.id === id) || null;
  // 这一家现在选的付费方式（没选过是第一种）；付费方式可以带自己的 program 和 login（约定：智谱套餐和按量用的程序不同，MiniMax 套餐登录、按量填 Key）
  const billingOf = p => { const list = (p && p.billing) || [], st = p && S.keys[p.id]; return list.find(b => st && b.kind === st.billing) || list[0] || null; };
  const progOf = p => { const b = billingOf(p); return (b && b.program) || (p && p.program) || {}; };
  const loginOf = p => { const b = billingOf(p); return (b && b.login) || (p && p.login) || 'key'; };
  // 每种付费方式都要在程序里登录（没有一种能填 Key）的那几家
  const appOnly = p => loginOf(p) === 'app' && !((p.billing || []).some(b => (b.login || p.login) !== 'app'));
  // 一家要用户做的事：ready 什么都不用；login 为 app 的要登录；其余要填 API Key
  const needsAction = p => p && !p.ready;
  const running = j => j.stage === 'queued' || j.stage === 'download' || j.stage === 'install';
  function installing() {
    const needed = p => p && !p.ready && !progOf(p).installed;
    const wanted = S.picked.map(provider).filter(needed).map(p => progOf(p).id);
    return Object.values(S.installs).filter(j => running(j) && (!j.bg || wanted.includes(j.program)));
  }
  // 这个程序是给哪几家用的；每一行写程序名和给谁干活用（原来只写「MiniMax 用的程序」，看不出装的是什么，程序名只在鼠标提示里）
  function usedBy(program) { return S.picked.map(provider).filter(p => p && progOf(p).id === program).map(p => p.title).join('、'); }
  const label = j => { const who = usedBy(j.program); return who ? WORDS.rowName(j.title, who) : WORDS.rowNameOwn(j.title); };
  function failedInstalls() { return Object.values(S.installs).filter(j => j.stage === 'failed'); }
  function installOf(p) { const id = progOf(p).id; return id ? S.installs[id] || null : null; }
  function percent(j) {
    // 转写工具很大，收到第一批字节前后都可能长时间显示为零。
    if (j && j.program === 'asr' && j.stage === 'download' && (!j.received || j.received * 100 < j.total)) return null;
    return j && j.total ? Math.max(0, Math.min(100, Math.round(j.received / j.total * 100))) : null;
  }

  function onEvent(e) {
    if (!e || typeof e !== 'object') return;
    if (e.type === 'install' && e.program) {
      if (withdrawn.has(e.program) && !S.installs[e.program]) {
        if (e.stage !== 'queued') return;
        withdrawn.delete(e.program);
      }
      if (e.code === 'cancelled' && !S.installs[e.program]) return;   // 页面自己停掉、已经不列的那个，后端回的停下了不再摆回来
      // 页面没叫装、后端自己装的（ffmpeg 这类）记成 bg：不属于哪一家，引导里不会停掉它，小药丸只在它没装上时说
      const j = S.installs[e.program] || (S.installs[e.program] = {program: e.program, title: e.title || e.program, bg: true});
      if (e.stage === 'queued' || e.stage === 'download') j.dismissed = false;
      if (e.title) j.title = e.title;
      j.stage = e.stage;
      if (e.stage === 'download') { j.received = Number(e.received) || 0; j.total = Number(e.total) || 0; }
      if (e.stage === 'failed') { j.code = e.code || 'unknown'; j.why = human(e.why); j.fails = (j.fails || 0) + 1; } else { j.code = ''; j.why = ''; }
      if (e.stage === 'done') { markInstalled(e.program); if (hooks.refresh) hooks.refresh(); }   // 装好一个程序：首页卡和选模型列表马上重读，不等引导关掉
      changed(e.stage === 'done' || e.stage === 'failed' ? 'state' : 'progress'); return;
    } else if (e.type === 'login' && e.program) {
      if (e.signedIn) { S.logins[e.program] = 'ok'; for (const p of providers()) if (progOf(p).id === e.program && loginOf(p) === 'app') p.ready = true; if (hooks.refresh) hooks.refresh(); }   // 登录好：同上
      else S.logins[e.program] = 'error:登录没有完成，请重试。';
    } else if (e.type === 'online') {
      if (S.scan) S.scan.online = e.online;
      if (e.online) {
        // 网通了：因为断网停下的下载自己接着装，测不了的再测一次，不用用户去点（断网不算错，AF 21 章）
        for (const j of Object.values(S.installs)) if (j.stage === 'failed' && j.code === 'offline') startInstall(j.program);
        if (S.screen === 'done' && S.done && !S.done.checking && (S.open || !S.done.left) && S.done.rows.some(r => r.retry === 'check')) { goDone(); return; }
      }
    } else return;
    changed();
  }
  function markInstalled(program) {
    if (program === 'asr' && S.asr) S.asr.installed = true;
    for (const p of providers()) {
      for (const g of [p.program, ...(p.billing || []).map(b => b.program)]) if (g && g.id === program) g.installed = true;
      if (progOf(p).id === program && loginOf(p) === 'key' && S.keys[p.id] && S.keys[p.id].state === 'ok') p.ready = true;
    }
  }
  // kind 是 progress 时只换进度那一块（下载进度一秒几次，整屏重画会把正在贴的 API Key 框的光标弄丢）；别的变化整屏重画
  function changed(kind) {
    if (S.open && S.screen === 'wait' && !installing().length) afterKeys();
    else if (S.open && kind === 'progress') { if (S.screen === 'done') draw(); else patchInstalls(); }   // 最后一屏上本机转写那一块也在走进度，那一屏没有输入框，整屏重画不丢东西
    else if (S.open) draw();
    drawPill();
    if (root.CreatorTour && root.CreatorTour.installsChanged) root.CreatorTour.installsChanged();
    if (hooks.changed) hooks.changed();
    for (const f of listeners) { try { f(kind); } catch (e) { /* 别处的画面出错不拖住引导 */ } }
  }
  const listeners = [];

  // ---- 流程 ----
  async function scan() {
    if (askFirst && !lookChoice()) { S.asking = true; draw(); return; }   // 没问过就不找：首页各个入口、「回到引导」都走这里（后台也照记下的回答挡一道）
    S.scanning = true; S.scanError = ''; draw();
    try {
      S.scan = await call('scan', S.also.length ? {also: S.also.slice()} : {}); S.asr = S.scan && S.scan.asr && typeof S.scan.asr === 'object' ? S.scan.asr : null;
      // 自定义订阅：中转站、自己开通的 API，只填地址和 Key；和设置「订阅接入」同一套入口（ui/custom-route.js）
      if (S.scan && Array.isArray(S.scan.providers) && root.CreatorCustomRoute && routes() && !S.scan.providers.some(p => p.id === CUSTOM))
        S.scan.providers.push({id: CUSTOM, title: root.CreatorCustomRoute.W.cardName || root.CreatorCustomRoute.W.title, login: 'custom', billing: [], ready: false, program: {id: CUSTOM, installed: true}});
    }
    catch (e) { S.scan = null; S.scanError = human(e && e.message) || WORDS.scanFail; }
    S.scanning = false;
    // 已经能用的先勾上：已有程序都登录好的人直接按「开始用」
    if (S.scan && !S.picked.length) S.picked = providers().filter(p => p.ready).map(p => p.id);
    draw();
  }
  function toggle(id) {
    const p = provider(id);
    if (p && p.look && !p.ready) return lookOne(id);
    const i = S.picked.indexOf(id); if (i >= 0) S.picked.splice(i, 1); else S.picked.push(id);
    S.focus = '.ob-card[data-provider="' + id + '"]';   // 整屏重画以后焦点回到刚点的那张卡
    draw();
  }
  // Claude、ChatGPT、Gemini 还用不了的卡：用户点了才看这一个程序，能用了就选上
  async function lookOne(id) {
    if (!S.also.includes(id)) S.also.push(id);
    S.focus = '.ob-card[data-provider="' + id + '"]';
    await scan();
    const p = provider(id);
    if (p && p.ready && !S.picked.includes(id)) S.picked.push(id);
    draw();
  }
  // 选好了：要装的程序马上开始装（同一个程序只装一次），已经不要的停掉；要填 Key、要登录的排成一队，一家一屏
  async function confirmPick() {
    const chosen = S.picked.map(provider).filter(Boolean);
    ensureInstalls();
    // 只能在程序里登录的那几家，程序还没装好时排到装完以后，先不挡着别的；装的那几分钟照样能看教程
    const todo = chosen.filter(needsAction);
    S.queue = todo.filter(p => !appOnly(p) || progOf(p).installed).map(p => p.id);
    S.later = todo.filter(p => appOnly(p) && !progOf(p).installed).map(p => p.id); S.at = 0;
    if (S.queue.length) { S.screen = 'key'; draw(); } else afterKeys();
  }
  // 选上的每一家照它现在的付费方式要哪个程序：没装的装上（同一个程序只装一次），没人要了的停掉（换了付费方式也走这里）
  const withdrawn = new Set();
  function stopInstall(id) {
    const job = S.installs[id];
    if (!job || job.bg || job.stage === 'done') return;
    withdrawn.add(id);
    delete S.installs[id];
    if (running(job)) call('cancel-install', {program: id}).catch(() => {});
  }
  function ensureInstalls() {
    const chosen = S.picked.map(provider).filter(p => p && !p.ready);
    const want = new Set(chosen.filter(p => !progOf(p).installed).map(p => progOf(p).id).filter(Boolean));
    for (const id of Object.keys(S.installs)) if (!want.has(id)) stopInstall(id);
    for (const id of want) startInstall(id, chosen.find(p => progOf(p).id === id));
  }
  async function startInstall(program, p) {
    const j = S.installs[program];
    if (j && (running(j) || j.stage === 'done')) return;
    withdrawn.delete(program);
    const started = S.installs[program] = {program, title: (p && progOf(p).title) || (j && j.title) || (program === 'asr' ? '本地转写工具' : program), stage: 'queued', manual: !!(j && j.manual), bg: program === 'asr' || (!!(j && j.bg) && !p)};   // 本机转写是可选的：不算在引导要装的程序里
    changed('state');
    try {
      const r = await call('install', {program});
      if (S.installs[program] !== started) return;
      if (r && r.already) { Object.assign(S.installs[program], {stage: 'done', found: true, where: typeof r.where === 'string' ? r.where : ''}); markInstalled(program); changed(); }
    } catch (e) {
      if (S.installs[program] !== started) return;
      Object.assign(S.installs[program], {stage: 'failed', code: 'unknown', why: human(e && e.message)}); changed();
    }
  }
  // 「去官网下载」：自己装好以后按钮改叫「装好了，再找一次」（同一个 install，装好了的后端回 already）
  function manual(program) { const j = S.installs[program]; if (j) j.manual = true; call('open', {program}).catch(() => {}); draw(); }
  function nextInQueue() {
    if (S.at < S.queue.length - 1) { S.at++; draw(); return; }
    afterKeys();
  }
  function skipProvider() {
    const id = S.queue[S.at], prog = progOf(provider(id)).id; S.picked = S.picked.filter(x => x !== id);
    if (S.keys[id]) delete S.keys[id];
    // 这家不接了：它要的程序别的选上的也不用，就停掉下载
    if (!S.picked.some(x => progOf(provider(x)).id === prog)) stopInstall(prog);
    S.queue.splice(S.at, 1);
    if (S.at < S.queue.length) draw();
    else if (!S.picked.length) { S.screen = 'pick'; draw(); }   // 一家都不剩了：回到选哪几家，不去最后一屏说「还没有能用的 AI」
    else afterKeys();
  }
  // 「这家先不接」写去向：后面还有就是接下一家，一家都不剩就是回去重选
  function skipWords() {
    if (S.at < S.queue.length - 1) return '不接这家，接下一家';
    return S.picked.length > 1 ? '不接这家' : '不接这家，回去重选';
  }
  function skipBtn() { const b = btn('btn', skipWords(), () => skipProvider()); b.title = WORDS.skipOneTip; return b; }
  // 「返回重选」给一个明确的入口（步骤名看不出能不能点）：回到选哪几家，选过的照旧勾着，填过的 Key 留着
  function backBtn() { return btn('ob-link ob-back', '返回重选', () => { S.screen = 'pick'; S.focus = '.ob-card'; draw(); }); }
  function withBack(col) { const a = Array.from(col.children).filter(n => n.classList && n.classList.contains('ob-acts')).pop(); if (a) a.insertBefore(backBtn(), a.children[0] || null); }
  function afterKeys() {
    if (installing().length) { S.screen = 'wait'; draw(); return; }
    // 装完了：排在后面的登录（程序装好了的）现在做；没装上的留给最后一屏说
    const later = (S.later || []).filter(id => { const p = provider(id); return p && progOf(p).installed && !p.ready && S.picked.includes(id); });
    S.later = [];
    if (later.length) { S.queue = later; S.at = 0; S.screen = 'key'; draw(); return; }
    goDone();
  }
  async function saveKey(p, billing, key, unverified) {
    const k = String(key || '').trim(), st = S.keys[p.id] = Object.assign(S.keys[p.id] || {}, {billing});
    if (!k) { st.state = 'error'; st.msg = WORDS.keyEmpty; st.code = 'empty'; S.focus = '.ob-input'; draw(); return; }
    st.state = 'checking'; st.msg = ''; st.code = ''; draw();
    let r;
    try { r = await call('key', Object.assign({provider: p.id, billing, key: k}, unverified ? {unverified: true} : {})); }
    catch (e) { r = {ok: false, code: 'unknown', why: human(e && e.message) || '没存下来，再试一次。'}; }
    if (S.keys[p.id] !== st || st.billing !== billing) return;
    if (r && r.ok) {
      // 没测：是没网时用户自己选的先存下，还是后端说这家没有不花钱的测法，说法不一样
      st.state = 'ok'; st.msg = !r.unverified ? WORDS.keyOk : unverified ? (st.was === 'unreachable' ? WORDS.keyLaterUnreach : WORDS.keyLater) : WORDS.keyUntested; st.code = r.unverified ? 'later' : '';
      // Key 对、存好了，但后端还有话要说（套餐这段时间的额度用完了、几点恢复，code 是 used-up；账户没余额，code 是 no-balance）：照原话摆，黄色
      if (human(r.why)) { st.msg = human(r.why); st.code = r.code || 'note'; }
      if (progOf(p).installed) p.ready = true;
    } else {
      st.state = 'error'; st.code = (r && r.code) || 'unknown'; st.was = st.code;
      st.msg = human(r && r.why) || why(KEY_WHY, st.code, p.title) || '没存下来，再试一次。';
      // 出错时焦点回到框里、全选，直接贴新的；没网不算填错，不选
      if (st.code !== 'offline') S.focus = '.ob-input';
    }
    draw();
  }
  async function login(p) {
    const id = progOf(p).id;
    S.logins[id] = 'opening'; draw();
    try { await call('login', {program: id}); if (S.logins[id] === 'opening') S.logins[id] = 'opened'; }
    catch (e) { S.logins[id] = 'error:' + (human(e && e.message) || '没打开，再试一次。'); }
    draw();
  }
  // 登录窗口那边登好了、后端没发 login 事件时的兜底（DOET 5 章）：用户说登好了，就试一次这家能不能用
  function checkChoice(provider,billing) {
    return call('check',billing ? {provider,billing} : {provider});
  }
  async function loginCheck(p) {
    const id = progOf(p).id;
    S.logins[id] = 'checking'; draw();
    const st=S.keys[p.id];
    let r = null; try { r = await checkChoice(p.id,st?.billing); } catch (e) { r = null; }
    if (st!==S.keys[p.id]) return;
    if (r && r.ok) { S.logins[id] = 'ok'; p.ready = true; } else S.logins[id] = 'notyet';
    draw();
  }
  // 最后一屏：每家试一次能不能用，能用的设成新项目的默认一组
  async function goDone() {
    S.screen = 'done';
    loadPar();
    const chosen = S.picked.map(provider).filter(Boolean);
    S.done = {checking: true, rows: chosen.map(p => ({id: p.id, title: p.title, state: 'checking', why: ''})), team: null, applyError: ''};
    draw();
    const me = S.done;
    const billings=Object.fromEntries(me.rows.filter(r=>S.keys[r.id]?.billing).map(r=>[r.id,S.keys[r.id].billing]));
    await Promise.all(me.rows.map(async row => {
      const p = provider(row.id);
      const saved = row.id === CUSTOM && S.customSaved;
      const need = saved && (saved.fix && saved.fix.kind === 'install' ? saved.fix.program : saved.program_ready === false && saved.install);
      const j = need ? S.installs[need] : installOf(p);
      if (j && j.stage === 'failed') { row.state = 'failed'; row.why = WORDS.rowNotInstalled(j.title || progOf(p).title || '') + installLine(j); row.retry = 'install'; row.program = j.program; return; }
      if (row.id === CUSTOM) {
        if (saved && (!need || (j && j.stage === 'done')) && !(saved.program_ready === false && !need)) row.state = 'ok';
        else { row.state = 'failed'; row.why = need ? WORDS.rowNotInstalled(need) : root.CreatorCustomRoute.W.failUnknown; row.retry = need ? 'install' : 'key'; row.program = need; }
        return;
      }
      try {
        let r = await checkChoice(row.id,billings[row.id]);
        // 那边一时没回应、网断了一下：过几秒自己再试一次，再不行才说没用起来（网络时断时续时，不然最后一屏会一下就说「还没有能用的 AI」）
        for (let again = 0; again < 2 && r && !r.ok && (r.code === 'unreachable' || r.code === 'offline'); again++) {
          await new Promise(done => root.setTimeout(done, RETRY_MS));
          r = await checkChoice(row.id,billings[row.id]);
        }
        // 能用：unverified（只有花钱才问得出，一次都没问）显示已存好、第一次干活时再确认的提示；额度用完（used-up）、没余额（no-balance）照后台那句说，Key 照样算接好
        if (r && r.ok) { row.state = 'ok'; row.unverified = !!r.unverified; row.note = r.code === 'used-up' || r.code === 'no-balance' ? human(r.why) : ''; return; }
        // 要试一次才知道（后台 check 回 code untried）：不算没用上、也不算能用；只说为什么，按钮只给不花钱的那条路（这家能填 Key 时给「填 API Key」）
        if (r && r.code === 'untried') {
          row.state = 'untried'; row.code = 'untried'; row.why = WORDS.whyUntried(row.title) + (human(r.why) || WORDS.untriedWhy);
          row.retry = p && (p.billing || []).some(b => b && b.kind) ? 'key' : ''; return;
        }
        row.state = 'failed'; row.code = (r && r.code) || '';
        row.why = (CODE_WHY[row.code] && CODE_WHY[row.code](row.title)) || human(r && r.why) || why(KEY_WHY, r && r.code, row.title) || '试着用了一次，没成功。';
        // 没网、那边没回应：不是 Key 的错，只给「再试一次」（网通了自己再试）；别的让用户重填或重新登录
        // 没网、那边没回应：只给再试一次；程序没装好：重新下载；还没登录：重新登录；别的：重填 Key
        const code = r && r.code;
        // own-key（程序里配的是你自己的 API Key，要点头一次）：走「登录」那条路回到这一家那一屏，在那一屏问同意
        row.retry = code === 'offline' || code === 'unreachable' || code === 'quota-unknown' ? 'check' : code === 'no-program' ? 'install' : code === 'own-key' || code === 'signed-out' || (p && loginOf(p) === 'app' && code !== 'no-key') ? 'login' : 'key';
        if (row.retry === 'install') row.program = progOf(p).id;
      } catch (e) { row.state = 'failed'; row.why = human(e && e.message) || '试着用了一次，没成功。'; row.retry = 'check'; }
    }));
    if (me !== S.done) return;
    const ok = me.rows.filter(r => r.state === 'ok' && r.id !== CUSTOM).map(r => r.id);
    if (ok.length) {
      try { const r = await call('apply', {providers: ok,billings}); me.team = (r && Array.isArray(r.team)) ? r.team : []; me.note = human(r && r.note); }
      catch (e) { me.applyError = human(e && e.message) || '新项目的成员没改成，可以在设置的「AI 服务」里改。'; }
    }
    me.checking = false;
    if (me === S.done) draw();
  }
  function retryRow(row) {
    const p = provider(row.id); if (!p) return;
    if (row.retry === 'install') { startInstall(row.program || progOf(p).id, row.id === CUSTOM ? null : p); S.screen = 'wait'; draw(); return; }
    if (row.retry === 'check') { goDone(); return; }
    // 重填、重新登录：把上一次的结果清掉，框能填、按钮能按（原来回到的那屏还写着「能用，已经存好了」，框是灰的）
    if (S.acp[p.id]) S.acp[p.id] = {};
    const st = S.keys[p.id]; S.keys[p.id] = {billing: st ? st.billing : ((p.billing || [])[0] || {}).kind || 'metered'};
    delete S.logins[progOf(p).id];
    S.queue = [p.id]; S.at = 0; p.ready = false; S.screen = 'key'; draw();
  }

  // ---- 画 ----
  let layer = null, body = null, stepsEl = null, skipEl = null, footEl = null;
  // 中文和英文、数字之间留一个空格，中文和中文之间不留（「填智谱 GLM 的 API Key」，名字是拼进去的，拼的地方不管空格）
  function sp(t) { return String(t).replace(/([一-鿿])\s+(?=[一-鿿])/g, '$1').replace(/([一-鿿])(?=[A-Za-z0-9])/g, '$1 ').replace(/([A-Za-z0-9%])(?=[一-鿿])/g, '$1 '); }
  function h(tag, cls, text) { const n = doc.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = sp(text); return n; }
  function btn(cls, text, on) { const b = h('button', cls, text); b.type = 'button'; if (on) b.onclick = on; return b; }
  function mono(title) { const m = h('span', 'ob-mono', String(title || '?').trim().slice(0, 1).toUpperCase()); m.setAttribute('aria-hidden', 'true'); return m; }
  function stepIndex() { return S.screen === 'done' && S.done && !S.done.checking && S.done.rows.some(r => r.state === 'ok') ? 3 : {pick: 0, key: 1, wait: 2, done: 2}[S.screen] || 0; }
  // 引导、教程开着时底下的页面点不到、Tab 也走不进去；标题栏照旧能最小化、关窗口
  function cover(on) { for (const sel of ['.rail', '.content']) { const n = doc.querySelector && doc.querySelector(sel); if (n) n.inert = !!on; } }

  function mount() {
    if (layer) return;
    layer = h('div', 'ob-layer'); layer.id = 'ob-layer';
    layer.setAttribute('role', 'dialog'); layer.setAttribute('aria-modal', 'true'); layer.setAttribute('aria-labelledby', 'ob-title');
    const top = h('div', 'ob-top'); stepsEl = h('ol', 'ob-steps');
    skipEl = btn('ob-skip', WORDS.skip, () => close('skipped')); skipEl.id = 'ob-skip'; skipEl.title = WORDS.skipTip;
    top.append(stepsEl, skipEl);
    body = h('div', 'ob-body');
    // 每一屏的按钮固定在引导最下面一条里：上面出了「正在检查」、成员名单、找完的卡片时，按钮不跟着往下跳。
    // 上面的内容怎么变、变多高，这一条都不动
    footEl = h('div', 'ob-foot');
    layer.append(top, body, footEl);
    // Esc 跳过；焦点在 API Key 框里时不跳，免得想清掉框里的字时把整个引导关掉
    layer.onkeydown = ev => { if (ev.key === 'Escape' && !S.done?.opening && !(ev.target && ev.target.tagName === 'INPUT')) { ev.preventDefault && ev.preventDefault(); close('skipped'); } };
    (doc.body || doc.documentElement).append(layer);
  }
  function drawSteps() {
    const at = stepIndex();
    stepsEl.replaceChildren(...STEPS.map((t, i) => {
      const li = h('li', i < at ? 'done' : i === at ? 'now' : 'later');
      if (i === at) li.setAttribute('aria-current', 'step');
      li.append(h('i', null, String(i + 1)), h('span', null, t)); return li;
    }));
    skipEl.classList.toggle('hidden', S.screen === 'done');   // 最后一屏没什么可跳过的
  }
  let lastKey = '';
  function draw() {
    if (!S.open || !layer) return;
    drawSteps();
    const col = h('div', 'ob-col ob-' + S.screen); col.dataset.screen = S.screen;
    ({pick: drawPick, key: drawKey, wait: drawWait, done: drawDone}[S.screen] || drawPick)(col);
    // 下载进度跟着每一屏；等装的那一屏在正文里，最后一屏不摆（没装上的那家在它那一行里说原因和怎么办）
    const foot = S.screen === 'wait' || S.screen === 'done' ? null : drawInstalls(); if (foot) col.append(foot);
    const typing = doc.activeElement && doc.activeElement.classList && doc.activeElement.classList.contains('ob-input');
    const bar = Array.from(col.children).filter(n => n.classList && n.classList.contains('ob-acts')).pop() || null;
    if (bar) bar.remove();
    const footIn = h('div', 'ob-foot-in'); if (bar) footIn.append(bar);
    body.replaceChildren(col); footEl.replaceChildren(footIn);
    // 焦点：点了卡片、Key 出错时放回指定的那个；换了一屏放到这一屏要按的那个上；同一屏重画时原来在 API Key 框里打字的放回框里
    const key = S.screen + ':' + S.at, input = col.querySelector('.ob-input');
    const want = S.focus ? col.querySelector(S.focus) || footEl.querySelector(S.focus) : null; S.focus = null;
    if (want && want.focus) { want.focus(); if (want.select && want.value) want.select(); }
    else if (key !== lastKey) { const f = Array.from(col.querySelectorAll('h1, button, input')).concat(Array.from(footEl.querySelectorAll('button'))).find(n => n.dataset && n.dataset.focus); if (f && f.focus) f.focus(); }
    else if (typing && input && !input.disabled && input.focus) input.focus();
    lastKey = key;
  }
  function patchInstalls() {
    const old = body && body.querySelector('.ob-installs'), next = drawInstalls();
    if (old && next) old.replaceWith(next); else draw();
  }
  function head(col, title, lead) {
    const t = h('h1', 'ob-h', title); t.id = 'ob-title'; col.append(t);
    if (lead) col.append(h('p', 'ob-lead', lead));
  }
  function acts(col, primary, ...others) { return actsWith(col, '', primary, ...others); }
  // note：按钮左边那一句（点了会发生什么），放在页脚里，和按钮一起不动
  function actsWith(col, note, primary, ...others) {
    const a = h('div', 'ob-acts');
    if (note) a.append(h('span', 'ob-acts-note', note));
    for (const o of others) if (o) a.append(o);
    if (primary) { primary.dataset.focus = '1'; a.append(primary); }
    col.append(a); return a;
  }
  function offlineNote(col) {
    if (!S.scan || S.scan.online !== false) return;
    const n = h('div', 'ob-note warn'); n.setAttribute('role', 'status');
    n.append(h('span', null, WORDS.offline), btn('btn sm', '再试一次', () => scan()));
    col.append(n);
  }

  function payWords(p) {
    const list = p.billing || [], kinds = list.map(b => b.kind);
    if (loginOf(p) === 'acp') return WORDS.acpPay;
    if (loginOf(p) === 'custom') return (root.CreatorCustomRoute && root.CreatorCustomRoute.W.cardPay) || root.CreatorCustomRoute.W.lead;
    if (!list.length) return '用它自己的账号登录';
    if (kinds.includes('plan') && kinds.includes('metered')) return '套餐或按量付费';
    // 只有一种：套餐写它的名字。名字不是这一家时写清要的是哪家的 API Key
    if (kinds[0] !== 'plan') return '按量付费';
    const name = list[0].name || '套餐';
    return !name.includes(p.title) && (list[0].login || p.login) !== 'app' ? '用 ' + name + '的 API Key' : name;
  }
  // 卡片最下面那一行：这台电脑上有没有它要的程序、还要做什么
  function statusWords(p) {
    const g = progOf(p);
    // 写程序真名（盖过原来「不写程序名」的做法）；程序名缺时退回原来的说法
    if (p.ready) return ['ok', '这台电脑上已经能用'];
    if (p.look && WORDS.lookCard[p.look]) return [p.look === 'unseen' ? 'plain' : 'warn', WORDS.lookCard[p.look](g.title || p.title)];
    if (loginOf(p) === 'acp') return ['plain', '用之前要你看一眼它的启动命令，点头同意'];
    if (loginOf(p) === 'custom') return ['plain', (root.CreatorCustomRoute && root.CreatorCustomRoute.W.cardStatus) || ''];
    const b = billingOf(p) || {};
    if (b.ownKey) return ['plain', WORDS.found.ownCard];
    if (b.problem && WORDS.found.problem[b.problem]) return ['warn', WORDS.found.problem[b.problem](g.title || p.title)];
    if (g.installed) return ['plain', WORDS.cardHas(g.title || '它用的程序', appOnly(p) ? '登录以后就能用' : '填好 API Key 就能用')];
    const why = whyLine(g);
    return ['plain', WORDS.cardGet(g.title || '它用的程序', g.sizeMB) + (why ? '。' + why : '')];
  }
  // 剪片实测只标在相应的接入方式上。准备就绪和是否选中仍看本机扫描结果。
  const runs = new Map([
    ['deepseek', 'DeepSeek 官方 V4.1 Flash 实测跑通，完整剪出竖屏成片。'],
    ['minimax', 'MiniMax M4 实测同类任务，也剪出了竖屏成片。'],
    ['zhipu', 'GLM经OpenCode剪出成片，中途卡住需人工处理，没独立跑完。'],
    ['claude', 'Claude Opus 实测同类任务，也剪出了竖屏成片。'],
    ['agy', '4 Neon在Antigravity实测剪完了一条视频。']
  ]);
  function drawPick(col) {
    if (S.asking) {
      head(col, WORDS.lookAsk, WORDS.lookLead);
      if (S.askFail) { const n = h('div', 'ob-note warn'); n.setAttribute('role', 'alert'); n.append(h('span', null, WORDS.lookFail)); col.append(n); }
      acts(col, btn('btn accent', WORDS.lookYes, () => look(true)), btn('btn', WORDS.lookNo, () => look(false))); return;
    }
    head(col, WORDS.pickTitle, WORDS.pickLead);
    if (S.scanning || (!S.scan && !S.scanError)) {
      const r = h('p', 'ob-status ob-scanning'); r.setAttribute('role', 'status'); r.append(h('span', 'ob-spin'), h('span', null, WORDS.scanning)); col.append(r);
      // 找的时候先摆几张空卡占住位置，找完换成真卡片，下面的东西不跟着往下跳
      const ghost = h('div', 'ob-grid ob-ghost'); ghost.setAttribute('aria-hidden', 'true');
      for (let i = 0; i < 4; i++) ghost.append(h('span', 'ob-card'));
      col.append(ghost);
      const go = btn('btn accent', '下一步'); go.disabled = true; actsWith(col, WORDS.pickNone, go); return;
    }
    if (S.scanError) {
      const n = h('div', 'ob-note warn'); n.setAttribute('role', 'alert'); n.append(h('span', null, S.scanError)); col.append(n);
      acts(col, btn('btn accent', WORDS.rescan, () => scan())); return;
    }
    offlineNote(col);
    if (lookChoice() === '0') { const again = h('div', 'ob-alt'); again.append(btn('ob-link', WORDS.lookAgain, () => look(true))); col.append(again); if (S.askFail) { const n = h('div', 'ob-note warn'); n.setAttribute('role', 'alert'); n.append(h('span', null, WORDS.lookFail)); col.append(n); } }
    drawFound(col);
    const grid = h('div', 'ob-grid'); grid.setAttribute('role', 'group'); grid.setAttribute('aria-labelledby', 'ob-title');
    const list = providers().slice().sort((a, b) => Number(b.id === 'deepseek') - Number(a.id === 'deepseek'));
    for (const p of list) {
      const on = S.picked.includes(p.id), card = btn('ob-card' + (on ? ' on' : ''), null, () => toggle(p.id));
      card.dataset.provider = p.id; card.setAttribute('role', 'checkbox'); card.setAttribute('aria-checked', String(on));
      const st = statusWords(p), top = h('span', 'ob-card-top');
      top.append(mono(p.title), h('span', 'ob-card-name', p.title));
      top.append(h('span', 'ob-check'));
      const meta = h('span', 'ob-card-meta');
      meta.append(h('span', 'ob-card-pay', payWords(p)), h('span', 'ob-card-st ' + st[0], st[1]));
      card.append(top, meta, h('span', 'ob-run' + (runs.has(p.id) ? '' : ' untested'), runs.get(p.id) || '整条剪片流程还没实测过。'));
      if (WORDS.cardNote[p.id]) card.append(h('span', 'ob-seen', WORDS.cardNote[p.id]));
      // 这台电脑上装着、但接不了的桌面软件（如 Zcode），挂在能走通的这一家上，当场说为什么、怎么办
      if ((p.seen || []).length && WORDS.found.seen[p.id]) card.append(h('span', 'ob-seen', WORDS.found.seen[p.id]));
      if (p.id === 'deepseek') card.append(h('span', 'ob-run-note', '实测不是保证，也会超时或剪错。交齐文件不代表质量，成片请自己看一遍。'));
      grid.append(card);
    }
    col.append(grid);
    drawDesktop(col, list);
    if (!list.some(p => p.id === 'deepseek') && list.some(p => runs.has(p.id))) col.append(h('p', 'ob-muted', '实测不是保证，任务不同结果也会变，成片请自己复核。'));
    const chosen = S.picked.map(provider).filter(Boolean), allReady = chosen.length && chosen.every(p => p.ready);
    const go = btn('btn accent', !chosen.length || allReady ? '下一步' : chosen.length === 1 ? '接入 ' + chosen[0].title : '接入这 ' + chosen.length + ' 家', () => confirmPick());
    go.disabled = !chosen.length;
    actsWith(col, pickNote(chosen, allReady), go);
  }
  // 认出了但接不了的桌面软件：挂在卡上说过的（Zcode、ChatGPT 桌面版）不重复，其余列在这里，不装作没看见
  function drawDesktop(col, cards) {
    const said = new Set(cards.filter(p => WORDS.found.seen[p.id]).flatMap(p => (p.seen || []).map(x => x.id)));
    const list = ((S.scan && S.scan.programs) || []).filter(x => x && x.usable === false && !said.has(x.id));
    if (!list.length) return;
    const box = h('div', 'ob-desk'); box.setAttribute('role', 'note');
    box.append(h('p', 'ob-desk-title', WORDS.deskTitle), h('p', 'ob-desk-lead', WORDS.deskLead));
    const ul = h('ul', 'ob-desk-list');
    for (const x of list) ul.append(h('li', null, x.title + '：' + (WORDS.desk[x.id] || WORDS.deskOther)));
    box.append(ul); col.append(box);
  }
  // 按钮旁边那一句：点了会发生什么（要下载哪几家的程序、多大）
  function pickNote(chosen, allReady) {
    if (!chosen.length) return WORDS.pickNone;
    if (allReady) return WORDS.pickReady;
    const get = chosen.filter(p => !p.ready && !progOf(p).installed), seen = new Set();
    let mb = 0; for (const p of get) { const g = progOf(p); if (g.id && !seen.has(g.id)) { seen.add(g.id); mb += Number(g.sizeMB) || 0; } }
    const todo = chosen.some(p => !p.ready && loginOf(p) === 'app') ? '填 API Key 或登录' : chosen.every(p => p.ready || loginOf(p) === 'acp') ? '看一眼它的启动命令、点头同意' : '填 API Key';
    if (!get.length) return '下一步请你' + todo + '。';
    const names = [...new Set(get.map(p => progOf(p).title).filter(Boolean))];
    return WORDS.pickGet(names.length ? names.join('、') : get.map(p => p.title).join('、'), mb, todo);
  }

  function drawKey(col) {
    const p = provider(S.queue[S.at]); if (!p) { afterKeys(); return; }
    if (S.queue.length > 1) col.append(h('div', 'ob-count', '第 ' + (S.at + 1) + ' 家，共 ' + S.queue.length + ' 家'));
    const st = S.keys[p.id] || (S.keys[p.id] = {billing: ((p.billing || [])[0] || {}).kind || 'metered'});
    // 在程序里登录的付费方式，也给一个改填 API Key 的口子（有的人只有套餐的 Key）
    const app = loginOf(p) === 'app' && !st.useKey;
    if (loginOf(p) === 'acp') { drawAcp(col, p); withBack(col); return; }
    if (loginOf(p) === 'custom') { drawCustom(col, p); withBack(col); return; }
    if (app && (billingOf(p) || {}).ownKey) { drawOwnKey(col, p); withBack(col); return; }
    if (app) head(col, '登录 ' + p.title, WORDS.appLead(p.title, progOf(p).title || p.title)); else head(col, '填 ' + p.title + ' 的 API Key', WORDS.keyLead(p.title));
    payChooser(col, p, st);
    if (p.id === 'codebuddy' && WORDS.cardNote.codebuddy) { const n = h('div', 'ob-note warn'); n.setAttribute('role', 'note'); n.append(h('span', null, WORDS.cardNote.codebuddy)); col.append(n); }
    if (app) drawLogin(col, p); else drawKeyField(col, p, st);
    pickRow(col, p);
    withBack(col);
  }
  // 两种付费方式时让选；换了付费方式，它要的程序跟着换（ensureInstalls）
  function payChooser(col, p, st) {
    const one = (p.billing || []).length === 1 ? p.billing[0] : null;
    // 只有一种付费方式、名字又不是这一家：说一句要的是哪家的 Key
    if (one && one.kind === 'plan' && one.name && !String(one.name).includes(p.title)) { col.append(h('p', 'ob-muted ob-pay-other', WORDS.payOther(p.title, one.name))); return; }
    if ((p.billing || []).length > 1) {
      const asks = loginOf(p) === 'app' && !st.useKey ? WORDS.payLabelApp : WORDS.payLabel;
      const fs = h('div', 'ob-pay'); fs.setAttribute('role', 'radiogroup'); fs.setAttribute('aria-label', asks);
      fs.append(h('div', 'ob-label', asks));
      const row = h('div', 'ob-pay-row');
      for (const b of p.billing) {
        const on = st.billing === b.kind, o = btn('ob-opt' + (on ? ' on' : ''), null, () => { if (st.billing !== b.kind) { S.keys[p.id] = {billing:b.kind}; p.ready=false; S.focus = '.ob-opt[data-billing="' + b.kind + '"]'; ensureInstalls(); draw(); } });
        o.dataset.billing = b.kind; o.setAttribute('role', 'radio'); o.setAttribute('aria-checked', String(on));
        o.append(h('span', 'ob-opt-name', b.kind === 'plan' ? (/套餐/.test(b.name || '') ? b.name : '套餐（' + (b.name || '') + '）') : '按量付费'), h('span', 'ob-opt-desc', b.kind === 'plan' ? WORDS.plan : WORDS.metered));
        if (b.kind === 'plan' && /coding/i.test(b.name || '')) o.append(h('span', 'ob-opt-desc', WORDS.planCoding));
        if ((b.login || p.login) === 'app') o.append(h('span', 'ob-opt-desc', WORDS.payApp));
        if (b.program && b.program.title) o.append(h('span', 'ob-opt-desc ob-opt-prog', WORDS.found.payProgram(b.program.title, !!b.program.installed)));   // 这一种用哪个程序
        row.append(o);
      }
      fs.append(row);
      const kinds = p.billing.map(b => b.kind);
      if (kinds.includes('plan') && kinds.includes('metered')) fs.append(h('div', 'ob-muted ob-pay-wrong', WORDS.found.payWrong(p.title)));   // 买了套餐却选了按量：请求打普通地址、扣余额，套餐白费
      fs.append(h('div', 'ob-muted ob-pay-note', WORDS.payNote(p.title))); col.append(fs);
    }
  }
  function drawKeyField(col, p, st) {
    const get = h('div', 'ob-get');
    get.append(btn('btn sm', '去 ' + p.title + ' 的网站拿 API Key', () => call('open', {provider: p.id, billing: st.billing}).catch(() => {})), h('span', 'ob-muted', st.billing === 'metered' ? WORDS.keyHintMetered : WORDS.keyHint));
    const cost = st.billing === 'metered' && Object.hasOwn(WORDS.keyCost, p.id) ? h('p', 'ob-muted', WORDS.keyCost[p.id]) : null;
    const last = S.at >= S.queue.length - 1;
    // 存好了：框收起来，只说存好了、给一个换的口子（存好以后整排圆点和「显示」还在，共享屏幕时可能被显示出来）
    if (st.state === 'ok') {
      const done = h('div', 'ob-saved'); done.append(h('span', 'ob-saved-text', WORDS.keySaved));
      done.append(btn('ob-link', '换一个 API Key', () => { Object.assign(st, {state: '', msg: '', code: '', draft: ''}); p.ready = false; S.focus = '.ob-input'; draw(); }));
      col.append(done);
      const n = h('p', 'ob-status ' + (st.code === 'used-up' || st.code === 'no-balance' || st.code === 'note' ? 'warn' : 'ok'), st.msg); n.setAttribute('role', 'status'); col.append(n);
      acts(col, btn('btn accent', last ? '下一步' : '下一家', () => nextInQueue()));
      return;
    }
    const field = h('label', 'ob-field'); field.append(h('span', 'ob-label', 'API Key'));
    const bad = st.state === 'error' && st.code !== 'offline';
    const input = h('input', 'ob-input' + (bad ? ' bad' : '')); input.type = 'password'; input.placeholder = '粘贴 API Key'; input.autocomplete = 'new-password'; input.spellcheck = false; input.maxLength = 2560;
    if (bad) input.setAttribute('aria-invalid', 'true');
    input.value = st.draft || ''; input.oninput = () => { st.draft = input.value; if (primary && st.state !== 'ok') primary.disabled = st.state === 'checking' || !input.value.trim(); };
    input.onkeydown = ev => { if (ev.key === 'Enter' && st.state !== 'checking') { ev.preventDefault && ev.preventDefault(); saveKey(p, st.billing, input.value); } };
    input.disabled = st.state === 'checking' || st.state === 'ok';
    // 录屏不能露密钥，框一直是密码框，不给「显示」明文的按钮（原来旁边有「显示」「隐藏」）
    const wrap = h('div', 'ob-input-row');
    wrap.append(input);
    field.append(wrap, h('span', 'ob-muted', WORDS.keyStore)); col.append(field, get); if (cost) col.append(cost);   // 不能直接放空的：浏览器会画出「null」这个词
    if (st.state === 'checking') { const n = h('p', 'ob-status'); n.setAttribute('role', 'status'); n.append(h('span', 'ob-spin'), h('span', null, WORDS.keyChecking)); col.append(n); }
    else if (st.state === 'ok') { const n = h('p', 'ob-status ' + (st.code === 'used-up' || st.code === 'no-balance' || st.code === 'note' ? 'warn' : 'ok'), st.msg); n.setAttribute('role', 'status'); col.append(n); }
    else if (st.state === 'error') {
      // 填错了标红在框旁边；没网不是填错，用黄色（AF 21 章：断网不算错）
      const n = h('div', 'ob-status ' + (st.code === 'offline' ? 'warn' : 'bad')); n.setAttribute('role', 'alert'); n.append(h('span', null, st.msg));
      col.append(n);
    }
    // 没网测不了：主按钮换成先存下（多数人想接着往下走），装好、联网以后最后一屏还会再试一次
    const primary = st.state === 'ok' ? btn('btn accent', last ? '下一步' : '下一家', () => nextInQueue())
      : st.code === 'offline' ? btn('btn accent', '先存下，联网后再检查', () => saveKey(p, st.billing, input.value, true))
      // 那边一时没回应（比如网络抖一下，测 Key 的地址几秒没回）：不让人卡在这一屏，能先存下，最后一步再试
      : st.code === 'unreachable' ? btn('btn accent', '先存下，过会儿再检查', () => saveKey(p, st.billing, input.value, true))
      : btn('btn accent', '检查并保存', () => saveKey(p, st.billing, input.value));
    // 框里还没有 Key 时按钮是灰的（空框时「检查并保存」和填好后一样亮，容易先点）
    primary.disabled = st.state === 'checking' || (st.state !== 'ok' && !input.value.trim());
    acts(col, primary, skipBtn(), st.code === 'unreachable' ? btn('btn', '再检查一次', () => saveKey(p, st.billing, input.value)) : null);
    if (st.useKey && loginOf(p) === 'app' && st.state !== 'ok') { const row = h('div', 'ob-alt'); row.append(btn('ob-link', '改回在程序里登录', () => { st.useKey = false; st.state = ''; st.msg = ''; st.code = ''; draw(); })); col.append(row); }
    if (st.state !== 'ok' && !input.value) { delete primary.dataset.focus; input.dataset.focus = '1'; }
  }
  // 会说 ACP 的程序：先原样摆出要运行的程序、完整的启动命令、交给它的设置和要填的 API Key 名（和设置里的确认框一样），
  // 用户自己点「同意运行」才记下；同意后填要的 API Key、试一下，回话了才算能用。命令、指纹都是后台现算的（creator.acp 的 list），页面不拼也不改
  const sheetOf = p => String(p.id).replace(/^acp-/, '');
  function raw(tag, cls, text) { const n = doc.createElement(tag); if (cls) n.className = cls; n.textContent = String(text == null ? '' : text); return n; }   // 不过 sp()：命令一个字都不能变
  async function loadAcp(p) {
    const a = S.acp[p.id] || (S.acp[p.id] = {});
    a.loading = true; a.err = '';
    try {
      const rows = await acpCall('list');
      a.row = (rows || []).find(r => r && (r.base === p.id || 'acp-' + r.id === p.id)) || null;
      if (!a.row) a.err = '没找到它的启动命令。可以到设置的「接其他 AI 程序」里看看。';
    } catch (e) { a.row = null; a.err = human(e && e.message) || '读不到它的启动命令，再试一次。'; }
    a.loading = false; a.confirmed = !!(a.row && a.row.confirmed);
    if (a.row && !a.row.confirmed) S.focus = '#ob-title';   // 命令摆出来时焦点在标题上，不替用户点头
    draw();
  }
  async function acpDo(p, work, fail) {
    const a = S.acp[p.id]; a.busy = true; a.msg = ''; a.bad = false; draw();
    try { await work(a); } catch (e) { a.bad = true; a.msg = human(e && e.message) || fail; }
    a.busy = false; draw();
  }
  function drawAcp(col, p) {
    const a = S.acp[p.id] || (S.acp[p.id] = {});
    const t = h('h1', 'ob-h', WORDS.acpTitle(p.title)); t.id = 'ob-title'; t.tabIndex = -1; col.append(t, h('p', 'ob-lead', WORDS.acpLead(p.title)));
    if (!a.row) {
      if (!a.loading && !a.err) { a.loading = true; root.setTimeout(() => loadAcp(p), 0); }
      const n = h('p', 'ob-status' + (a.err ? ' bad' : '')); n.setAttribute('role', 'status');
      if (!a.err) n.append(h('span', 'ob-spin')); n.append(h('span', null, a.err || WORDS.acpLoading)); col.append(n);
      const again = btn('btn accent', '再读一次', () => { a.err = ''; draw(); }); again.disabled = !a.err;
      acts(col, again, skipBtn()); return;
    }
    const row = a.row, box = h('div', 'ob-acp');
    box.append(h('div', 'ob-label', WORDS.acpProgram), raw('div', 'ob-code', row.found || row.program || ''));
    box.append(h('div', 'ob-label', WORDS.acpCommand), raw('div', 'ob-code', row.command || ''));
    const env = Object.entries(row.env || {});
    box.append(h('div', 'ob-label', WORDS.acpEnv));
    if (env.length) { const c = h('div', 'ob-code'); for (const [k, v] of env) c.append(raw('div', null, k + '=' + v)); box.append(c); }
    else box.append(h('p', 'ob-muted', WORDS.acpNoEnv));
    const keys = row.secrets || [];
    box.append(h('div', 'ob-label', keys.length ? WORDS.acpKeys : WORDS.acpNoKeys));
    if (keys.length) { const c = h('div', 'ob-code'); for (const k of keys) c.append(raw('div', null, k.name + (k.label ? '（' + k.label + '）' : '') + (k.has ? '：已存好' : '：还没填'))); box.append(c); }
    col.append(box);
    const say = () => { if (a.msg) { const n = h('p', 'ob-status ' + (a.bad ? 'bad' : 'ok'), a.msg); n.setAttribute('role', a.bad ? 'alert' : 'status'); col.append(n); } };
    const last = S.at >= S.queue.length - 1;
    if (!row.confirmed) {
      say();
      // 同意和不要并排，焦点停在标题上，不替用户点头（和统计说明那两个按钮一样）
      const yes = btn('btn accent', WORDS.acpYes, () => acpDo(p, async x => { x.row = await acpCall('confirm', {id: row.id, fingerprint: row.fingerprint}); x.confirmed = true; x.msg = WORDS.acpConfirmed; },
        '没记下来，再试一次。').then(() => { if (a.bad) { a.row = null; a.err = ''; draw(); } }));   // 没记下（多半是命令刚变了）：重读一遍命令再给用户看
      yes.disabled = !!a.busy;
      acts(col, yes, skipBtn());
      delete yes.dataset.focus; t.dataset.focus = '1';
      return;
    }
    const need = keys.find(k => !k.has);
    if (need) {
      const field = h('label', 'ob-field'); field.append(h('span', 'ob-label', need.label || need.name));
      const input = h('input', 'ob-input'); input.type = 'password'; input.placeholder = '粘贴 API Key'; input.autocomplete = 'new-password'; input.spellcheck = false; input.maxLength = 2560;
      const wrap = h('div', 'ob-input-row');   // 一直是密码框，不给显示明文的按钮（录屏不能露密钥）
      wrap.append(input); field.append(wrap, h('span', 'ob-muted', WORDS.keyStore)); col.append(field);
      say();
      const save = btn('btn accent', '存下 API Key', () => { const value = input.value.trim(); input.value = ''; if (!value) return;
        acpDo(p, async x => { await acpCall('set-secret', {id: row.id, name: need.name, value}); need.has = true; x.msg = WORDS.acpTriedSave; }, '没存下来，再试一次。'); });
      save.disabled = true; input.oninput = () => { save.disabled = !!a.busy || !input.value.trim(); };
      acts(col, save, skipBtn()); delete save.dataset.focus; input.dataset.focus = '1';
      return;
    }
    if (a.busy) { const n = h('p', 'ob-status'); n.setAttribute('role', 'status'); n.append(h('span', 'ob-spin'), h('span', null, WORDS.acpTrying)); col.append(n); }
    else say();
    if (a.tried) { acts(col, btn('btn accent', last ? '下一步' : '下一家', () => nextInQueue())); return; }
    const go = btn('btn accent', a.bad ? '再试一次' : WORDS.acpTry, () => acpDo(p, async x => { const i = await acpCall('try', {id: row.id}) || {}; x.tried = true; p.ready = true; x.msg = WORDS.acpTried(i.name || p.title, i.version); }, '没试成，再试一次。'));
    go.disabled = !!a.busy;
    acts(col, go, skipBtn());
  }
  // 自定义订阅：整套入口放在这一屏，试发通了、存好了才算这一家接好（S.customSaved），按钮变成下一步
  let customForm = null;
  function drawCustom(col, p) {
    const C = root.CreatorCustomRoute;
    const t = h('h1', 'ob-h', C.W.title); t.id = 'ob-title'; col.append(t);
    if (!customForm) customForm = C.form({el: (tag, cls, text) => h(tag, cls, text), call: (op, payload) => Promise.resolve().then(() => routes()(op, payload)),
      saved: row => { S.customSaved = row || true; p.ready = true; if (hooks.refresh) hooks.refresh(); const f = row && row.fix && typeof row.fix === 'object' ? row.fix : null, prog = f && f.kind === 'install' && f.program ? f.program : row && row.program_ready === false && row.install ? row.install : null; if (prog) startInstall(prog, null); draw(); }});
    col.append(customForm);
    const last = S.at >= S.queue.length - 1;
    if (S.customSaved) acts(col, btn('btn accent', last ? '下一步' : '下一家', () => nextInQueue()));
    else acts(col, null, skipBtn());
  }
  function drawLogin(col, p) {
    const g = progOf(p), j = installOf(p), lg = S.logins[g.id] || '';
    const installed = g.installed || (j && j.stage === 'done');
    let status = null;
    if (p.ready || lg === 'ok') status = h('p', 'ob-status ok', WORDS.appOk);
    else if (!installed) status = h('p', 'ob-status', WORDS.appWait);
    else if (lg === 'opened') status = h('p', 'ob-status', WORDS.appOpened(g.title));
    else if (lg === 'checking') { status = h('p', 'ob-status'); status.append(h('span', 'ob-spin'), h('span', null, WORDS.keyChecking)); }
    else if (lg === 'notyet') status = h('p', 'ob-status warn', WORDS.appNotYet(g.title));
    else if (lg.startsWith('error:')) status = h('p', 'ob-status bad', lg.slice(6));
    if (status) { status.setAttribute('role', 'status'); col.append(status); }
    const last = S.at >= S.queue.length - 1;
    if (p.ready || lg === 'ok') { acts(col, btn('btn accent', last ? '下一步' : '下一家', () => nextInQueue())); return; }
    const skip = skipBtn();
    // 打开过登录页面（有的程序开浏览器，有的开自己的窗口）：主按钮换成「我登录好了」，关掉了还能再打开
    if (lg === 'opened' || lg === 'notyet' || lg === 'checking') {
      const done = btn('btn accent', '我登录好了', () => loginCheck(p)); done.disabled = lg === 'checking';
      acts(col, done, skip, btn('btn', '再打开登录页面', () => login(p)));
      col.append(useKeyLink(p));
      return;
    }
    const open = btn('btn accent', '打开 ' + g.title + ' 登录', () => login(p)); open.disabled = !installed || lg === 'opening';
    // 程序还在下载：先往下走，装好以后再回来登录（排到 later），不用干等
    const defer = !installed ? btn('btn', '装好以后再登录', () => { S.later = (S.later || []).concat(p.id); S.queue.splice(S.at, 1); if (S.at < S.queue.length) draw(); else afterKeys(); }) : null;
    acts(col, open, skip, defer);
    col.append(useKeyLink(p));
  }
  function useKeyLink(p) {
    const st = S.keys[p.id], row = h('div', 'ob-alt');
    row.append(h('span', 'ob-muted', '手上有 API Key？'), btn('ob-link', '改填 API Key', () => { st.useKey = true; st.state = ''; st.msg = ''; st.code = ''; S.focus = '.ob-input'; draw(); }));
    return row;
  }

  // 选家那一屏最上面，认出来、马上能用的几家给「就用它」（不重装、不重填 Key）；程序里配了自己 API Key 的问一次；
  // 看不出登录了没有的说是哪一种，给「再找一次」。会说 ACP 的程序不在这里（它们要先看启动命令，见 drawAcp）
  function readyNow() { return providers().filter(p => p.ready && p.login !== 'acp'); }
  function drawFound(col) {
    const ready = readyNow(), own = providers().filter(p => (billingOf(p) || {}).ownKey), odd = providers().filter(p => (billingOf(p) || {}).problem);
    if (!ready.length && !own.length && !odd.length) return;
    const box = h('div', 'ob-found'); box.setAttribute('role', 'group');
    if (ready.length) {
      const row = h('div', 'ob-found-row');
      row.append(h('b', null, WORDS.found.readyTitle), h('span', null, WORDS.found.readyLead(ready.map(p => p.title).join('、'))));
      row.append(btn('btn accent sm', WORDS.found.readyGo(ready.length), () => useReady()));
      box.append(row);
    }
    for (const p of own) {
      const row = h('div', 'ob-found-row'), st = S.own[p.id] || '';
      row.append(h('span', null, WORDS.found.ownTitle(progOf(p).title || p.title)));
      const yes = btn('btn sm', st === 'busy' ? WORDS.found.ownBusy : WORDS.found.ownYes, () => agreeOwn(p)); yes.disabled = st === 'busy';
      row.append(yes);
      if (st === 'fail') row.append(h('span', 'ob-status bad', WORDS.found.ownFail));
      box.append(row);
    }
    for (const p of odd) {
      const row = h('div', 'ob-found-row');
      row.append(h('span', 'ob-status warn', WORDS.found.problem[(billingOf(p) || {}).problem](progOf(p).title || p.title)), btn('btn sm', WORDS.found.problemFix, () => scan()));
      box.append(row);
    }
    col.append(box);
  }
  // 要另装时为什么不用电脑上已有的那一句（后端 program.why）；没有就是空
  function whyLine(g) {
    const w = g && g.why, f = w && WORDS.found.why[w.code]; if (!f) return '';
    return f(g.title || g.id, (w.have || []).join('、')) + (w.alt ? WORDS.found.alt(w.alt.name, w.alt.program) : '');
  }
  // 它要的程序这台电脑上没认出来（正在下载）：「电脑上已经装了？指给软件看」，指对了就停下载、当成装好了
  function pickRow(col, p) {
    const g = progOf(p); if (!g.id || g.installed) return;
    const st = S.picks[g.id] || {}, row = h('div', 'ob-alt');
    const why = whyLine(g); if (why) col.append(h('p', 'ob-muted', why));
    row.append(h('span', 'ob-muted', WORDS.found.pickAsk(g.title || g.id)));
    const b = btn('ob-link', st.state === 'busy' ? WORDS.found.pickBusy : WORDS.found.pickGo, () => pickProgram(g.id)); b.disabled = st.state === 'busy';
    row.append(b);
    if (st.state === 'fail') row.append(h('span', 'ob-status bad', st.msg || WORDS.found.pickFail));
    col.append(row);
  }
  async function pickProgram(program) {
    S.picks[program] = {state: 'busy'}; draw();
    let r = null; try { r = await call('pick', {program}); } catch (e) { r = {ok: false, why: human(e && e.message)}; }
    if (r && r.cancelled) { delete S.picks[program]; draw(); return r; }
    if (r && r.ok) {
      S.picks[program] = {state: 'ok'};
      const j = S.installs[program];
      if (j) stopInstall(program);
      markInstalled(program); peeked = null;
    } else S.picks[program] = {state: 'fail', msg: human(r && r.why)};
    changed('state');
    return r;
  }
  // 设置里「在哪找过」那一节用：上一遍认程序的记录（后端 where），和指一次程序在哪（同一个 pick）
  function where() { return available() ? call('where') : Promise.resolve(null); }
  async function pickFor(program) { const r = await call('pick', {program}); if (r && r.ok) peeked = null; return r; }

  // 「就用它」：只选上马上能用的那几家，直接去最后一屏试一次、配新项目的成员
  function useReady() { S.picked = readyNow().map(p => p.id); confirmPick(); }
  // 用户同意用程序里自己配的 API Key：后端记进允许的线路，这一家就算能用
  async function agreeOwn(p) {
    S.own[p.id] = 'busy'; draw();
    let r = null; try { r = await call('own-key', {program: progOf(p).id}); } catch (e) { r = null; }
    if (r && r.ok) {
      delete S.own[p.id]; peeked = null;
      for (const b of p.billing || []) delete b.ownKey;
      p.ready = true; if (!S.picked.includes(p.id)) S.picked.push(p.id);
    } else S.own[p.id] = 'fail';
    draw();
  }
  function drawOwnKey(col, p) {
    const prog = progOf(p).title || p.title, st = S.own[p.id] || '';
    head(col, WORDS.found.ownTitle(prog), WORDS.found.ownLead(prog));
    if (st === 'fail') { const n = h('p', 'ob-status bad', WORDS.found.ownFail); n.setAttribute('role', 'status'); col.append(n); }
    const last = S.at >= S.queue.length - 1;
    if (p.ready) { acts(col, btn('btn accent', last ? '下一步' : '下一家', () => nextInQueue())); return; }
    const yes = btn('btn accent', st === 'busy' ? WORDS.found.ownBusy : WORDS.found.ownYes, async () => { await agreeOwn(p); if (p.ready) nextInQueue(); });
    yes.disabled = st === 'busy';
    acts(col, yes, skipBtn());
    col.append(useKeyLink(p));
  }
  // 首页那张「还没有可用的 AI 服务」卡要用（renderer.js 的 drawOnboard，每画一次问一次）：后台认一次程序（不开引导），回马上能用的几家的名字。
  // 认一次要把每个程序起一遍查版本，所以 10 分钟内问过就用上次的；引导关上、指了程序、点了头这些真有变化的时候清掉重认。认不出来、后端没接时回 []
  const PEEK_MS = 10 * 60 * 1000;
  let peeked = null, peekAt = 0, peeking = null;
  function peek() {
    if (!available()) return Promise.resolve([]);
    if (peeked && Date.now() - peekAt < PEEK_MS) return Promise.resolve(peeked);
    // 后台认（用户没点任何东西）：没说过让看就不找，说过不让看就只认软件自己代装的和正在用的（后台照记下的回答办）
    const choice = lookChoice();
    if (!choice) return Promise.resolve([]);
    if (!peeking) peeking = call('scan', {}).then(r => {
      peeked = ((r && r.providers) || []).filter(p => p.ready && p.login !== 'acp').map(p => ({id: p.id, title: p.title})); peekAt = Date.now(); return peeked;
    }, () => []).finally(() => { peeking = null; });
    return peeking;
  }
  // 首页的「就用它」：打开引导，认完程序直接只选马上能用的几家往下走（一家都没有时停在选家那一屏）
  function useNow() { return open({from: 'home', useNow: true}); }

  function drawWait(col) {
    head(col, WORDS.waitTitle, WORDS.waitLead);
    const foot = drawInstalls(); if (foot) col.append(foot);
    const at = root.CreatorTour && root.CreatorTour.lastAt ? root.CreatorTour.lastAt() : 0;   // 教程跳过过：从那一步接着放，和左下角那条提示的「接着看」一样
    actsWith(col, WORDS.waitNote, btn('btn', at ? '继续新手教程' : '看新手教程', () => startTour(at)));
  }
  function installLine(j) {
    const pct = percent(j);
    if (j.stage === 'queued') return '排队中';
    if (j.program === 'asr' && j.stage === 'download') {
      if (!j.received) return WORDS.asrStarting;
      if (j.total && pct == null) return WORDS.asrSmall;
    }
    if (j.stage === 'download') return pct == null ? '正在下载' : '正在下载 ' + pct + '%';
    // 下载满了以后进度条一直是满的，字还写「正在安装」，看不出是要等、装完了还是卡住了。安装这一步没有进度，条子改成来回走，字说清下载已经好了
    if (j.stage === 'install') return '下载好了，正在安装';
    if (j.stage === 'done') return j.found ? WORDS.found.foundHere(j.where) : WORDS.found.justInstalled;   // 找到的和刚装好的分开写
    const code = INSTALL_WHY[j.code] ? j.code : 'unknown';
    const said = j.why || INSTALL_WHY[code];
    return (root.CreatorMac ? root.CreatorMac.say(said) : said) + INSTALL_FIX[code];
  }
  // 没装上的那两个按钮：引导里、最后一屏一样
  function installActs(j, box) {
    // 最后一屏上按：回到等装的那一屏
    box.append(btn('btn sm', j.manual ? '装好了，再找一次' : '重新下载', () => { startInstall(j.program); if (S.screen === 'done') { S.screen = 'wait'; draw(); } }));
    if (!j.bg) box.append(btn('btn sm', '去官网下载', () => manual(j.program)));   // 软件自己装的（ffmpeg）不叫用户去官网自己装
  }
  // 下载安装的进度：一行一个程序，进度条画成一段胶片（软件是剪视频的，这一处是它自己的样子）
  function drawInstalls() {
    // 软件自己装好的（ffmpeg）不再摆「装好了」：用户没叫它装，满条一出一收只会让人以为出了什么事；在装、没装上照旧摆。
    // 本地转写工具在最后一屏有自己那一块，这里不重复
    // 在用户电脑上找到、不是软件装的（install 回 already 带 where，那一行记 found）不摆在这一块：这一块说的是软件替你装进自己文件夹的程序
    const list = Object.values(S.installs).filter(j => j.program !== 'asr' && !(j.bg && j.stage === 'done') && !j.found); if (!list.length) return null;
    const box = h('div', 'ob-installs'); box.setAttribute('aria-live', 'polite');
    if (S.screen !== 'wait') box.append(h('div', 'ob-label', WORDS.installsLabel));
    box.append(h('p', 'ob-muted ob-installs-note', root.CreatorMac ? root.CreatorMac.say(WORDS.installsNote) : WORDS.installsNote));
    if (list.some(j => j.program === 'opencode')) box.append(h('p', 'ob-muted ob-installs-note ob-opencode-note', WORDS.opencodeNote));
    for (const j of list) {
      const r = h('div', 'ob-inst ' + j.stage); r.dataset.program = j.program;
      const line = h('div', 'ob-inst-line'), name = h('span', 'ob-name', label(j));
      // 程序名（MiniMax Code 这类）不在行里再摆一遍（服务、付费方式、程序三个名字，像三样都要另外注册），鼠标停上去看得到
      name.title = j.title;
      line.append(name, h('span', 'ob-inst-st', installLine(j)));
      r.append(line);
      if (j.stage !== 'failed') r.append(track(j));
      else { const a = h('div', 'ob-inst-acts'); installActs(j, a); r.append(a); }
      box.append(r);
    }
    return box;
  }
  function track(j, small) {
    const pct = j.stage === 'done' ? 100 : j.stage === 'install' ? null : percent(j);
    const t = h('div', 'ob-track' + (pct == null ? ' busy' : '') + (small ? ' small' : '')); t.setAttribute('role', 'progressbar');
    t.setAttribute('aria-label', j.title + ' ' + installLine(j)); if (pct != null) t.setAttribute('aria-valuenow', String(pct));
    const fill = h('i', 'ob-fill'); if (pct != null) fill.style.width = pct + '%'; t.append(fill); return t;
  }

  function drawDone(col) {
    const d = S.done || {rows: [], checking: false};
    const ok = d.rows.filter(r => r.state === 'ok');
    if (!d.checking && !ok.length) {
      head(col, WORDS.noneTitle, WORDS.noneLead);
      if (d.rows.length) col.append(doneRows(d));
      acts(col, btn('btn accent', '回去重选', () => { S.screen = 'pick'; draw(); }), btn('btn', '以后再接', () => close('skipped')));
      return;
    }
    // 原来（检查做完「新项目里的成员」插进来，按钮被挤下去）靠把本地转写那一块提到标题下面躲；现在按钮在页脚里不会动，
    // 这一屏照读的先后摆：接好了哪几家、新项目里的成员、最后是可选的本地转写工具
    head(col, d.checking ? '快好了' : WORDS.doneTitle, d.checking ? WORDS.doneChecking(d.rows.map(r => r.title).join('、')) : WORDS.doneLead(ok.length));
    col.append(doneRows(d));
    if (d.team && d.team.length) {
      const t = h('div', 'ob-team'); t.append(h('div', 'ob-label', WORDS.teamLabel));
      // 一行一位：成员叫法、用哪家；方块里是成员的头一个字。不写型号（「K2.5」「GLM-5」不好懂）
      for (const m of d.team) { const r = h('div', 'ob-member'); const p = provider(m.provider); r.append(mono(m.title), h('span', 'ob-name', m.title), h('span', 'ob-member-by', '用 ' + (p ? p.title : m.provider))); t.append(r); }
      const by = Array.from(new Set(d.team.map(m => m.provider))), one = by.length === 1 ? provider(by[0]) : null;
      t.append(h('p', 'ob-muted ob-team-note', WORDS.teamNote(d.team.length, by.length === 1 ? (one ? one.title : by[0]) : '')));
      // 核心说的要用户知道的一句（接好的几家都看不了图时，审片员只能核对文字）：放在成员下面；没有就什么都不说
      if (d.note) { const n = h('p', 'ob-status warn', d.note); n.setAttribute('role', 'status'); t.append(n); }
      col.append(t);
    }
    if (d.applyError) col.append(h('p', 'ob-status bad', d.applyError));
    const par = parBlock(); if (par) col.append(par);
    const asr = asrBlock(); if (asr) col.append(asr);
    const home = btn(S.from === 'project' ? 'btn accent' : 'btn', S.from === 'project' ? WORDS.backToChat : '回首页', () => close('done'));
    const go = btn(S.from === 'project' ? 'btn' : 'btn accent', '新建项目', () => { close('done'); if (hooks.newProject) hooks.newProject(); });
    const existing = btn('btn ob-existing', WORDS.openExisting, async () => {
      if (d.opening || d.checking || !hooks.openExisting) return;
      d.opening = true; d.openError = ''; draw();
      try {
        if (await hooks.openExisting() && S.done === d && S.open) close('done');
      } catch (e) {
        d.openError = human(e && e.message) || WORDS.folderExpired;
      } finally {
        d.opening = false;
        if (S.open && S.done === d) { S.focus = '.ob-existing'; draw(); }
      }
    });
    home.disabled = !!(d.opening || (S.from === 'project' && d.checking));
    go.disabled = existing.disabled = !!(d.checking || d.opening);
    const asrJob = S.installs.asr;
    const note = d.openError || (d.opening ? WORDS.opening : d.checking ? WORDS.checking
      : asrJob && running(asrJob) ? WORDS.asrBackground : S.from === 'project' ? WORDS.backToChatHint : WORDS.finishHint);
    const bar = S.from === 'project' ? actsWith(col, note, home, go, existing) : actsWith(col, note, go, home, existing);
    bar.classList.add('ob-start-actions');
    const status = bar.querySelector('.ob-acts-note');
    status.setAttribute('role', d.openError ? 'alert' : 'status');
  }

  // 在系统目录选择器之后再问一次。弹窗独立于引导，后台安装重画时不丢选择。
  function folderChoice(choice) {
    return new Promise((resolve, reject) => {
      const dialog = h('dialog', 'ob-folder'), title = h('h2', '', '想在哪里建这个项目？');
      title.id = 'ob-folder-title'; title.tabIndex = -1;
      dialog.setAttribute('aria-labelledby', title.id);
      const pathLine = (label, value) => {
        const line = h('span', 'ob-folder-path'), path = h('bdi');
        path.textContent = value; line.append(h('span', '', label), path); return line;
      };
      const status = h('p', 'ob-folder-status'); status.setAttribute('role', 'status');
      const actions = h('div', 'ob-folder-actions');
      let pending = false;
      async function finish(mode) {
        if (pending) return;
        pending = true;
        for (const b of dialog.querySelectorAll('button')) b.disabled = true;
        if (mode !== 'cancel') status.textContent = WORDS.opening;
        try { resolve(await root.creator.confirmFolder(choice.id, mode)); }
        catch (e) { reject(e); }
        finally { dialog.close(); dialog.remove(); }
      }
      function option(mode, name, info) {
        const b = btn('ob-folder-option ' + mode, null, () => finish(mode));
        const ns = 'http://www.w3.org/2000/svg';
        const icon = doc.createElementNS(ns, 'svg'), path = doc.createElementNS(ns, 'path');
        icon.setAttribute('class', 'ob-folder-icon'); icon.setAttribute('aria-hidden', 'true'); icon.setAttribute('viewBox', '0 0 24 24');
        path.setAttribute('d', mode === 'side'
          ? 'M10 8V5a2 2 0 0 1 2-2h8a1 1 0 0 1 1 1v8a2 2 0 0 1-2 2h-3M14 16v3a2 2 0 0 1-2 2H4a1 1 0 0 1-1-1v-8a2 2 0 0 1 2-2h3M8 16l8-8M12 8h4v4'
          : 'M3 9V6a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v1M3 9h18l-1.5 9a2 2 0 0 1-2 1.7h-11a2 2 0 0 1-2-1.7Z');
        icon.append(path);
        b.append(icon, h('strong', '', name), h('span', 'ob-folder-hint', info));
        return b;
      }
      const side = option('side', '在旁边新建项目并引用素材', '在它旁边新建文件夹，放工作文件和导出内容。只引用视频、音频、图片和字幕，不复制，不带文稿。引用时原文件也会设为只读。');
      side.append(pathLine('新项目将建在这里', choice.side));
      const direct = option('direct', '直接把这个文件夹当项目', '会在这个文件夹里新建 .creator 工作文件夹、导出和时间线文件夹。');
      actions.append(status, btn('btn', '取消', () => finish('cancel')));
      dialog.append(title, pathLine('选中的文件夹', choice.path), side, direct, actions);
      dialog.oncancel = e => { e.preventDefault(); finish('cancel'); };
      dialog.onkeydown = e => e.stopPropagation();
      doc.body.append(dialog); dialog.showModal(); title.focus();
    });
  }
  // 子 Agent 并行意愿：三个选项并排，谁也不预先替用户选（只标出设置里已有的那一个）；点了才存，「超级愿意」那张写清额度用得更快
  function parBlock() {
    if (!prefApi()) return null;
    const W = WORDS.par, shown = S.parPick || S.par || 'normal';   // 没选过、读不到：标在「正常」上（未选就是 normal），只是标出来，不写
    const box = h('div', 'ob-par ob-pay'); box.setAttribute('role', 'radiogroup'); box.setAttribute('aria-label', W.question);
    // 按了「保存并继续」或「先保持默认」：卡片收起来，只留问题和现在生效的那一档，另外两档和两个按钮都收掉，一眼看得出已经定了
    if (S.parClosed) {
      box.classList.add('closed'); box.append(h('div', 'ob-label', W.question));
      const o = h('div', 'ob-opt on ob-par-chosen'); o.dataset.par = shown; o.setAttribute('role', 'radio'); o.setAttribute('aria-checked', 'true');
      const top = h('span', 'ob-par-top'); top.append(h('span', 'ob-opt-name', W[shown]), h('span', 'ob-opt-tag', W[shown + 'Budget']));
      o.append(top, h('span', 'ob-opt-desc', W[shown + 'Hint'])); box.append(o);
      return box;
    }
    box.append(h('div', 'ob-label', W.question), h('p', 'ob-muted ob-par-lead', W.intro));
    const row = h('div', 'ob-pay-row ob-par-row');
    for (const v of PAR) {
      const on = shown === v, o = btn('ob-opt' + (on ? ' on' : ''), null, () => pickPar(v));
      o.dataset.par = v; o.setAttribute('role', 'radio'); o.setAttribute('aria-checked', String(on)); o.disabled = !!S.parBusy;
      const top = h('span', 'ob-par-top'); top.append(h('span', 'ob-opt-name', W[v]), h('span', 'ob-opt-tag', W[v + 'Budget']));
      o.append(top, h('span', 'ob-opt-desc', W[v + 'Hint']));   // 每一档的说明一直摆着（高档的更耗额度、低档的仍可能请人）
      row.append(o);
    }
    box.append(row);
    if (S.parBad) { const n = h('p', 'ob-status bad', W.failed); n.setAttribute('role', 'alert'); box.append(n); }
    // 选了还没存：「保存并继续」「先保持默认」；存好了或说了先保持默认就不再摆这两个
    if (S.parPick) {
      const a = h('div', 'ob-par-acts'), save = btn('btn sm accent', W.next, () => savePar()); save.disabled = !!S.parBusy;
      a.append(btn('btn sm', W.later, () => keepPar()), save); box.append(a);
    }
    return box;
  }
  // 本机转写：可选，不装也不影响接入。scan 说没装才摆（一开始就装好的不打扰）；装的时候换成进度，装好了说一句，没装上给重新下载
  function asrBlock() {
    const j = S.installs.asr;
    if (!S.asr || (S.asr.installed && !(j && j.stage === 'done'))) return null;
    const box = h('div', 'ob-asr ob-list'); box.dataset.asr = j ? j.stage : 'idle';
    const r = h('div', 'ob-row ob-asr-row'), name = h('span', 'ob-name', WORDS.asrName);
    name.append(h('span', 'ob-opt-tag', WORDS.asrOptional));
    r.append(mono('转'), name);
    if (j && j.stage === 'done') r.append(h('span', 'ob-chip ok', '能用'));
    else if (j && running(j)) r.append(h('span', 'ob-chip plain', installLine(j)));
    else if (!(j && j.stage === 'failed')) r.append(btn('btn sm', WORDS.asrGet, () => startInstall('asr')));
    const more = h('div', 'ob-row-more');
    if (!j) more.append(h('p', 'ob-asr-say', WORDS.asrChoice));
    more.append(h('p', 'ob-muted', WORDS.asrUse(j && j.stage === 'done' ? 0 : S.asr.sizeMB)));   // 用途一直留着，装好了不再说要下载多大
    if (j && running(j)) more.append(track(j));
    else if (j && j.stage === 'done') more.append(h('p', 'ob-asr-say', WORDS.asrDone));
    else if (j && j.stage === 'failed') { more.append(h('p', 'ob-status bad', installLine(j))); if (j.code !== 'unsupported') more.append(btn('btn sm', WORDS.asrAgain, () => startInstall('asr'))); }   // 装不了（ARM）不给重装
    else more.append(h('p', 'ob-asr-say', WORDS.asrLater));
    r.append(more); box.append(r);
    return box;
  }
  // 这一家前面做好了哪一样：存了 API Key、登录了、同意运行了，还是本来就接好的
  function setupWords(id) {
    const p = provider(id); if (!p) return '';
    if (loginOf(p) === 'acp') return S.acp[id] && S.acp[id].confirmed ? '你同意了运行' : '';
    const st = S.keys[id];
    if (st && st.state === 'ok') return 'API Key 已存好';
    if (loginOf(p) === 'app' && (S.logins[progOf(p).id] === 'ok')) return '已登录';
    return '之前就接好了';
  }
  function doneRows(d) {
    const list = h('div', 'ob-list');
    for (const row of d.rows) {
      const r = h('div', 'ob-row'); r.dataset.provider = row.id;
      r.append(mono(row.title), h('span', 'ob-name', row.title));
      // 「API Key 存好了」和「这台电脑上试过能用」分两样写
      const said = setupWords(row.id);
      if (row.state === 'checking') { r.append(h('span', 'ob-spin')); r.append(h('div', 'ob-row-more ob-muted', (said ? said + '，' : '') + '正在试这台电脑能不能用上它…')); }
      else if (row.state === 'ok' && row.unverified) { r.append(h('span', 'ob-chip ok', WORDS.doneUnverifiedChip)); r.append(h('div', 'ob-row-more ob-muted', WORDS.keyUntested)); }
      else if (row.state === 'ok') { r.append(h('span', 'ob-chip ok', '能用')); r.append(h('div', 'ob-row-more ' + (row.note ? 'ob-row-warn' : 'ob-muted'), row.note || (said ? said + '，' : '') + '这台电脑上试过，能用。')); }
      else if (row.state === 'untried') {
        // 要试一次才知道：不标红；没有会花额度的按钮，能填 Key 的给「填 API Key」
        r.classList.add('bad', 'unsure'); r.append(h('span', 'ob-chip unsure', WORDS.untriedChip));
        const fix = h('div', 'ob-row-fix'); fix.append(h('span', 'ob-why', row.why));
        if (row.retry === 'key') fix.append(btn('btn sm', WORDS.keyBtn, () => retryRow(row)));
        r.append(fix);
      }
      else {
        // 没用起来：名字那一行下面接一行，先说原因和能做的一步，再摆按钮
        r.classList.add('bad');
        const fix = h('div', 'ob-row-fix'); fix.append(h('span', 'ob-why', row.why));
        if (row.retry === 'install') installActs(S.installs[row.program] || {program: row.program}, fix);
        else fix.append(btn('btn sm', row.retry === 'login' ? (row.code === 'signed-out' ? WORDS.loginBtn : row.code === 'own-key' ? WORDS.ownKeyBtn : '重新登录') : row.retry === 'check' ? WORDS.retryBtn : row.code === 'no-key' ? WORDS.keyBtn : '重填 API Key', () => retryRow(row)));
        r.append(fix);
      }
      list.append(r);
    }
    return list;
  }

  // ---- 下载进度的小药丸：引导收起来以后（看教程、跳过了）在标题栏里一直看得见，装好了在这里说 ----
  let pillEl = null;
  function drawPill() {
    const sum = installSummary();
    const bgBad = Object.values(S.installs).filter(j => j.bg && j.stage === 'failed' && j.code !== 'cancelled' && !j.dismissed);
    if (S.open || ((!sum || S.pillOff) && !bgBad.length)) { if (pillEl) { pillEl.remove(); pillEl = null; } return; }
    if (!pillEl) { pillEl = h('div', 'ob-pill'); pillEl.id = 'ob-pill'; pillEl.setAttribute('role', 'status'); pillEl.setAttribute('aria-live', 'polite'); (doc.body || doc.documentElement).append(pillEl); }
    if (!sum || S.pillOff) {
      // 只有软件自己装的那个没装上：说一句，带「怎么办」（装的时候、装好了都不说）。
      // 原来只有「重新下载」和一个很小的 ×，原因藏在鼠标提示里，它会一直挂着。现在点「怎么办」展开：
      // 原因（后端给的那句，本地转写工具就是那几种说法）、以后去哪装，按钮「重新下载」「稍后再说」；同一次打开里没装上两次以上，「稍后再说」排前面
      const j = bgBad[0], later = () => { j.dismissed = true; j.open = false; drawPill(); };
      pillEl.className = 'ob-pill bad' + (j.open ? ' open' : '');
      const how = btn('btn sm', j.open ? WORDS.pillHide : WORDS.pillHow, () => { j.open = !j.open; drawPill(); }); how.setAttribute('aria-expanded', j.open ? 'true' : 'false');
      const x = btn('ob-pill-x', '×', later); x.setAttribute('aria-label', WORDS.pillLater); x.title = WORDS.pillLater;
      pillEl.replaceChildren(h('span', 'ob-pill-text', j.title + '没装上'), how, x);
      pillEl.title = j.open ? '' : installLine(j);
      if (j.open) {
        const more = h('div', 'ob-pill-more'); more.setAttribute('role', 'dialog'); more.setAttribute('aria-label', j.title + '没装上');
        more.append(h('p', 'ob-pill-why', installLine(j)));
        if (j.program === 'asr') more.append(h('p', 'ob-pill-why ob-muted', WORDS.asrLater));
        const again = (j.fails || 0) >= 2, acts = h('div', 'ob-pill-acts');
        const retry = btn('btn sm' + (again ? '' : ' accent'), WORDS.pillRetry, () => { j.open = false; startInstall(j.program); }), wait = btn('btn sm' + (again ? ' accent' : ''), WORDS.pillLater, later);
        if (j.code === 'unsupported') { wait.className = 'btn sm accent'; acts.append(wait); }   // 这台电脑装不了（ARM 处理器）：不给重新下载
        else acts.append(...(again ? [wait, retry] : [retry, wait]));
        more.append(acts); pillEl.append(more);
      }
      return;
    }
    pillEl.title = '';
    const allDone = !sum.busy && !sum.failed, failed = !sum.busy && sum.failed > 0;
    const login = allDone && (S.later || []).some(id => { const p = provider(id); return p && !p.ready && S.picked.includes(id) && loginOf(p) === 'app'; });
    pillEl.className = 'ob-pill' + (allDone ? ' ok' : failed ? ' bad' : '');
    const text = allDone ? (sum.all > 1 ? '要用的程序都装好了' : sum.title + '装好了') : failed ? sum.title + '没装上'
      : sum.busy > 1 ? '正在装 ' + sum.busy + ' 个程序' + (sum.percent != null ? ' ' + sum.percent + '%' : '') : sum.title + '，' + sum.line   /* 中间的空格会被 sp() 去掉，换成逗号隔开（名字里也有中文） */;
    pillEl.replaceChildren(h('span', 'ob-pill-text', text));
    if (!allDone && !failed) pillEl.append(track(sum.percent == null ? {title: text, stage: 'install'} : {title: text, stage: 'download', received: sum.percent, total: 100}, true));
    else {
      pillEl.append(btn('btn sm accent', login ? '去登录' : allDone ? '继续接入' : '去看看', () => resume()));
      const x = btn('ob-pill-x', '×', () => { S.pillOff = true; drawPill(); }); x.setAttribute('aria-label', '关掉这条'); x.title = '关掉这条';
      pillEl.append(x);
    }
  }
  // 点小药丸：在看教程就先收掉教程，回到引导接着走（装好了去登录或者最后一屏）
  // 标题栏提示条上的按钮：教程正在放时先当成跳过收起（不算看完，记下停在第几步，不弹提示）；从引导里开的教程收起时自己回到引导，别处开的接着打开引导
  function resume() {
    const T = root.CreatorTour;
    if (T && T.running && T.running()) { const fromGuide = T.from && T.from() === 'onboard'; T.stop(true, false, true); if (fromGuide) return; }
    reopen();
  }

  // ---- 打开、关上、教程 ----
  // at：从第几步放（跳过教程以后点「接着看」，从跳过的那一步接着放）
  function startTour(at) {
    if (!root.CreatorTour) return;
    hide();
    root.CreatorTour.start({from: 'onboard', at: at || 0, done: () => reopen(), resume: a => startTour(a)});
  }
  function reopen() {
    listen();
    S.open = true; mount(); layer.classList.remove('hidden'); cover(true); drawPill();
    if (S.screen === 'wait' || S.screen === 'key' && !installing().length && (S.later || []).length) afterKeys(); else draw();
  }
  function hide() { if (layer) layer.classList.add('hidden'); S.open = false; cover(false); drawPill(); }
  async function open(opts) {
    const o = opts || {};
    if (!available()) return false;
    S.from = o.from || 'first';
    if (!o.keep) reset();
    S.askFail = false;
    listen();
    S.open = true; mount(); layer.classList.remove('hidden'); cover(true); drawPill(); listenPref(); draw();
    // 用户还没答过看不看：先问，不自己去找（打开软件时自动弹出、首页的入口、设置里的「开始引导」都一样）。别处可能刚改过回答，先读一次
    if (!o.keep) { try { await readLook(); } catch (e) { /* 读不到照手上的 */ } }
    if (!o.keep && !lookChoice()) { S.asking = true; draw(); return true; }
    if (!o.keep) await scan();
    // 首页「试一下」：装好了、还看不出能不能用的那几家直接逐个试，最后一屏给出每一家的结果和要做的那一步
    if (o.check && S.scan) {
      const have = providers().filter(p => p.ready || progOf(p).installed).map(p => p.id);
      if (have.length) { S.picked = have; goDone(); }
    }
    if (o.useNow && S.open && S.screen === 'pick' && readyNow().length) useReady();
    return true;
  }
  // 首页「去补上」：回到上次的最后一屏，再查一遍
  // OpenCode 自带的免费模型在这台电脑上真问一句（tools/onboard.py try-free，不花钱）：首页「看不出」时的「试一下」。
  // 回 {ok:true} 或 {ok:false, code, why}；后台还没放行这一步时回 {ok:false, why: 那句}
  async function tryFree(model) {
    if (!available()) return {ok: false, why: ''};
    try { const r = await call('try-free', model ? {model} : {}); return r && typeof r === 'object' ? r : {ok: false, why: ''}; }
    catch (e) { return {ok: false, code: 'failed', why: human(e && e.message)}; }
  }
  async function recheck() { if (!available()) return false; if (!S.scan) return open({from: 'home', check: true}); await open({from: 'home', keep: true}); goDone(); return true; }
  // 上一次走完引导、一家都没用上时，每一家差什么（首页那张卡照它写）；有一家能用、还在查、没走过都回空
  // 要试一次才知道的那几家也列上（state untried），首页照它说，不当成一家都没有
  function missing() { const d = S.done; return d && !d.checking && !d.rows.some(r => r.state === 'ok') ? d.rows.filter(r => r.state === 'failed' || r.state === 'untried').map(r => ({id: r.id, title: r.title, why: r.why, state: r.state})) : []; }
  function close(state) {
    // 以后再接：查完的几家留着，首页那张卡照它写每家差什么；没查完的丢掉。换成新的一份，迟到的结果只会写进旧的那份，也不会去改新项目的成员（goDone 里认的是旧的）
    if (state === 'skipped' && S.done) {
      if (S.done.checking) { const rows = S.done.rows.filter(r => r.state !== 'checking'); S.done = rows.length ? Object.assign({}, S.done, {checking: false, rows}) : null; }
      if (S.done) S.done.left = true;   // 用户说了以后再接：引导关着时网通了，也不自己再查
    }
    hide();
    askedDone();   // 没答就关了（以后再接）：首页照常读成员清单。没答不算同意，后台只查用户正在用的那几家
    peeked = null;   // 引导里可能接好了几家：首页那张卡下次重认
    if (unPref) { unPref(); unPref = null; }
    if (layer) { layer.remove(); layer = null; body = null; stepsEl = null; skipEl = null; footEl = null; }
    if (state) call('mark', {state}).catch(() => {});
    // 走完了（开第一个项目、回首页）：引导装的那几个都装好了，标题栏不再挂「装好了，去开始用」（开了项目以后不该还挂着）
    if (state === 'done') S.pillOff = true;
    drawPill();   // 跳过了、还有程序在装：小药丸留在标题栏里，装好了能回来接着走
    // 跳过的当下说一声以后在哪能再走（不然跳过以后找不到回去的路）；「回到引导」回到刚才那一屏，还没认完程序的从头认
    const T = root.CreatorTour;
    if (state === 'skipped' && T && T.hint) T.hint(T.HINT.onboard, {label: T.HINT.onboardResume, run: () => open({from: S.from, keep: !!S.scan})});
    // 检查没结束也能回首页。只有确实通过的服务才让首页丢掉旧清单的判断。
    const verified = S.screen === 'done' && !!S.done && S.done.rows.some(r => r.state === 'ok');
    if (hooks.closed) hooks.closed(state, verified);
    if (hooks.changed) hooks.changed();
  }
  // 打开软件时：没走过、也不是自查，等统计说明（ui/telemetry-notice.js）点过收起来再弹
  async function boot(h0) {
    hooks = Object.assign({}, hooks, h0 || {});
    askFirst = true;
    if (!available()) { askedDone(); return false; }
    listen();
    let st = null; try { st = await readLook(); } catch (e) { askedDone(); return false; }
    if (!st || st.checking || st.state !== 'new' || lookChoice()) askedDone();   // 不是第一次打开，或者答过了：首页不用等
    if (!st || st.checking || st.state !== 'new') return false;
    S.booting = true; if (hooks.changed) hooks.changed();
    try { if (root.CreatorNotice) await root.CreatorNotice.check(); }
    finally { S.booting = false; }
    return open({from: 'first'});
  }
  // 下载安装的总况：小药丸和教程读
  function installSummary() {
    const all = Object.values(S.installs).filter(j => !j.bg); if (!all.length) return null;   // 软件自己装的不算在引导的进度里
    const busy = all.filter(running), bad = all.filter(j => j.stage === 'failed');
    let got = 0, total = 0; for (const j of busy) if (j.total) { got += j.received || 0; total += j.total; }
    return {busy: busy.length, failed: bad.length, done: all.filter(j => j.stage === 'done').length, all: all.length,
      percent: total ? Math.round(got / total * 100) : null, title: label(busy[0] || bad[0] || all[0]), line: busy[0] ? installLine(busy[0]) : ''};
  }

  // 引导开着、或者还有程序在装：首页那张「还没有能用的 AI」先不出（renderer.js 的 drawOnboard）
  // 软件自己在后台装的（ffmpeg）不算（首页那张卡跟着 ffmpeg 下载一会儿没、一会儿有）；第一次打开、引导马上要自己弹出来时也算忙（统计说明还开着的那一会儿）
  function busy() { return S.open || S.booting || installing().length > 0 || !!(root.CreatorTour && root.CreatorTour.running && root.CreatorTour.running()); }
  root.CreatorOnboard = {folderChoice, available, busy, boot, whenAsked, open, close, reopen, resume, recheck, missing, tryFree, peek, useNow, lookPref: () => readLook().then(() => lookChoice() === '1'), setLookPref: saveLook, where, pickFor, attach: h0 => { hooks = Object.assign({}, hooks, h0 || {}); },
    useBackend: b => { override = b || null; if (S.open || unlisten) listen(); },
    // 新界面的设置是单独一框，那里没有人调 boot、open，后台报的进度就收不到，点了下载一直写「排队中」（装好了也是）。点下载时还没接上就先接上。
    // 只在苹果上这样做，Windows 那一支照旧
    asr: {job: () => S.installs.asr || null, start: () => { if (root.CreatorMac && !unlisten) listen(); return startInstall('asr'); }, line: j => installLine(j), percent, running, onChange: f => { listeners.push(f); return () => { const i = listeners.indexOf(f); if (i >= 0) listeners.splice(i, 1); }; }},
    state: () => S, installSummary, installLine, drawPill, cover, onEvent, STEPS, WORDS, KEY_WHY, INSTALL_WHY, INSTALL_FIX,
    _test: {scan, toggle, confirmPick, saveKey, skipProvider, nextInQueue, goDone, startTour, reset, retryMs: ms => { RETRY_MS = ms; }}};
  if (typeof module !== 'undefined' && module.exports) module.exports = root.CreatorOnboard;
})(typeof window !== 'undefined' ? window : globalThis);
