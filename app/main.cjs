'use strict';
const { app, BrowserWindow, Menu, dialog, shell, session } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { ORIGIN, probe, connect, allowedURL } = require('./controller.cjs');
const { ensureWorkspace, ensurePython } = require('./workspace.cjs');
const root = path.join(app.getPath('home'),'Projects','COREADX');
const resources = process.resourcesPath;
let win, starting = false, connectionSource = '';
app.setName('COREADX Studio');
app.setAppUserModelId('com.coreadx.studio');
// Separate Electron settings from Hermes and the browser.
const userData = path.join(app.getPath('appData'), 'COREADX-Studio-2');
fs.mkdirSync(userData, {recursive:true});
app.setPath('userData', userData);
const single = app.requestSingleInstanceLock();
if (!single) app.quit();
else {
  app.on('second-instance', () => { if (win && !win.isDestroyed()) { if (win.isMinimized()) win.restore(); win.focus(); } });
  app.whenReady().then(boot).catch(fatal);
  app.on('window-all-closed', () => app.quit());
}
function fatal(error) {
  dialog.showErrorBox('COREADX Studio', String(error.message || error) + '\n\nProject: ' + root + '\nCore log: logs/studio_desktop_core.log\nExisting workspaces require a compatible migration. This public snapshot does not include an updater.');
  app.quit();
}
async function openLocal(target) {
  const message = await shell.openPath(target);
  if (message) dialog.showErrorBox('COREADX Studio', message);
}
async function healthDialog() {
  try {
    const h = await probe();
    await dialog.showMessageBox(win,{type:h.legacy_blocked?'warning':'info',title:'Core connection',message:'COREADX '+h.product_version+' / Core API v'+h.version,
      detail:'Runtime: '+h.runtime+'\nActive: '+h.active+'\nLegacy blocked: '+h.legacy_blocked+'\nConnection: '+connectionSource+'\nMode: '+h.mode+'\nClosing Studio does not stop Core.'});
  } catch (e) { dialog.showErrorBox('Core connection', e.message); }
}
async function boot() {
  if (starting) return;
  starting = true;
  if (!fs.existsSync(root)) {
    try { await probe(); throw Error('An existing Core server is using port 8765. Close the idle server before opening the new workspace.'); }
    catch(e) { if (e.code !== 'ECONNREFUSED') throw e; }
  }
  ensureWorkspace(root, path.join(resources,'seed'));
  const python = ensurePython(path.join(root,'.runtime','python-3.14.11'), path.join(resources,'python'));
  const result = await connect({root,python});
  connectionSource = result.source;
  const ses = session.fromPartition('persist:coreadx-desktop-v20');
  ses.setPermissionRequestHandler((_wc,_permission,callback)=>callback(false));
  ses.setPermissionCheckHandler(()=>false);
  ses.on('will-download',event=>event.preventDefault());
  ses.webRequest.onBeforeRequest((details,callback)=>{
    let allow=false;
    try { const u=new URL(details.url); allow=u.origin===ORIGIN && !u.username && !u.password; } catch {}
    callback({cancel:!allow});
  });
  win = new BrowserWindow({title:'COREADX Studio | 2.0.0-rc.1',icon:path.join(__dirname,'icon.ico'),width:1440,height:920,minWidth:1050,minHeight:680,show:false,
    backgroundColor:'#f4f6f9',autoHideMenuBar:false,webPreferences:{session:ses,nodeIntegration:false,contextIsolation:true,sandbox:true,webSecurity:true,devTools:false}});
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  win.webContents.on('will-navigate',(event,url)=>{if(!allowedURL(url)) event.preventDefault();});
  win.webContents.on('will-redirect',(event,url)=>{if(!allowedURL(url)) event.preventDefault();});
  win.webContents.on('will-attach-webview',event=>event.preventDefault());
  win.on('page-title-updated',event=>event.preventDefault());
  win.once('ready-to-show',()=>win.show());
  win.on('closed',()=>{win=null;});
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    {label:'COREADX',submenu:[{label:'Core connection',click:()=>healthDialog()},{label:'Reload workspace',accelerator:'CmdOrCtrl+R',click:()=>win?.webContents.reload()},{type:'separator'},{label:'Close Studio (keep Core running)',accelerator:'Alt+F4',click:()=>win?.close()}]},
    {label:'Workspace',submenu:[{label:'Open COREADX project folder',click:()=>openLocal(root)},{label:'Open logs folder',click:()=>openLocal(path.join(root,'logs'))},{label:'Open security policy folder',click:()=>openLocal(path.join(root,'config'))}]},
    {label:'Help',submenu:[{label:'About COREADX Studio',click:()=>dialog.showMessageBox(win,{type:'info',title:'COREADX Studio',message:'COREADX Studio | 2.0.0-rc.1',detail:'Multi-Agent AI Engineering Platform\nIntegrated modules through Operations 1.9.\nHuman-approved engineering; not an OS sandbox for Hermes.\nUnsigned release candidate; Windows end-to-end verification required.'})}]}
  ]));
  await win.loadURL(ORIGIN+'/');
  if (result.health.legacy_blocked) dialog.showMessageBox(win,{type:'warning',title:'Legacy task blocked',message:'A legacy job still blocks new agent requests.',detail:'Review Legacy history. No jobs were modified by Desktop.'}).catch(()=>{});
  starting=false;
}
