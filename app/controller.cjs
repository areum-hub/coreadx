'use strict';
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');
const ORIGIN = 'http://127.0.0.1:8765';
function validHealth(body) {
  return body && body.status === 'ok' && body.version === '0.3.0' && body.product_version === '2.0.0-rc.1' && body.operations_version === '1.9.0' && body.runtime === 'COREADX' && body.runtime_version === '0.8.0' && body.security_version === '0.9.0' && body.security_valid === true && typeof body.active === 'boolean' && typeof body.legacy_blocked === 'boolean';
}
function probe(origin = ORIGIN) {
  return new Promise((resolve, reject) => {
    const req = http.get(origin + '/api/health', {timeout: 2000, agent: false}, res => {
      let text = '';
      res.setEncoding('utf8');
      res.on('data', chunk => {
        text += chunk;
        if (text.length > 16384) req.destroy(new Error('Health response too large'));
      });
      res.on('error', reject);
      res.on('end', () => {
        try {
          const body = JSON.parse(text);
          if (res.statusCode !== 200 || !validHealth(body)) throw Error('Port is occupied by an incompatible service or old Core version. Close the idle old Core and upgrade the workspace.');
          resolve(body);
        } catch (error) { reject(new Error('Core identity check failed: ' + error.message)); }
      });
    });
    req.on('timeout', () => req.destroy(new Error('Core health check timed out.')));
    req.on('error', reject);
  });
}
function startCore(root, python) {
  if (!path.isAbsolute(python) || !fs.existsSync(python)) throw Error('Configured Python executable not found. Recheck installation.');
  const logs = path.join(root, 'logs');
  fs.mkdirSync(logs, {recursive: true});
  const logfile = path.join(logs, 'studio_desktop_core.log');
  const fd = fs.openSync(logfile, 'a');
  let child;
  try {
    fs.writeSync(fd, '\n[Studio Desktop] ' + new Date().toISOString() + '\n');
    child = spawn(python, ['-X','utf8','-u','-c','import sys, runpy; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module("core.api_server", run_name="__main__")',root,'--no-browser','--port','8765'], {
      cwd: root, detached: true, windowsHide: true, shell: false, stdio: ['ignore',fd,fd],
      env: {...process.env, PYTHONUTF8:'1', PYTHONDONTWRITEBYTECODE:'1', PATH: [process.env.PATH || '', path.join(process.env.LOCALAPPDATA || '', 'hermes','bin')].filter(Boolean).join(path.delimiter)}
    });
  } finally { fs.closeSync(fd); }
  child.unref();
  return child;
}
async function connect({root, python, check = probe, launch = startCore, pause = delay, attempts = 30}) {
  try { return {health: await check(), source: 'existing'}; }
  catch (e) { if (e.code !== 'ECONNREFUSED') throw e; }
  const child = launch(root, python);
  let spawnError;
  child.on('error', e => { spawnError = e; });
  for (let i = 0; i < attempts; i++) {
    if (spawnError) throw spawnError;
    await pause(500);
    if (spawnError) throw spawnError;
    try { return {health: await check(), source: 'started'}; }
    catch(e) { if (e.code !== 'ECONNREFUSED') throw e; }
  }
  throw Error('Core 2.0 RC1 did not become ready. Review logs/studio_desktop_core.log. No existing processes were stopped.');
}
function allowedURL(url) {
  try { const u = new URL(url); return u.origin === ORIGIN && u.pathname === '/' && !u.search && !u.username && !u.password; }
  catch { return false; }
}
module.exports = { ORIGIN, validHealth, probe, startCore, connect, allowedURL };
