// 出片前拦下来时说的话（post-guard.cjs）。left：[{from, to, file, job, kind, dir, others}]，按时间先后。
// 「【称呼】」由导出窗口换成用户给成员起的名字；成员替用户出片时（member）换成「成员」。
'use strict';
const list=names=>names.map(n=>`「${n}」`).join('');
const WHY={
  film:x=>['处理好的「成片.mp4」不在原处了（可能被删掉、挪走或改了名）',`把「成片.mp4」放回「后期/${x.dir}」，或者请 【称呼】 重新做一次`],
  gone:x=>['这件后期已经不在项目里了',`把「${x.dir}」文件夹放回「后期」里，或者请 【称呼】 重新做一次`],
  again:()=>['你点「用这一版」之后，处理结果或要求又改过','到后期页看一遍新的结果，再点一次「用这一版」'],
  clash:x=>[`${x.names.map(([no,n])=>`${no}「${n}」`).join('和 ')}都改了这一段，软件分不清该用哪一件`,'到后期页退回其中一件'],
  above:x=>[`后面又接着它做了${list(x.others)}，但那一件还没点「用这一版」，或者没覆盖整段`,`到后期页给${list(x.others)}点「用这一版」，或者把两件都退回原片`],
  below:x=>[`它是接着 ${x.names.map(([no,n])=>`${no}「${n}」`).join('')}做的，但那一件还没点「用这一版」，或者画面已经对不上了`,`到后期页看看 ${x.names.map(([no,n])=>`${no}「${n}」`).join('')}，确认没问题后给它点「用这一版」`],
  busy:()=>['有文件正被别的软件占着，暂时读不了','关掉正在用它的软件，再导出一次'],
  off:()=>['这一段被改成了用原片，但不是你自己选的','点一下「换回处理画面」','把时间线里这一段的「用原片」去掉，或者请用户在剪辑页点「导出」，在拦下来的地方点「换回处理画面」'],   // 第三句是说给成员的：成员那里没有按钮
  twin:x=>[`这一份和你处理过的${list(x.others)}内容一样，但不是同一个文件`,`把这一段换成${list(x.others)}`],
  other:()=>['软件没法把处理好的画面对上这一段','请 【称呼】 重新做一次'],
  changed:()=>['这份素材后来换过或改过（比如重新压缩过），和当时处理的那份不一样了','把原来的那份放回来，或者请 【称呼】 照现在这份重新做一次'],
};
const MOST=3;   // 窗口里一次最多列这么多；退给成员的每一处都列，它写的原因管的就是列出来的这些
// 真想用原片的那条路：窗口里就在原地点；成员替用户出片时只退一次，它看过、写一句原因就照出
const RAW='真想用没处理过的原画面，点「这段用原片」。';
const RAW_MEMBER='如果确实有问题，照上面说的把这几秒换成处理过的画面再出。如果看过没问题，或者用户就是要没处理过的原画面，在原来的命令后面加上 --keep-raw "一句原因" 就能照出，同一处不会再退回；这句原因交片时会原样给用户看。不要为了避开这道提醒而删掉这一段、挪开它、换素材或改时长。';
// 成员写的原因不像一句话时，接在后面
const WHY_AGAIN='请把原因写成一句完整的话，说清楚为什么这几秒可以用没处理过的原画面，不要只写「继续」「没问题」这类空话；这句原因会原样给用户看。';
module.exports=(left,member)=>{
  const said=x=>{const [why,fix,his]=WHY[x.kind](x);return [why,member&&his||fix];};
  const when=x=>`第 ${x.from} 秒到 ${x.to} 秒的「${x.file}」`,raw=member?RAW_MEMBER:RAW;
  const text=left.length===1?left.map(x=>{const [why,fix]=said(x);return `${when(x)}在后期页处理过，你也选了用这一版，这次换不上：${why}。所以先没出片，免得露出没处理过的原画面。${fix}。${raw}`;})[0]
    :['有几段在后期页处理过、你也选了用这一版的画面这次换不上，所以先没出片，免得露出没处理过的原画面：',
      ...left.slice(0,member?left.length:MOST).map(x=>{const [why,fix]=said(x);return `${when(x)}：${why}。${fix}。`;}),
      ...(!member&&left.length>MOST?[`还有 ${left.length-MOST} 段换不上，先处理好上面这些再导出一次。`]:[]),raw].join('\n');
  return member?text.split(' 【称呼】 ').join('成员'):text;
};
module.exports.WHY_AGAIN=WHY_AGAIN;
