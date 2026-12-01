// 兼容旧检查入口；第二版使用独立端口和测试数据，避免向正式任务列表添加测试任务。
const {spawnSync}=require('node:child_process');
const path=require('node:path');
const fs=require('node:fs');
const venv=path.resolve(__dirname,'../.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
const python=process.env.JY_PYTHON||(fs.existsSync(venv)?venv:'python');
const result=spawnSync(python,
  ['-X','utf8','-B',path.join(__dirname,'workbench_v2_check.py')],
  {cwd:path.resolve(__dirname,'..'),stdio:'inherit',windowsHide:true});
if(result.error)throw result.error;
process.exitCode=result.status??1;
