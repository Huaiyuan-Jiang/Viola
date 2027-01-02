const {spawn} = require('node:child_process');
const {resolvePython} = require('./python-bin.cjs');
const env={...process.env};
if(!env.CREATOR_PYTHON && process.platform!=='win32') env.CREATOR_PYTHON = resolvePython(env);
process.env.electron_config_cache = require('node:path').join(__dirname,'node_modules','.electron-cache');
delete env.ELECTRON_RUN_AS_NODE;
// 不能带 windowsHide:true：Windows 会把「隐藏」写进 Electron 的启动信息，Electron 第一次显示主窗口时被系统按隐藏处理。
// Electron 是图形程序，本来就不会多出命令行窗口，用不着这个选项。tests/launch.test.cjs 守着。
const options={cwd:__dirname,env,stdio:'inherit',windowsHide:false};
module.exports={options};
if(require.main===module){
const child=spawn(require('electron'),['.',...process.argv.slice(2)],options);
child.on('error',e=>{console.error(e.message);process.exitCode=1;});
child.on('exit',code=>{process.exitCode=code||0;});
}
