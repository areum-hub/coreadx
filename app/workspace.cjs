'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const REQUIRED = ["core/api_server.py", "core/collaboration.py", "core/delegation_v16.py", "core/git_review_v13.py", "core/knowledge.py", "core/memory_v15.py", "core/monitor.py", "core/operations_v19.py", "core/orchestrator.py", "core/pipeline_v18.py", "core/release.py", "core/repair_v17.py", "core/runtime_binding.py", "core/security_v09.py", "core/task_manager.py", "core/testing_v14.py", "core/workflow.py", "core/workspace_v12.py", "runtime/async_hermes_adapter.py", "runtime/hermes_adapter.py", "runtime/provider.py", "studio/alpha/app.js", "studio/alpha/index.html", "studio/alpha/style.css", "agents/registry.json", "config/security_v09.json", "config/platform.json"];
const PYTHON = ['python.exe','python314.dll','python314.zip','python314._pth','_sqlite3.pyd','sqlite3.dll','_ssl.pyd'];
function verify(root, files) {
  for (const name of files) {
    const item = path.join(root,name);
    if (!fs.existsSync(item) || !fs.statSync(item).isFile()) throw Error('Missing required file: '+item+'\nNo existing files have been overwritten.');
  }
}
function provision(root, source, files) {
  if (fs.existsSync(root)) { verify(root,files); return false; }
  verify(source,files);
  fs.mkdirSync(path.dirname(root),{recursive:true});
  const temp = root+'.install-'+crypto.randomUUID();
  try {
    fs.cpSync(source,temp,{recursive:true,errorOnExist:true,force:false});
    verify(temp,files);
    if (fs.existsSync(root)) throw Error('Destination appeared during installation; existing files preserved.');
    fs.renameSync(temp,root);
    return true;
  } finally { if(fs.existsSync(temp)) fs.rmSync(temp,{recursive:true,force:true}); }
}
function ensureWorkspace(root,source){
  const created = provision(root,source,REQUIRED);
  const marker = fs.readFileSync(path.join(root,'core/release.py'),'utf8');
  if (!/^VERSION = "2\.0\.0-rc\.1"$/m.test(marker.replace(/\r/g,''))) throw Error('Existing workspace is not 2.0 RC1. Use a compatible migration or a separate new workspace. This public snapshot does not include an updater.');
  for(const dir of ['data','data/jobs','logs','workspace','intelligence']) fs.mkdirSync(path.join(root,dir),{recursive:true});
  return created;
}
function ensurePython(root,source){ provision(root,source,PYTHON); return path.join(root,'python.exe'); }
module.exports={ensureWorkspace,ensurePython,REQUIRED,PYTHON};
