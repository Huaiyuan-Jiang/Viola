// 窗口替用户写了「只有用户能改」的文件（设置里选的规矩、并行档位、检查确认表、外部工具开关……）以后留一张回执。
// 成员干活时，台子一轮开始封存用户文件夹、一轮结束把别人改的改回去（core/gate/facts.py 的 seal、unseal）；窗口的写是它自己另起的进程做的，
// 原来台子认不出，用户在这期间改的设置一轮结束就被悄悄改回。现在窗口启动时在内存里生成一把钥匙，只经环境变量交给自己起的后台进程
// （桥接、核心的小进程、外部工具设置），它们一加载 facts.py 就把这个变量从自己的环境里拿掉，成员的进程拿不到。回执用这把钥匙签名，
// 台子只认签名对得上、晚于这一轮封存的回执，内容也要和文件现在的一样。钥匙不写进任何文件。回执的格式和 facts.py 的 _receipt 一致。
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const KEY = crypto.randomBytes(32).toString('hex');
const VERSION = 'creator-user-wrote-2', NAME = 'CREATOR_WINDOW_KEY';

// 交给自己起的后台进程的环境：多带这把钥匙。只给软件自己的进程用
const spend = require('./spend.cjs').remember(crypto.createHmac('sha256', KEY).update('creator-spend-1').digest('hex'));
function withKey(env, paying = false) {
  return {...env, [NAME]: KEY, ...(paying ? {CREATOR_SPEND_KEY: spend()} : {})};
}

// 现在的墙钟，纳秒，和 Python 的 time.time_ns() 读同一个系统时钟（改过系统时间也一样；只精确到毫秒，差的那一点只会让回执显得更早、被当成没有）
function nowNs() { return BigInt(Date.now()) * 1000000n; }

// 窗口要把 file 写成 data（Buffer 或字符串；null 是要删掉它）：在写之前调，台子的改回不会卡在写完和留回执之间。写不成回执不报错：最多是这次改动照旧被改回
function vouch(userDir, file, data) {
  try {
    const digest = data === null ? 'gone' : crypto.createHash('sha256').update(data).digest('hex');
    const nonce = crypto.randomBytes(8).toString('hex'), t = String(nowNs()), where = path.resolve(file);
    const mac = crypto.createHmac('sha256', KEY).update([VERSION, nonce, where, digest, t].join('\n'), 'utf8').digest('hex');
    const dir = path.join(userDir, '信箱', '用户改的');
    fs.mkdirSync(path.join(dir, '内容'), {recursive: true});
    // 写下的内容按摘要另存一份：之后被别人改了，台子改回时能还用户这一版（facts.py 的 _users，先核摘要）
    const kept = path.join(dir, '内容', digest), size = data === null ? 0 : Buffer.byteLength(data);
    if (data !== null && size <= 2 * 1024 * 1024 && !fs.existsSync(kept)) { fs.writeFileSync(kept + '.' + process.pid + '.tmp', data); fs.renameSync(kept + '.' + process.pid + '.tmp', kept); }
    const out = path.join(dir, `${t}-${nonce}.json`), tmp = out + '.tmp';
    fs.writeFileSync(tmp, JSON.stringify({v: VERSION, nonce, path: where, digest, t, mac}), 'utf8');
    fs.renameSync(tmp, out);
    return true;
  } catch (e) { return false; }
}

module.exports = {withKey, vouch, NAME, VERSION};
