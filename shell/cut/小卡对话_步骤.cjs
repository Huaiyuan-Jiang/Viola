// 预览自查.cjs 的另一套步骤：node cut/预览自查.cjs <输出文件夹> 小卡对话_步骤.cjs（在看不见的软件窗口里跑）。
// 第一次用到时的小卡摆上、来新话、收走以后，剪辑页和项目页的对话还停不停在最新一句，往回翻着的动没动；加成员的弹窗开着时小卡等不等。
// 「看得见最新一句」要两样都对：离最底下是 0，最新那一句整句都露在外面。
// 剪辑页右栏矮的几种窗口里小卡要收成标题加一句话，窗口高的要整张摆；收着时键盘能展开、收回，展开以后说话框那一块一动不动。
const fs=require('node:fs'),path=require('node:path');
exports.run=async({win,js,wait,step,shot,pause})=>{
  try{win.webContents.debugger.attach('1.3');}catch{}await win.webContents.debugger.sendCommand('Emulation.setFocusEmulationEnabled',{enabled:true});win.webContents.beginFrameSubscription(false,()=>{});
  const log=[],rec=(n,ok,d)=>{log.push([n,!!ok,d]);step(n,ok,d);fs.writeFileSync(path.join(process.env.CREATOR_CUT_OUT,'小卡对话.json'),JSON.stringify(log,null,1));};
  await js("document.hasFocus=()=>true;0");
  // 看过的不再出，所以每次借一个这一趟用不到的功能名，字换成要看的那一张（图标是借来的那个）
  const spare=['clients','queueTab','versions','automation','usage','key','flows','search','manager','inbox','board','lanes','timer','quota','canvas','post'];
  const lend=k=>{const n=spare.shift();if(!n)throw Error('借来的功能名用完了');return js(`(()=>{CreatorFeatureHelp.cancel();const F=CreatorFeatureCopy.features;F['${n}']=F['${k}'];return '${n}';})()`);};
  // 页面自己点出来的那一张也换成没看过的名字
  const swap=async k=>{const n=await lend(k);await js(`(()=>{const o=window.CreatorFeatureHelp;window.CreatorFeatureHelp={...o,visit:(k,p)=>o.visit(k==='${k}'?'${n}':k,p)};})();0`);return n;};
  const show=async k=>{const n=await lend(k);await js(`CreatorFeatureHelp.visit('${n}');0`);return n;};
  const read=n=>js(`localStorage.getItem('creator.featureHelp.v1.${n}')`);
  const done=async()=>{await js("document.querySelector('.fh-note .fh-done')?.click();0");await pause(700);};
  const note="(()=>{const n=document.querySelector('.fh-note');if(!n)return null;const d=n.querySelector('.fh-done').getBoundingClientRect(),t=document.elementFromPoint(d.left+d.width/2,d.top+d.height/2);return {f:n.dataset.feature,at:n.parentNode.id||n.parentNode.className,h:Math.round(n.getBoundingClientRect().height),收着:n.classList.contains('fh-short'),展开:n.classList.contains('fh-open'),doneOk:!!t&&!!t.closest('.fh-done')};})()";
  const look=(box,msg)=>js(`(()=>{const c=document.querySelector('${box}'),m=[...c.querySelectorAll('${msg}')].filter(e=>e.getClientRects().length).pop(),cr=c.getBoundingClientRect(),r=m&&m.getBoundingClientRect();
    return {高:c.clientHeight,离底:Math.round(c.scrollHeight-c.scrollTop-c.clientHeight),位置:Math.round(c.scrollTop),最新:m&&m.textContent.trim().slice(-16),最新高:r&&Math.round(r.height),最新露出:m?Math.round(Math.max(0,Math.min(r.bottom,cr.bottom)-Math.max(r.top,cr.top))):0,看全了:!!m&&r.top>=cr.top-.5&&r.bottom<=cr.bottom+.5,小卡:${note},有新消息的提示:!!document.querySelector('.cut-chat-hd .cut-locate:not(.hidden)')};})()`);
  const cut=()=>look('.cut-chat-list','.cut-msg'),chat=()=>look('#chat','.msg');
  const say=async t=>{const n=await js("creatorPage.getSnapshot().eventTotal||0");await js("Promise.resolve(submitComposer("+JSON.stringify(t)+",true)).then(()=>0,e=>String(e))");await wait("(creatorPage.getSnapshot().eventTotal||0)>"+n,20000);await wait("!creatorPage.getSnapshot().busy",40000);await pause(1200);};
  const end=x=>x.离底===0,seen=x=>end(x)&&x.看全了;
  await js("CreatorFeatureHelp.cancel();0");
  for(let i=0;i<4;i++)await say('第'+(i+1)+'件事：'+['把开头的江边航拍往前挪','采访里咳嗽那两秒剪掉','结尾加一张鸣谢名单','片名换成更大的字'][i]+'，做完告诉我一声，另外顺便看看画面稳不稳、声音大小合不合适。');

  // 照用户那样第一次点「剪辑」
  win.setContentSize(1280,860);await pause(400);
  await swap('cut');
  await js("document.querySelector('#cut-btn').click();0");const tr=[];for(let i=0;i<12;i++){await pause(200);tr.push(await js("(()=>{const n=document.querySelector('.fh-note'),c=document.querySelector('.cut-chat-list');return [n&&(n.parentNode.id||n.parentNode.className),c&&Math.round(c.scrollHeight-c.scrollTop-c.clientHeight),c&&c.clientHeight];})()"));}
  {const x=await cut();await shot('1_第一次点剪辑');rec('第一次点「剪辑」：小卡摆着，最新一句看得见',seen(x)&&x.小卡&&x.小卡.at==='cut-chat',{x,每两百毫秒:tr});}
  // 说话框那一块：框、发送、「附上」那一行各在哪、正中点不点得到；小卡的底边有没有越过说话框的上沿
  const FORM="(()=>{const f=document.querySelector('.cut-chat-form'),n=document.querySelector('.fh-note'),q=e=>{const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return [Math.round(r.top),Math.round(r.bottom),!!t&&(t===e||e.contains(t)||!!t.closest('label')&&t.closest('label')===e)];};const c=n&&n.querySelector('.fh-copy');return {框:q(f).slice(0,2),打字:q(f.querySelector('.cut-chat-in')),发送:q(f.querySelector('.cut-chat-send')),附上:f.querySelector('.cut-chat-attach').getClientRects().length?q(f.querySelector('.cut-chat-attach')):null,小卡底:n?Math.round(n.getBoundingClientRect().bottom):null,全文:c&&c.getClientRects().length?[c.clientHeight,c.scrollHeight]:null};})()";
  const key=async(k,code,shift)=>{for(const type of ['rawKeyDown','char','keyUp'])if(type!=='char'||k==='Enter'||k===' ')await win.webContents.debugger.sendCommand('Input.dispatchKeyEvent',{type,key:k,code:k===' '?'Space':k,windowsVirtualKeyCode:code,modifiers:shift?8:0,...(type==='char'?{text:k==='Enter'?'\r':k}:{})});await pause(350);};
  const at=()=>js("(e=>e&&(String(e.className).split(' ')[0]||e.tagName))(document.activeElement)");
  for(const [w,h] of [[1366,728],[1280,720],[960,650]]){
    await done();win.setContentSize(w,h);await pause(700);await js("(c=>c.scrollTop=c.scrollHeight)(document.querySelector('.cut-chat-list'));0");await pause(300);
    const f0=await js(FORM);await show('cut');await pause(900);const a=await cut(),f1=await js(FORM);await shot(`4_收着_${w}`);
    rec(`剪辑页 ${w}x${h}：小卡收成标题加一句话，最新一句整句看得见，说话框没动`,seen(a)&&a.小卡.收着&&!a.小卡.展开&&a.小卡.doneOk&&f1.框+''===f0.框+''&&f1.小卡底<=f1.框[0],{a,f0,f1});
    // 键盘：从说话框往回按 Tab 到小箭头，回车展开，空格收回
    await js("document.querySelector('.cut-chat-in').focus();0");const path=[];for(let i=0;i<4&&path.at(-1)!=='fh-more';i++){await key('Tab',9,true);path.push(await at());}
    await key('Enter',13);const b=await cut(),f2=await js(FORM),say=await js("(m=>[m.title,m.getAttribute('aria-label'),m.getAttribute('aria-expanded')])(document.querySelector('.fh-more'))");await shot(`4_展开_${w}`);
    const same=k=>JSON.stringify(f2[k])===JSON.stringify(f0[k]);
    rec(`剪辑页 ${w}x${h}：回车展开，说话框、发送和「附上」那一行一动不动、都点得到，小卡只到说话框上沿，全文放不下就自己滚`,path.at(-1)==='fh-more'&&b.小卡.展开&&b.小卡.doneOk&&end(b)&&['框','打字','发送','附上'].every(same)&&f2.打字[2]&&f2.发送[2]&&(!f2.附上||f2.附上[2])&&f2.小卡底<=f2.框[0]&&f2.全文&&f2.全文[0]>=20,{path,b,f2,say});
    if(f2.全文[1]>f2.全文[0]+1){await key('Tab',9);const p=await at();for(let i=0;i<12;i++)await key('ArrowDown',40);const top=await js("(c=>[c.scrollTop,c.scrollHeight-c.clientHeight])(document.querySelector('.fh-copy'))");rec(`剪辑页 ${w}x${h}：全文放不下时键盘也能滚到底`,p==='fh-copy'&&top[0]>0&&top[0]>=top[1]-1,{停在:p,滚到:top});await key('Tab',9,true);}
    else await js("document.querySelector('.fh-more').focus();0");
    await key(' ',32);const c=await cut();rec(`剪辑页 ${w}x${h}：空格收回去，最新一句还整句看得见`,seen(c)&&c.小卡.收着&&!c.小卡.展开,{c,停在:await at()});}
  for(const [w,h] of [[1440,860],[1920,1040]]){await done();win.setContentSize(w,h);await pause(700);await js("(c=>c.scrollTop=c.scrollHeight)(document.querySelector('.cut-chat-list'));0");await show('cut');await pause(900);const a=await cut();await shot(`5_整张_${w}`);rec(`剪辑页 ${w}x${h}：放得下，整张摆`,seen(a)&&a.小卡&&!a.小卡.收着,a);
    if(w===1440){const low=k=>js(`CutPage.act.setSide('${k}');[document.querySelector('.cut-side').classList.contains('has-low'),document.querySelector('.fh-note').getClientRects().length]`);   // 右栏下半打开（成员动态、选中片段的属性都走这一条），小卡先让开
      const hid=await low('live');await pause(1500);const away=await cut();const back=await low('chat');await pause(900);const x=await cut();rec('右栏下半打开时小卡让开，收走以后还是整张，停在最新一句',hid[0]&&!hid[1]&&!back[0]&&back[1]>0&&!x.小卡.收着&&seen(x),{打开:hid,对话高:away.高,收走:back,回来:x});
      win.setContentSize(1366,728);await pause(1200);const b=await cut();win.setContentSize(1440,860);await pause(1200);const c=await cut();rec('摆着时把窗口拉矮就收，拉高又摆回整张，都停在最新一句',seen(b)&&b.小卡.收着&&seen(c)&&!c.小卡.收着,{矮:b,高:c});}}
  for(const [w,h] of [[1280,860],[960,650]]){
    await done();win.setContentSize(w,h);await pause(700);await js("(c=>c.scrollTop=c.scrollHeight)(document.querySelector('.cut-chat-list'));0");await pause(300);
    const a=await cut();await show('cut');await pause(900);const b=await cut();
    await say('小卡摆着的时候又来一句新的，看它跟不跟到底。');const c=await cut();await shot(`2_剪辑_${w}_来新话`);await done();const d=await cut();await shot(`2_剪辑_${w}_收走以后`);
    const all={小卡前:a,小卡来:b,来新话:c,收走:d};
    rec(`剪辑页 ${w}x${h} 停在最新一句：小卡来、来新话、收走以后都还在最底下`,b.小卡&&!d.小卡&&[a,b,c,d].every(end),all);
    rec(`剪辑页 ${w}x${h}：没有小卡时、收走以后，最新一句整句看得见`,[a,d].every(seen),{小卡前:a,收走:d});
    rec(`剪辑页 ${w}x${h}：小卡摆着、来新话时，最新一句整句看得见`,[b,c].every(seen),{小卡来:b,来新话:c});
    await js("document.querySelector('.cut-chat-list').scrollTop=120;0");await pause(300);const e=await cut();await show('cut');await pause(900);const f=await cut();await say('用户在翻旧话的时候来一句，不该拽他。');const g=await cut();await done();const i=await cut();
    rec(`剪辑页 ${w}x${h} 往回翻着：小卡来、来新话、收走都不动他`,e.离底>60&&f.小卡&&[f,g,i].every(x=>x.位置===e.位置),{翻到:e,小卡来:f,来新话:g,收走:i});
    // 20 秒自己收走的也一样
    if(w===1280){await js("(c=>c.scrollTop=c.scrollHeight)(document.querySelector('.cut-chat-list'));0");await pause(300);await show('cut');const t0=Date.now();const gone=await wait("!document.querySelector('.fh-note')",26000);await pause(300);const x=await cut();rec('剪辑页：没人管，20 秒自己收走以后还在最新一句',gone&&seen(x),{毫秒:Date.now()-t0,x});}
  }
  // 项目页走同一段
  win.setContentSize(1280,860);await js("creatorPage.page('project');0");await pause(900);await done();
  {await js("(c=>c.scrollTop=c.scrollHeight)(document.querySelector('#chat'));0");await pause(400);const a=await chat();await show('project');await pause(900);const b=await chat();await say('项目页小卡摆着的时候来一句。');const c=await chat();await done();const d=await chat();
    rec('项目页停在最底下：小卡来、来新话、收走以后，最新一句都整句看得见',b.小卡&&!d.小卡&&[a,b,c,d].every(seen),{小卡前:a,小卡来:b,来新话:c,收走:d});
    await js("document.querySelector('#chat').scrollTop=60;0");await pause(500);const e=await chat();await show('project');await pause(900);const f=await chat();await done();const g=await chat();
    rec('项目页往回翻着：不动他',e.离底>40&&f.小卡&&f.位置===e.位置&&g.位置===e.位置,{翻到:e,小卡来:f,收走:g});}
  // 加成员的弹窗
  {const K=await swap('members'),open=()=>js("document.querySelector('#member-add').click();0"),close=async()=>{await js("document.querySelector('.bw-mask')?.dispatchEvent(new MouseEvent('mousedown',{bubbles:true}));0");return wait("!document.querySelector('.bw-mask')",3000);};
    await js("CreatorFeatureHelp.cancel();0");await open();const t0=Date.now();let out=0,mask=0;while(Date.now()-t0<23000){if(await js(note))out++;if(await js("!!document.querySelector('.bw-mask')"))mask++;await pause(500);}
    const r1=await read(K);await shot('3_加成员弹窗开着');rec('加成员弹窗开着 23 秒：小卡没摆在后面，也没记成看过',mask>30&&out===0&&r1===null,{看了几次:mask,露出来几次:out,记成看过:r1});
    const shut=await close();await pause(800);const n=await js(note);await shot('3_弹窗关了以后');rec('弹窗关了：小卡出来，按得到',shut&&n&&n.f===K&&n.doneOk,n);
    await open();await pause(1200);const under=await js(note);await close();await pause(800);const again=await js(note);rec('摆着时又开弹窗：先收，关了接着摆',!under&&again&&again.doneOk&&await read(K)===null,{开着:under,关了:again});
    await done();const r2=await read(K);await open();await pause(1200);await close();await pause(1500);const n3=await js(note);rec('点过「知道了」：再开再关弹窗，不再出',r2==='1'&&!n3,{记成看过:r2,又出来:n3});}
};
