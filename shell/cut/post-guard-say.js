// 出片前拦下来时说的话（post-guard.cjs）。left：[{from, to, file, job, kind, dir, others}]，按时间先后。
// 「【称呼】」由导出窗口换成用户给成员起的名字；成员替用户出片时（member）换成「成员」。
'use strict';
const one=([no,n])=>`${no}「${n}」`;
const list=names=>names.map(n=>`「${n}」`).join('');
const ONE='请 【称呼】 把这两处合成一件重做，做好点「用这一版」就行，旧的两件会自己让开，不用退回';
const sec=x=>String(Math.round(x*10)/10);
const merge=x=>{const no=(x.names?x.names.map(n=>n[0]):[x.me[0],x.on[0]]).join(',');return `把这两处合成一件重做${x.whole?`，盖住素材的第 ${sec(Math.floor(x.whole[0]*10+1e-6)/10)} 秒到 ${sec(Math.ceil(x.whole[1]*10-1e-6)/10)} 秒`:''}，两处的框都写上，命令里加上 --redo ${no}；合不成一件的，拿一件的 成片.mp4 当素材接着做另一处，--redo 写另一处的编号。做好请用户点「用这一版」，旧的会自己让开，不用退回`;};
const WHY={
  film:x=>['处理好的「成片.mp4」不在原处了（可能被删掉、挪走或改了名）',`把「成片.mp4」放回「后期/${x.dir}」，或者请 【称呼】 重新做一次`],
  gone:x=>['这件后期已经不在项目里了',`把「${x.dir}」文件夹放回「后期」里，或者请 【称呼】 重新做一次`],
  again:()=>['你点「用这一版」之后，处理结果或要求又改过','到后期页看一遍新的结果，再点一次「用这一版」'],
  clash:x=>[`${x.names.map(one).join('和 ')}都改了这一段，软件分不清该用哪一件`,ONE,merge(x)],
  above:x=>[`后面又接着它做了${list(x.others)}，但那一件还没点「用这一版」，或者没覆盖整段`,`到后期页看一遍，给${list(x.others)}点「用这一版」`],
  below:x=>[`它是接着 ${x.names.map(([no,n])=>`${no}「${n}」`).join('')}做的，但那一件还没点「用这一版」，或者画面已经对不上了`,`到后期页看看 ${x.names.map(([no,n])=>`${no}「${n}」`).join('')}，确认没问题后给它点「用这一版」`],
  busy:()=>['有文件正被别的软件占着，暂时读不了','关掉正在用它的软件，再导出一次'],
  reversed:x=>[`这一段是倒放，倒放用的文件这次没做成（${x.note}）`,'解决上面的问题后再导出一次'],
  lost:()=>['这份原素材不在原处了（可能被删掉、挪走或改了名），只剩以前倒放时做的旧文件，里面没有处理过','把原来的素材放回原处，再导出一次'],
  moved:x=>[x&&x.seen?CLASH:'项目里记着用处理好的画面，但这台电脑上还没有你的确认记录','确认要用的话，点「都照用」就行','请用户在剪辑页点「导出」，在拦下来的地方点「都照用」确认一下'],
  off:()=>['这一段记着用原片，但这台电脑上查不到你选过的记录','点一下「换回处理画面」','把时间线里这一段的「用原片」去掉，或者请用户在剪辑页点「导出」，在拦下来的地方点「换回处理画面」'],   // 第三句是说给成员的：成员那里没有按钮
  twin:x=>[`这一份和你处理过的${list(x.others)}内容一样，但不是同一个文件`,`把这一段换成${list(x.others)}`],
  short:x=>[x&&x.skew?'以前的版本算错了这类视频的时间，整段处理的位置可能提前了，这几秒放出来还是原画面':'这几秒当时没做满，放出来还是原画面','发出去之前先看一眼这几秒；要补上的话，请让 【称呼】 另外做一件补上这几秒，旧的那件要一直留着，不要退回，别的几秒还靠它','照原来的要求把这几秒补上，命令里加上 --redo 和它的编号，做好请用户点「用这一版」。旧的那件要一直留着，不要叫用户退回，别的几秒还靠它'],
  covered:x=>[`现在放的是${x.redone?'重做过的':''} ${one(x.on)}，里面没有 ${one(x.me)}处理的那一处`,
    `请 【称呼】 在 ${x.on[0]} 的画面上把那一处再做一次${x.accept?`。如果 ${x.on[0]} 已经把那一处处理好了，先看一眼这几秒，没问题就点「就这样用」；没处理好就点的话，成片里那一处就是没处理过的样子`:''}`,
    `先看这几秒。${x.on[0]} 没有把那一处处理好的，拿 ${x.on[0]} 的 成片.mp4 当素材，把那一处再做一次${x.gone?'':`，命令里加上 --redo ${x.me[0]}`}，做好请用户点「用这一版」，旧的会自己让开，不用退回`],
  // 时间线那一段直接放着某一件的成片，不是软件换上去的：做好以后也得换上去才算
  direct:x=>[`时间线这一段直接放的是 ${one(x.on)}的画面，里面没有 ${one(x.me)}处理的那一处`,
    `请 【称呼】 在 ${x.on[0]} 的画面上把那一处再做一次，做好换到时间线这一段上。如果 ${x.on[0]} 已经把那一处处理好了，先看一眼这几秒，没问题就点「就这样用」；没处理好就点的话，成片里那一处就是没处理过的样子`,
    `先看这几秒。${x.on[0]} 没有把那一处处理好的，拿 ${x.on[0]} 的 成片.mp4 当素材，把那一处再做一次${x.gone?'':`，命令里加上 --redo ${x.me[0]}`}，再用 cut swap 把时间线这一段换成新的 成片.mp4`],
  gave:x=>[`你退回了 ${one(x.me)}，但 ${one(x.on)}没有把 ${x.me[0]} 处理的几秒全接过去，这几秒现在放的是原画面`,`到后期页给 ${x.me[0]} 重新点「用这一版」。如果真不要它了，也可以点「就这样用」，不过成片里这几秒会看得见没处理过的原画面`,
    `请用户到后期页把 ${x.me[0]} 改成「用这一版」。用户说真的不要它了，才写一句原因照出`],
  // 叠着的好几处一次说全：start 是从哪一件的成片接着做起（没有就从原片），rest 按先后
  pile:x=>[x.air?`这几秒你选用了几处处理，现在放的 ${one(x.start)}里还少 ${x.rest.map(one).join('、')}`:`这几秒你选用了几处处理：${[...(x.start?[x.start]:[]),...x.rest].map(one).join('、')}，它们凑不到一份画面里`,
    '请 【称呼】 把这几处一件接一件重新做一遍，全做完后再到后期页给新做的每一件点「用这一版」，旧的留着不用退回',
    `一口气按次序做完，中间不用出片：${x.start?`从 ${x.start[0]} 的 成片.mp4 接着做起`:`第一件直接做在原片上${x.whole?`，盖住素材的第 ${sec(Math.floor(x.whole[0]*10+1e-6)/10)} 秒到 ${sec(Math.ceil(x.whole[1]*10-1e-6)/10)} 秒`:''}`}，依次照原来的要求重做 ${x.rest.map(r=>r[0]).join('、')}，每一件都拿上一件的 成片.mp4 当素材，命令里各自加上 ${x.rest.map(r=>'--redo '+r[0]).join('、')}。全做完，请用户给新做的每一件点「用这一版」，旧的留着，不用退回`],
  stacked:x=>[`${one(x.me)}是接着 ${one(x.on)}做的，但 ${x.on[0]} 当时没做满，有几秒还是原画面`,`发出去之前先看一眼这几秒；要补上的话，请让 【称呼】 另外做一件把 ${x.on[0]} 和 ${x.me[0]} 这两处都处理好，旧的两件要一直留着，不要退回`,
    `先照原来的要求把 ${x.on[0]} 重新做一次，命令里加上 --redo ${x.on[0]}；再拿新的 成片.mp4 当素材，把 ${x.me[0]} 那一处也重做一次，命令里加上 --redo ${x.me[0]}。两件都要用户点「用这一版」`],
  left:x=>[`${one(x.me)}已经重做过了，但旧的那件还多盖着这几秒，和 ${one(x.on)}撞在了一起`,ONE,merge(x)],
  other:()=>['软件没法把处理好的画面对上这一段','请 【称呼】 重新做一次'],
  changed:()=>['这份素材后来换过或改过（比如重新压缩过），和当时处理的那份不一样了','把原来的那份放回来，或者请 【称呼】 照现在这份重新做一次'],
};
const CLASH='项目里记着的选择和这台电脑上的记录对不上，软件拿不准还要不要用处理好的画面';
const MOST=3;   // 窗口里一次最多列这么多；退给成员的每一处都列，它写的原因管的就是列出来的这些
// 真想用原片的那条路：窗口里就在原地点；成员替用户出片时只退一次，它看过、写一句原因就照出
const RAW='真想用没处理过的原画面，点「这段用原片」。';
const RAW_SHORT='也可以点「就这样用」，不过成片里这几秒会看得见没处理过的原画面。';
const RAW_EVERY='都看过了，也可以点「这几处都就这样用」，不过成片里没换上的那几处会是没处理过的样子。';
const RAW_MEMBER='如果确实有问题，照上面说的把这几秒换成处理过的画面再出。如果看过没问题，或者用户就是要没处理过的原画面，在原来的命令后面加上 --keep-raw "一句原因" 就能照出，同一处不会再退回；这句原因交片时会原样给用户看。不要为了避开这道提醒而删掉这一段、挪开它、换素材或改时长。';
// 成员写的原因不像一句话时，接在后面
const WHY_AGAIN='请把原因写成一句完整的话，说清楚为什么这几秒可以用没处理过的原画面，不要只写「继续」「没问题」这类空话；这句原因会原样给用户看。';
module.exports=(left,member)=>{
  const n=left.filter(x=>x.raw).length,keep=n?`其中有 ${n} 段记着用原片，点了以后仍照旧用原片，不换成处理好的。`:'';
  const said=x=>{const [why,fix,his]=WHY[x.kind](x);return [why,member&&his||fix];};
  const own=x=>!!x.accept,shorts=left.filter(x=>x.kind==='short'||x.kind==='stacked'||x.kind==='pile').length,every=!member&&left.filter(own).length>1,raws=left.filter(x=>!own(x)).length;   // 没做满的不给「这段用原片」：那样连做好的部分也换回去了
  const when=x=>`第 ${x.from} 秒到 ${x.to} 秒的「${x.file}」`,raw=member?RAW_MEMBER:[...(every?[RAW_EVERY]:shorts?[RAW_SHORT]:[]),...(raws?[RAW]:[])].join('');
  // 等用户点「都照用」的：软件没把握，不替用户说他选过。seen 是这台电脑上有记录、只是对不上的
  if(left.every(x=>x.kind==='moved')){const seen=left.some(x=>x.seen),why=seen?CLASH:WHY.moved()[0],fix=member?WHY.moved()[2]:'',end='所以先没出片，免得露出没处理过的原画面';
    const text=[left.length===1?`${when(left[0])}在后期页处理过，${seen?'但':''}${why}。${end}。${fix||'确认要用的话，点「都照用」就行'}。`:`下面这几段在后期页处理过，${seen?'但':''}${why}。${end}${fix?'。'+fix:'；确认要用的话，点「都照用」一次全部确认'}：`,
      ...(left.length>1?left.slice(0,member?left.length:MOST).map(when):[]),...(left.length>1&&!member&&left.length>MOST?[`……和另外 ${left.length-MOST} 段`]:[]),keep,raw].filter(Boolean);
    return text.join(left.length===1?'':'\n').split(' 【称呼】 ').join(member?'成员':' 【称呼】 ');}
  // 用户自己退回的，前面那半句换掉：他没有选用
  const gave=left.every(x=>x.kind==='gave');
  const text=left.length===1?left.map(x=>{const [why,fix]=said(x);return `${when(x)}${gave?'':'在后期页处理过，你也选了用这一版，这次换不上'}：${why}。所以先没出片，免得露出没处理过的原画面。${fix}。${raw}`;})[0]
    :[gave?'这次先没出片，免得露出没处理过的原画面：':'有几段在后期页处理过、你也选了用这一版的画面这次换不上，所以先没出片，免得露出没处理过的原画面：',
      ...left.slice(0,member?left.length:MOST).map(x=>{const [why,fix]=said(x);return `${when(x)}：${why}。${fix}。`;}),
      ...(!member&&left.length>MOST?[`还有 ${left.length-MOST} 段换不上，先处理好上面这些再导出一次。`]:[]),...(keep?[keep]:[]),raw].join('\n');
  return member?text.split(' 【称呼】 ').join('成员'):text;
};
module.exports.WHY_AGAIN=WHY_AGAIN;module.exports.MOST=MOST;
// 单说一处：第几秒、为什么
module.exports.line=x=>`第 ${x.from} 秒到 ${x.to} 秒的「${x.file}」：${WHY[x.kind](x)[0]}`;
