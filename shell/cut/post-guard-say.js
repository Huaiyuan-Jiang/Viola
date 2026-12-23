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
const MOST=3;
// 真想用原片的那条路：窗口里就在原地点；成员替用户出片时，讲明不能替用户选
const RAW='真想用没处理过的原画面，点「这段用原片」。';
const RAW_MEMBER='要不要用没处理过的原画面只能由用户自己选，成员不能替用户选；真想用原片，请让用户在剪辑页点「导出」，拦下来的地方有「这段用原片」。';
module.exports=(left,member)=>{
  const said=x=>{const [why,fix,his]=WHY[x.kind](x);return [why,member&&his||fix];};
  const when=x=>`第 ${x.from} 秒到 ${x.to} 秒的「${x.file}」`,raw=member?RAW_MEMBER:RAW;
  const text=left.length===1?left.map(x=>{const [why,fix]=said(x);return `${when(x)}在后期页处理过，你也选了用这一版，这次换不上：${why}。所以先没出片，免得露出没处理过的原画面。${fix}。${raw}`;})[0]
    :['有几段在后期页处理过、你也选了用这一版的画面这次换不上，所以先没出片，免得露出没处理过的原画面：',
      ...left.slice(0,MOST).map(x=>{const [why,fix]=said(x);return `${when(x)}：${why}。${fix}。`;}),
      ...(left.length>MOST?[`还有 ${left.length-MOST} 段换不上，先处理好上面这些再导出一次。`]:[]),raw].join('\n');
  return member?text.split(' 【称呼】 ').join('成员'):text;
};
