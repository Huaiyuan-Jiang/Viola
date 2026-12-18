'use strict';
// 发更新的小工具（tools/make_update.py）借用软件自己的检查，保证「发出去的」和「装的时候查的」是同一份规矩：
//   node tool.cjs scan <程序文件夹>             列出范围内的文件（路径、sha256、大小），并指出路径不合规、json 或 js 读不懂的
//   node tool.cjs verify <输出文件夹> <公钥文件>  把做好的 latest.json、清单、文件内容照软件验的那样验一遍
//   node tool.cjs scope <路径清单文件>           清单（一行一个路径）里哪些是更新管得到的（软件认的「不要了」只能写这些）
// 结果都是一行 JSON 写到标准输出。
const fs = require('node:fs'), path = require('node:path'), zlib = require('node:zlib');
process.env.CREATOR_BOOT_NO_RUN = '1';
const boot = require('../boot.cjs');

function walk(root, rel, out, problems) {
  for (const e of fs.readdirSync(path.join(root, rel), {withFileTypes: true})) {
    const r = rel ? rel + '/' + e.name : e.name;
    if (e.isSymbolicLink()) { if (boot.inScope(r + '/')) problems.push(r + '：是链接'); continue; }
    if (e.isDirectory()) { if (!/^(runtime|\.git|node_modules)$/i.test(e.name) && !(rel === 'shell' && e.name === 'node_modules')) walk(root, r, out, problems); continue; }
    if (!e.isFile() || !boot.inScope(r)) continue;
    try { boot.safeRel(r); } catch { problems.push(r + '：路径不合规'); continue; }
    const b = fs.readFileSync(path.join(root, r)), why = boot.lightCheck(r, b);
    if (why) problems.push(r + '：' + why);
    out.push({path: r, sha256: boot.sha256(b), size: b.length});
  }
}
function scan(root) {
  const files = [], problems = [], frozen = {};
  walk(root, '', files, problems);
  for (const f of boot.FROZEN) { try { frozen[f] = boot.sha256(fs.readFileSync(path.join(root, ...f.split('/')))); } catch { frozen[f] = null; } }
  files.sort((a, b) => a.path < b.path ? -1 : 1);
  return {files, problems, frozen};
}
function verify(out, keysFile) {
  const ctx = boot.loadKeys(keysFile);
  const lb = fs.readFileSync(path.join(out, 'latest.json')), latest = boot.parseLatest(lb, fs.readFileSync(path.join(out, 'latest.sig'), 'utf8'), ctx);
  const m = boot.parseManifest(fs.readFileSync(path.join(out, latest.manifest)), latest);
  for (const f of m.files) {
    const z = fs.readFileSync(path.join(out, 'b', f.sha256 + '.z')), raw = zlib.inflateSync(z, {maxOutputLength: f.size + 1});
    if (z.length !== f.zsize || raw.length !== f.size || boot.sha256(raw) !== f.sha256) throw Error('文件对不上：' + f.path);
  }
  return {ok: true, seq: latest.seq, version: latest.version, files: m.files.length};
}
function scope(listFile) {   // 原样返回（不去空格）：调用的一方按原样比对哪些被筛掉了
  const ok = [];
  for (const r of fs.readFileSync(listFile, 'utf8').split(/\r?\n/).filter(Boolean)) { try { boot.safeRel(r); if (boot.inScope(r)) ok.push(r); } catch {} }
  return {ok: true, paths: ok};
}
if (require.main === module) {
  try {
    const [cmd, a, b] = process.argv.slice(2);
    const r = cmd === 'scan' ? scan(a) : cmd === 'verify' ? verify(a, b) : cmd === 'scope' ? scope(a) : (() => { throw Error('不认识的命令'); })();
    process.stdout.write(JSON.stringify(r) + '\n');
  } catch (e) { process.stdout.write(JSON.stringify({ok: false, error: String(e && e.message || e), code: e && e.code || ''}) + '\n'); process.exitCode = 1; }
}
module.exports = {scan, verify, scope};
