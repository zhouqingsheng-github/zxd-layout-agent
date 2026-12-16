import axios from 'axios'

const request = axios.create({ baseURL: '/api', timeout: 60000 })
const bridge = window.layoutDesktop

function message(error) {
  const value = error.response?.data?.message || error.message || '服务请求失败'
  return value.replace(/^Error invoking remote method '[^']+':\s*(?:Error:\s*)?/, '')
}

async function call(method, path, data) {
  try {
    const response = bridge
      ? await bridge.request({ method, path: `/api${path}`, data })
      : (await request({ method, url: path, data })).data
    if (response.code !== '200') throw new Error(response.message || '服务请求失败')
    return response.data
  } catch (error) { throw new Error(message(error)) }
}

export const layoutApi = {
  capabilities: () => call('GET', '/capabilities'),
  modelSettings: () => call('GET', '/model/settings'),
  saveModel: (data) => call('PUT', '/model/settings', data),
  testModel: (data) => call('POST', '/model/test', data),
  projects: () => call('GET', '/projects'),
  initializeProjects: () => call('POST', '/projects/initialize'),
  removeProject: (id) => call('DELETE', `/projects/${id}`),
  project: (id) => call('GET', `/projects/${id}`),
  scene: (id) => call('GET', `/projects/${id}/scene`),
  layout: (id) => call('GET', `/projects/${id}/layout`),
  editWasteMarks: (id, result, data) => call('POST', `/projects/${id}/results/${result}/waste-marks`, data),
  jobs: (id) => call('GET', `/projects/${id}/jobs`),
  job: (id) => call('GET', `/jobs/${id}`),
  regions: (id) => call('GET', `/projects/${id}/regions`),
  review: (id, data) => call('POST', `/projects/${id}/review`, data),
  previewDemolition: (id, data) => call('POST', `/projects/${id}/demolition-preview`, data),
  edit: (id, data) => call('POST', `/projects/${id}/edit`, data),
  chatHistory: (id) => call('GET', `/projects/${id}/chat`),
  chatSend: (id, text, mode, waste_mark) => call('POST', `/projects/${id}/chat/messages`, { text, mode, waste_mark }),
  chatRun: (id, run) => call('GET', `/projects/${id}/chat/runs/${run}`),
  chatCancel: (id, run) => call('POST', `/projects/${id}/chat/runs/${run}/cancel`),
  decideCanvas: (id, run, data) => call('POST', `/projects/${id}/chat/runs/${run}/canvas`, data),
  rules: (id, data) => call('PUT', `/projects/${id}/rules`, data),
  submit: (id, data) => call('POST', `/projects/${id}/jobs`, data),
  cancel: (id) => call('POST', `/jobs/${id}/cancel`),
  verify: (id, result) => call('POST', `/projects/${id}/results/${result}/verify`),
  async importDxf(file) {
    if (bridge) {
      const response = await bridge.importDxf()
      if (response === null) return null
      if (response.code !== '200') throw new Error(response.message)
      return response.data
    }
    try {
      const response = await request.post('/projects/import', file, {
        params: { filename: file.name }, headers: { 'Content-Type': 'application/octet-stream' },
      })
      return response.data.data
    } catch (error) { throw new Error(message(error)) }
  },
  async exportDxf(id, result, filename) {
    if (bridge) return bridge.exportDxf({ projectId: id, resultId: result })
    try {
      const response = await request.get(`/projects/${id}/results/${result}/export`, { responseType: 'blob' })
      const url = URL.createObjectURL(response.data)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `${filename}_布局副本.dxf`
      anchor.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      return { saved: true }
    } catch (error) { throw new Error(message(error)) }
  },
  isDesktop: Boolean(bridge),
  connection: () => bridge?.connection() || Promise.resolve({ url: '本地服务', configurable: false }),
  configure: (data) => bridge?.configure(data),
}
