const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('layoutDesktop', Object.freeze({
  request: (value) => ipcRenderer.invoke('layout:request', value),
  connection: () => ipcRenderer.invoke('layout:connection'),
  configure: (value) => ipcRenderer.invoke('layout:configure', value),
  importDxf: () => ipcRenderer.invoke('layout:import'),
  exportDxf: (value) => ipcRenderer.invoke('layout:export', value),
}))
