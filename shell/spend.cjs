'use strict';
// 一把付费钥匙一份账，桥接和核心关掉都不清。只记答复的摘要和已用量，不从磁盘重建。
// 只接受本机带签名的 96 字节。前 64 字节是随机数、摘要、原用量、新用量，最后 32 字节是签名。
// 比较和增加之间不能让出执行权。断线也不撤销。独立服务见 headless/spend.py。
const crypto = require('node:crypto');
const net = require('node:net');

function remember(secret) {
  const used = new Map();
  const sign = (kind, body) => crypto.createHmac('sha256', secret).update(kind).update(body).digest();
  const server = net.createServer(socket => {
    socket.on('error', () => socket.destroy());
    const timer = setTimeout(() => socket.destroy(), 3000);
    socket.on('close', () => clearTimeout(timer));
    const packet = Buffer.alloc(96);
    let size = 0;
    socket.on('data', chunk => {
      if (size + chunk.length > packet.length) return socket.destroy();
      size += chunk.copy(packet, size);
      if (size !== packet.length) return;
      const body = packet.subarray(0, 64);
      if (!crypto.timingSafeEqual(packet.subarray(64), sign('take', body))) return socket.destroy();
      const id = body.toString('hex', 16, 48), was = body.readBigUInt64BE(48), next = body.readBigUInt64BE(56);
      const ok = (used.get(id) || 0n) === was && next >= was;
      if (ok && next > was) used.set(id, next);
      socket.end(sign(ok ? 'ok' : 'used', body));
    });
  });
  server.on('error', () => {});   // 端口 0 表示没接上，扣费处会说明原因并停下
  server.listen(0, '127.0.0.1').unref();
  return () => ((server.address() || {}).port || 0) + ':' + secret;
}

module.exports = {remember};
