const { app, BrowserWindow, dialog, ipcMain } = require('electron')
const fs = require('node:fs/promises')
const path = require('node:path')
const crypto = require('node:crypto')
const { spawn } = require('node:child_process')
const { pathToFileURL } = require('node:url')

const root = path.resolve(__dirname, '../..')
const localConnection = path.join(root, 'server/var/connection.json')
const importedSources = new Set()
let window
let ownedServer
let pageUrl

async function readJson(file) { try { return JSON.parse(await fs.readFile(file, 'utf8')) } catch { return null } }
function userConnection() { return path.join(app.getPath('userData'), 'connection.json') }
async function connection() {
  const value = await readJson(userConnection()) || await readJson(localConnection)
  if (!value?.url || !value?.token) throw new Error('排房服务尚未配置或启动')
  return value
}
function checkedUrl(value) {
  const url = new URL(value)
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash || url.pathname !== '/') throw new Error('服务地址须为不含账号、查询参数和路径的 HTTP(S) 地址')
  return url.origin
}
function assertSender(event) {
  const frameUrl = event.senderFrame?.url?.split('#')[0]
  if (event.sender !== window?.webContents || frameUrl !== pageUrl?.split('#')[0]) throw new Error('请求来源不合法')
}
function checkedPath(value) {
  if (typeof value !== 'string' || !/^\/api\/[A-Za-z0-9/_-]+$/.test(value) || value.includes('//')) throw new Error('接口路径不合法')
  return value
}
async function call(config, method, route, data, binary = false) {
  const response = await fetch(checkedUrl(config.url) + checkedPath(route), {
    method, signal: AbortSignal.timeout(65000),
    headers: { Authorization: `Bearer ${config.token}`, ...(binary ? { 'Content-Type': 'application/octet-stream' } : { 'Content-Type': 'application/json' }) },
    body: data === undefined ? undefined : binary ? data : JSON.stringify(data),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw new Error(error.message || error.detail || `服务返回 ${response.status}`)
  }
  return response
}
async function ensureServer() {
  if (await readJson(userConnection())) return
  const prior = await readJson(localConnection)
  if (prior) {
    try { await (await call(prior, 'GET', '/api/capabilities')).json(); return } catch {}
    if (prior.pid) { try { process.kill(prior.pid, 0); return } catch (error) { if (error.code !== 'ESRCH') return } }
  }
  const python = process.platform === 'win32' ? path.join(root, '.venv/Scripts/python.exe') : path.join(root, '.venv/bin/python')
  try { await fs.access(python) } catch { return }
  ownedServer = spawn(python, ['-m', 'layout_server', '--port', '0'], {
    cwd: root, env: { ...process.env, PYTHONPATH: path.join(root, 'server/src'), PYTHONIOENCODING: 'utf-8' },
    stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
  })
  ownedServer.on('error', (error) => console.error('排房服务未启动：', error.message))
  ownedServer.stdout.on('data', (data) => process.stdout.write(data))
  ownedServer.stderr.on('data', (data) => process.stderr.write(data))
  for (let attempt = 0; attempt < 60; attempt++) {
    if (ownedServer.exitCode !== null) break
    await new Promise((resolve) => setTimeout(resolve, 200))
    const current = await readJson(localConnection)
    if (current?.pid !== ownedServer.pid) continue
    try { await (await call(current, 'GET', '/api/capabilities')).json(); return } catch {}
  }
}

function registerBridge() {
  ipcMain.handle('layout:request', async (event, value) => {
    assertSender(event)
    const removeProject = value?.method === 'DELETE' && /^\/api\/projects\/[a-f0-9]{32}$/.test(value.path)
    if (!value || (!removeProject && !['GET', 'POST', 'PUT'].includes(value.method))) throw new Error('请求方法不合法')
    return (await call(await connection(), value.method, value.path, value.data)).json()
  })
  ipcMain.handle('layout:connection', async (event) => {
    assertSender(event)
    const config = await connection().catch(() => null)
    return { url: config?.url || '', configurable: true }
  })
  ipcMain.handle('layout:configure', async (event, value) => {
    assertSender(event)
    const previous = await connection().catch(() => null)
    const url = checkedUrl(value.url)
    const token = value.token || (previous?.url === url ? previous.token : null)
    if (typeof token !== 'string' || token.length < 32) throw new Error('请填写有效访问令牌')
    const config = { url, token }
    const response = await (await call(config, 'GET', '/api/capabilities')).json()
    if (response.code !== '200') throw new Error(response.message || '服务认证失败')
    await fs.mkdir(path.dirname(userConnection()), { recursive: true })
    await fs.writeFile(userConnection(), JSON.stringify(config), { mode: 0o600 })
    await fs.chmod(userConnection(), 0o600)
    return { url, configurable: true }
  })
  ipcMain.handle('layout:import', async (event) => {
    assertSender(event)
    const result = await dialog.showOpenDialog(window, { title: '导入 DXF 图纸', properties: ['openFile'], filters: [{ name: 'DXF 图纸', extensions: ['dxf'] }] })
    if (result.canceled || !result.filePaths[0]) return null
    const source = result.filePaths[0]
    const stat = await fs.stat(source)
    if (!stat.isFile() || stat.size > 50 * 1024 * 1024) throw new Error('请选择50MB以内的DXF图纸')
    const config = await connection()
    const response = await fetch(checkedUrl(config.url) + '/api/projects/import?filename=' + encodeURIComponent(path.basename(source)), {
      method: 'POST', headers: { Authorization: `Bearer ${config.token}`, 'Content-Type': 'application/octet-stream' },
      body: await fs.readFile(source), signal: AbortSignal.timeout(65000),
    })
    const value = await response.json()
    if (!response.ok) throw new Error(value.message || '图纸导入失败')
    importedSources.add(path.resolve(source))
    return value
  })
  ipcMain.handle('layout:export', async (event, value) => {
    assertSender(event)
    if (!/^[a-f0-9]{32}$/.test(value.projectId) || !/^[a-f0-9]{32}$/.test(value.resultId)) throw new Error('方案标识不合法')
    const config = await connection()
    const project = (await (await call(config, 'GET', `/api/projects/${value.projectId}`)).json()).data
    const result = await dialog.showSaveDialog(window, { title: '导出布局副本', defaultPath: `${project.name}_布局副本.dxf`, filters: [{ name: 'DXF 图纸', extensions: ['dxf'] }] })
    if (result.canceled || !result.filePath) return { saved: false }
    const target = path.resolve(result.filePath)
    if (importedSources.has(target)) throw new Error('不能覆盖导入的源图，请选择副本文件名')
    const existing = await fs.readFile(target).catch(() => null)
    if (existing && crypto.createHash('sha256').update(existing).digest('hex') === project.source_sha256) throw new Error('不能覆盖源图，请选择副本文件名')
    const response = await call(config, 'GET', `/api/projects/${value.projectId}/results/${value.resultId}/export`)
    const temporary = path.join(path.dirname(target), `.zxd-layout-${crypto.randomUUID()}.tmp`)
    try { await fs.writeFile(temporary, Buffer.from(await response.arrayBuffer())); await fs.rename(temporary, target) }
    finally { await fs.unlink(temporary).catch(() => {}) }
    return { saved: true }
  })
}

app.whenReady().then(async () => {
  await ensureServer()
  const development = process.env.ZXD_LAYOUT_DEV_URL
  if (development && !/^http:\/\/(127\.0\.0\.1|localhost):\d+\/$/.test(development)) throw new Error('开发页面必须来自本机端口')
  pageUrl = development || pathToFileURL(path.join(__dirname, '../dist/index.html')).href
  window = new BrowserWindow({ width: 1600, height: 1000, minWidth: 920, minHeight: 640,
    title: 'ZXD 布局工作台', backgroundColor: '#f4f6f8',
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, nodeIntegration: false, sandbox: true, webSecurity: true },
  })
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  window.webContents.on('will-navigate', (event, url) => { if (url !== pageUrl) event.preventDefault() })
  window.webContents.on('render-process-gone', (_, details) => console.error('客户端页面进程退出：', details.reason))
  registerBridge()
  await window.loadURL(pageUrl)
})
app.on('window-all-closed', () => app.quit())
app.on('before-quit', () => { if (ownedServer && ownedServer.exitCode === null) ownedServer.kill('SIGTERM') })
