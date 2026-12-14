import { spawn } from 'node:child_process'
import { readFile, access } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'
import { createServer } from 'node:net'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const client = path.join(root, 'client')
const children = []
let closing = false
function launch(command, args, options = {}) {
  const child = spawn(command, args, { cwd: root, stdio: 'inherit', ...options })
  children.push(child)
  child.on('error', (error) => { console.error(error.message); close(1) })
  return child
}
function close(code = 0) {
  if (closing) return
  closing = true
  process.exitCode = code
  for (const child of children.reverse()) if (child.exitCode === null) child.kill('SIGTERM')
  setTimeout(() => process.exit(code), 500).unref()
}
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => close())
async function config() { try { return JSON.parse(await readFile(path.join(root, 'server/var/connection.json'), 'utf8')) } catch { return null } }
async function healthy(value) {
  if (!value?.url || !value?.token) return false
  try { const response = await fetch(value.url + '/api/capabilities', { headers: { Authorization: `Bearer ${value.token}` }, signal: AbortSignal.timeout(2000) }); return response.ok }
  catch { return false }
}
async function checkClientPort() {
  await new Promise((resolve, reject) => {
    const probe = createServer()
    probe.once('error', (error) => reject(error.code === 'EADDRINUSE'
      ? new Error('5173端口已被占用。可直接使用已打开的布局客户端；重新启动前请先停止原开发服务。') : error))
    probe.listen({ host: '127.0.0.1', port: 5173, exclusive: true }, () => probe.close(resolve))
  })
}
function waitForVite(vite) {
  return new Promise((resolve, reject) => {
    let output = ''
    const timeout = setTimeout(() => finish(new Error('客户端开发服务启动超时')), 12000)
    function finish(error) {
      clearTimeout(timeout)
      vite.stdout.off('data', onData)
      vite.off('exit', onExit)
      error ? reject(error) : resolve()
    }
    function onData(data) {
      output = (output + data.toString()).slice(-4000)
      if (output.includes('http://127.0.0.1:5173/')) finish()
    }
    function onExit() { finish(new Error('客户端开发服务未能启动；请检查5173端口')) }
    vite.stdout.on('data', onData)
    vite.once('exit', onExit)
  })
}

try {
  await checkClientPort()
  let current = await config()
  if (!await healthy(current)) {
    if (current?.pid) {
      try { process.kill(current.pid, 0); throw new Error('记录中的服务进程仍存在，连接状态待核实；请勿重复启动') }
      catch (error) { if (error.code !== 'ESRCH') throw error }
    }
    const python = path.join(root, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')
    await access(python)
    const server = launch(python, ['-m', 'layout_server', '--port', '0'], { env: { ...process.env, PYTHONPATH: path.join(root, 'server/src'), PYTHONIOENCODING: 'utf-8' } })
    for (let attempt = 0; attempt < 60; attempt++) {
      if (server.exitCode !== null) throw new Error('排房服务未能启动')
      await new Promise((resolve) => setTimeout(resolve, 200))
      current = await config()
      if (current?.pid === server.pid && await healthy(current)) break
    }
    if (!await healthy(current)) throw new Error('排房服务尚未就绪')
  }
  const vite = launch(process.execPath, [path.join(client, 'node_modules/vite/bin/vite.js'), '--host', '127.0.0.1'], { cwd: client, stdio: ['inherit', 'pipe', 'inherit'] })
  vite.stdout.on('data', (data) => process.stdout.write(data))
  await waitForVite(vite)
  let ready = false
  for (let attempt = 0; attempt < 60; attempt++) {
    if (vite.exitCode !== null) throw new Error('客户端开发服务未能启动；请检查5173端口')
    await new Promise((resolve) => setTimeout(resolve, 200))
    try { const response = await fetch('http://127.0.0.1:5173/', { signal: AbortSignal.timeout(1000) }); if (response.ok) { ready = true; break } } catch {}
  }
  if (!ready) throw new Error('客户端尚未就绪')
  if (process.argv.includes('--browser')) console.log('客户端：http://127.0.0.1:5173/；Ctrl+C 停止本次启动的进程')
  else {
    const binary = createRequire(import.meta.url)(path.join(client, 'node_modules/electron'))
    const electron = launch(binary, [client], { cwd: client, env: { ...process.env, ZXD_LAYOUT_DEV_URL: 'http://127.0.0.1:5173/' } })
    electron.on('exit', (code) => close(code || 0))
  }
} catch (error) { console.error('启动失败：' + error.message); close(1) }
