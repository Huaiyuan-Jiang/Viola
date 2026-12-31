// 原样带进小薇工程文件（.viola）的素材，先去掉里面看不见的字：标题、作者、备注、拍摄地点、章节、内嵌字幕、缩略图、藏在文件末尾的东西。画面和声音一个字节不改。
// 截过的小片重新编码过，本来就没有这些。图片在这里直接拆开、留下画面要用的几块；视频和录音由 project-pack.cjs 不重新编码地换一次外壳。
//   image(原文)   回去干净的一份；本来就干净的原样回；拆不开、不认识的格式回 null，调用的那边照实说一声
//   cube(原文)    调色文件：去掉备注和标题
//   tagged(ffprobe 给的 JSON)   视频、录音里有没有看不见的字
'use strict';
const u32=(b,p)=>b.readUInt32BE(p),latin=(b,a,z)=>b.toString('latin1',a,z);

// 拍的时候手机横着竖着（EXIF 的方向）：1 是正的，没写当成正的
function turn(b){if(b.length<8)return 1;const le=latin(b,0,2)==='II',u16=p=>p+2<=b.length?(le?b.readUInt16LE(p):b.readUInt16BE(p)):0,ifd=(le?b.readUInt32LE(4):b.readUInt32BE(4));for(let k=0,n=u16(ifd);k<n&&k<500;k++)if(u16(ifd+2+k*12)===0x112)return u16(ifd+2+k*12+8)||1;return 1;}
const TURNED=n=>Buffer.from([0xff,0xe1,0,34,...Buffer.from('Exif\0\0MM\0*','latin1'),0,0,0,8,0,1,1,0x12,0,3,0,0,0,1,0,n,0,0,0,0,0,0]);   // 只写着方向的一小段

function jpeg(b){const out=[b.subarray(0,2)];let p=2,way=1,put=1;
  for(;;){if(b[p]!==0xff)return null;while(b[p+1]===0xff)p++;const m=b[p+1];if(m===undefined)return null;if(m===0xd9){out.push(b.subarray(p,p+2));break;}
    if(m===1||m>=0xd0&&m<=0xd7){out.push(b.subarray(p,p+2));p+=2;continue;}if(p+4>b.length)return null;
    const end=p+2+b.readUInt16BE(p+2);if(end>b.length||end<p+4)return null;const name=latin(b,p+4,Math.min(end,p+20));let keep=true;
    if(m>=0xe0&&m<=0xef)keep=m===0xe0&&name.startsWith('JFIF\0')||m===0xe2&&name.startsWith('ICC_PROFILE\0')||m===0xee&&name.startsWith('Adobe');else if(m===0xfe)keep=false;
    if(m===0xe1&&name.startsWith('Exif\0\0'))way=turn(b.subarray(p+10,end));
    if(m===0xe0&&keep&&end-p>18){out.push(Buffer.from([0xff,0xe0,0,16]),b.subarray(p+4,p+16),Buffer.from([0,0]));keep=false;put=out.length;}   // JFIF 里也可能塞着一张缩略图
    else if(keep){out.push(b.subarray(p,end));if(m===0xe0)put=out.length;}
    p=end;if(m!==0xda)continue;
    // 画面的数据：一直到下一个真正的记号
    let q=p;while(q+1<b.length&&!(b[q]===0xff&&b[q+1]!==0&&b[q+1]!==0xff&&!(b[q+1]>=0xd0&&b[q+1]<=0xd7)))q++;if(q+1>=b.length)return null;out.push(b.subarray(p,q));p=q;}
  if(way>=2&&way<=8)out.splice(put,0,TURNED(way));return Buffer.concat(out);}

const PNG=/^(IHDR|PLTE|IDAT|IEND|tRNS|cHRM|gAMA|iCCP|sBIT|sRGB|bKGD|pHYs|cICP|mDCV|cLLI|acTL|fcTL|fdAT)$/;
function png(b){const out=[b.subarray(0,8)];for(let p=8;p+12<=b.length;){const end=p+12+u32(b,p),kind=latin(b,p+4,p+8);if(end>b.length)return null;if(kind==='eXIf'&&turn(b.subarray(p+8,end-4))!==1)return null;if(PNG.test(kind))out.push(b.subarray(p,end));if(kind==='IEND')return Buffer.concat(out);p=end;}return null;}

function webp(b){const size=b.readUInt32LE(4)+8,out=[];if(size>b.length)return null;for(let p=12;p+8<=size;){const kind=latin(b,p,p+4),n=b.readUInt32LE(p+4),end=p+8+n+n%2;if(p+8+n>size)return null;
    if(kind==='EXIF'){const x=b.subarray(p+8,p+8+n);if(turn(latin(x,0,4)==='Exif'?x.subarray(6):x)!==1)return null;}
    else if(/^(VP8 |VP8L|ALPH|ICCP|ANIM|ANMF)$/.test(kind))out.push(b.subarray(p,Math.min(end,size)));else if(kind==='VP8X'){const x=Buffer.from(b.subarray(p,end));x[8]&=~0x0c;out.push(x);}p=end;}
  const body=Buffer.concat(out),head=Buffer.from(b.subarray(0,12));head.writeUInt32LE(body.length+4,4);return Buffer.concat([head,body]);}

function gif(b){let p=13+(b[10]&0x80?3<<((b[10]&7)+1):0);const out=[b.subarray(0,p)],skip=q=>{while(q<b.length&&b[q])q+=b[q]+1;return q+1;};
  while(p<b.length){const at=p;if(b[p]===0x3b){out.push(b.subarray(p,p+1));return Buffer.concat(out);}
    if(b[p]===0x21){const kind=b[p+1],name=kind===0xff?latin(b,p+3,p+14):'';p=skip(p+2);if(p>b.length)return null;if(kind===0xf9||/^(NETSCAPE2\.0|ANIMEXTS1\.0)$/.test(name))out.push(b.subarray(at,p));}
    else if(b[p]===0x2c){const f=b[p+9];p=skip(p+11+(f&0x80?3<<((f&7)+1):0));if(p>b.length)return null;out.push(b.subarray(at,p));}else return null;}
  return null;}

function image(b){try{
  if(b[0]===0xff&&b[1]===0xd8)return jpeg(b);if(latin(b,0,8)==='\x89PNG\r\n\x1a\n')return png(b);if(latin(b,0,4)==='RIFF'&&latin(b,8,12)==='WEBP')return webp(b);if(/^GIF8[79]a/.test(latin(b,0,6)))return gif(b);
  if(latin(b,0,2)==='BM')return b.length>=b.readUInt32LE(2)&&b.readUInt32LE(2)>54?Buffer.from(b.subarray(0,b.readUInt32LE(2))):null;}catch{}return null;}

const cube=b=>Buffer.from(b.toString('utf8').replace(/^\uFEFF/,'').split(/\r?\n/).filter(l=>!/^\s*(#|TITLE\b)/i.test(l)).join('\n'));

// 只说怎么放的那几样不算：编码程序的名字、语种、时长、拍的时候的时间码
const PLAIN=/^(major_brand|minor_version|compatible_brands|encoder|encoded_by|handler_name|vendor_id|language|creation_time|timecode|duration|rotate|alpha_mode|bps(-.*)?|duration-.*|number_of_(frames|bytes)(-.*)?|_statistics_.*|source_id.*|track|variant_bitrate|service_name|service_provider|stereo_mode)$/i;
function tagged(j){const own=x=>Object.entries(x&&x.tags||{}).some(([k,v])=>!PLAIN.test(k)&&String(v||'').trim());const list=j&&Array.isArray(j.streams)?j.streams:[];
  return own(j&&j.format)||list.some(s=>own(s)||/^(subtitle|attachment)$/.test(s.codec_type)||s.codec_type==='data'&&s.codec_tag_string!=='tmcd'||!!(s.disposition&&s.disposition.attached_pic))||!!(j&&Array.isArray(j.chapters)&&j.chapters.length);}
module.exports={image,cube,tagged};
