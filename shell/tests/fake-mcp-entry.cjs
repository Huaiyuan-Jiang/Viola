// 真窗口自查用的假 mcp-entry（接口约定.md 第 1、3、4 节同样的形状）：命令指向 tests/fake_viola_mcp.py，不起模型、不花钱。
// 只在 CREATOR_SMOKE=1 且 CREATOR_HOOKUP_ENTRY 指到这个文件时被 into-others-ipc.cjs 用。
const path = require('node:path');
const python = process.env.CREATOR_PYTHON || 'python';
const server = path.join(__dirname, 'fake_viola_mcp.py');
exports.entry = async ({from}) => ({name: 'xiaowei', command: python, args: ['-B', server, '--from', String(from)]});
exports.snippet = async from => ({json: JSON.stringify({mcpServers: {xiaowei: {command: python, args: ['-B', server, '--from', String(from)]}}}, null, 2), cli: ''});
