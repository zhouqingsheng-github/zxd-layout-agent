import { computed, ref, shallowRef, watch } from 'vue'
import { defineStore } from 'pinia'
import { layoutApi } from '../api/layout'

export const useWorkspace = defineStore('workspace', () => {
  const projects = ref([])
  const selectedId = ref(null)
  const scene = shallowRef(null)
  const layout = shallowRef(null)
  const markId = ref('')
  const marks = computed(() => layout.value?.waste_marks || [])
  const selectedMark = computed(() => marks.value.find(m => m.id === markId.value))
  watch(() => layout.value?.result_id, () => { markId.value = '' }, { flush: 'sync' })
  const jobs = ref([])
  const regions = shallowRef([])
  const capabilities = ref(null)
  const connection = ref({ url: '本地服务', configurable: false })
  const connected = ref(false)
  const loading = ref(false)
  const action = ref(null)
  const error = ref('')
  const activeTab = ref('constraints')
  const autoBoundary = computed(() => capabilities.value?.tools?.includes('auto_boundary'))
  const layers = ref({ source: true, rooms: true, beds: true, corridor: true, demolition: true, remaining: false })
  const budget = ref(120)
  const selected = computed(() => projects.value.find((p) => p.id === selectedId.value) || null)
  const activeJob = computed(() => jobs.value.find((j) => ['running', 'queued', 'unknown'].includes(j.status)) || null)
  const canGenerate = computed(() => connected.value && !loading.value && selected.value?.status === 'ready' && scene.value?.revision_id === selected.value?.revision_id && !activeJob.value && !action.value)
  let sequence = 0
  let timer = null

  function setError(value) { error.value = value?.message || String(value) }
  function updateProject(project) {
    const index = projects.value.findIndex((p) => p.id === project.id)
    if (index >= 0) projects.value[index] = project
    else projects.value.push(project)
  }

  async function refreshCurrent() {
    const id = selectedId.value
    const currentSequence = sequence
    if (!id) return
    const project = await layoutApi.project(id)
    if (currentSequence !== sequence) return
    updateProject(project)
    const [taskList, result, remaining] = await Promise.all([
      layoutApi.jobs(id), project.has_layout ? layoutApi.layout(id) : Promise.resolve(null),
      layers.value.remaining && project.geometry_confirmed ? layoutApi.regions(id) : [],
    ])
    if (currentSequence !== sequence) return
    jobs.value = taskList
    layout.value = result
    regions.value = remaining
  }

  function schedule() {
    clearTimeout(timer)
    if (!activeJob.value || activeJob.value.status === 'unknown') return
    timer = setTimeout(async () => {
      try {
        const jobId = activeJob.value?.id
        if (!jobId) return
        const updated = await layoutApi.job(jobId)
        const index = jobs.value.findIndex((j) => j.id === jobId)
        if (index < 0) return
        jobs.value[index] = updated
        if (!['running', 'queued'].includes(updated.status)) await refreshCurrent()
        schedule()
      } catch (failure) {
        setError(new Error(`任务连接中断：${failure.message}。刷新连接后可核实原任务，避免重复提交。`))
      }
    }, 1000)
  }

  async function select(id, preserveScene = false) {
    const currentSequence = ++sequence
    clearTimeout(timer)
    const keepScene = preserveScene && id === selectedId.value
    if (id !== selectedId.value) layers.value.remaining = false
    selectedId.value = id
    if (!keepScene) { scene.value = null; layout.value = null }
    jobs.value = []
    regions.value = []
    if (!id) { loading.value = false; return }
    loading.value = true
    try {
      let project = await layoutApi.project(id)
      let drawing
      if (project.status === 'needs_review' && autoBoundary.value) {
        drawing = await layoutApi.scene(id)
        if (currentSequence !== sequence) return
        // 旧版导入的待处理图纸只重识别一次，不覆盖已有布局或手工编辑。
        if (!drawing.frame.unit_source && !project.has_layout && !project.can_undo && !project.active_job_id) {
          project = await layoutApi.review(id, { revision_id: project.revision_id })
          drawing = null
        }
      }
      const [currentScene, taskList, result, remaining] = await Promise.all([
        drawing || layoutApi.scene(id), layoutApi.jobs(id),
        project.has_layout ? layoutApi.layout(id) : Promise.resolve(null),
        layers.value.remaining && project.geometry_confirmed ? layoutApi.regions(id).catch((error) => {
          if (currentSequence === sequence) setError(error)
          return []
        }) : [],
      ])
      if (currentSequence !== sequence) return
      updateProject(project)
      scene.value = currentScene
      if (project.status === 'needs_review') activeTab.value = 'constraints'
      regions.value = remaining
      layout.value = result
      jobs.value = taskList
      schedule()
    } catch (failure) { if (currentSequence === sequence) setError(failure) }
    finally { if (currentSequence === sequence) loading.value = false }
  }

  async function initialize() {
    error.value = ''
    loading.value = true
    try {
      capabilities.value = await layoutApi.capabilities()
      connected.value = true
      connection.value = await layoutApi.connection()
      projects.value = await layoutApi.projects()
      if (!projects.value.length) projects.value = await layoutApi.initializeProjects()
      const id = selectedId.value && projects.value.some((p) => p.id === selectedId.value)
        ? selectedId.value : projects.value.find((p) => p.name === '演练')?.id || projects.value[0]?.id
      await select(id || null)
    } catch (failure) { connected.value = false; setError(failure) }
    finally { loading.value = false }
  }

  async function perform(name, operation) {
    if (action.value) return null
    action.value = name
    error.value = ''
    try { return await operation() }
    catch (failure) { setError(failure); return null }
    finally { action.value = null }
  }

  async function importDxf(file) {
    return perform('import', async () => {
      const project = await layoutApi.importDxf(file)
      if (project) { activeTab.value = 'constraints'; updateProject(project); await select(project.id) }
      return project
    })
  }

  async function removeProject(id) {
    return perform('remove', async () => {
      await layoutApi.removeProject(id)
      const index = projects.value.findIndex((project) => project.id === id)
      if (index >= 0) projects.value.splice(index, 1)
      if (id === selectedId.value) {
        const next = projects.value[index] || projects.value[index - 1] || projects.value[0]
        await select(next?.id || null)
      }
      return true
    })
  }

  async function adjustGeometry({ points, unit, auto = false }) {
    if (!scene.value || loading.value || activeJob.value) return null
    return perform('review', async () => {
      const { project_id, revision_id, frame } = scene.value
      const data = { revision_id, millimeters_per_unit: unit }
      if (auto) data.auto_boundary = true
      if (points) data.boundary_source = points.map(([x, y]) => ({
        x: x * 1000 / frame.millimeters_per_unit + frame.origin[0],
        y: y * 1000 / frame.millimeters_per_unit + frame.origin[1],
      }))
      const project = await layoutApi.review(project_id, data)
      updateProject(project)
      if (selectedId.value === project_id) await select(project.id, true)
      return project
    })
  }

  async function saveRules(rules) {
    const project = await layoutApi.rules(selectedId.value, { revision_id: selected.value.revision_id, rules })
    if (project.revision_id !== selected.value.revision_id) {
      updateProject(project)
      await select(project.id, true)
    }
  }

  async function generate(mode, rules, markScope) {
    return perform('generate', async () => {
      if (rules) await saveRules(rules)
      const job = await layoutApi.submit(selectedId.value, {
        revision_id: selected.value.revision_id, mode, seconds: budget.value, use_best: mode === 'refine', seed: 0,
        waste_mark: markScope ? { scope: markScope, result_id: layout.value.result_id,
          mark_id: markScope === 'single' ? selectedMark.value.id : undefined } : undefined,
      })
      if (job.project_id !== selectedId.value) return
      jobs.value.unshift(job)
      updateProject({ ...selected.value, active_job_id: job.id })
      schedule()
      return job
    })
  }

  async function cancelJob() {
    if (!activeJob.value) return
    return perform('cancel', async () => {
      const job = await layoutApi.cancel(activeJob.value.id)
      const index = jobs.value.findIndex((j) => j.id === job.id)
      jobs.value[index] = job
      schedule()
    })
  }

  async function exportDxf() {
    if (!layout.value) return
    return perform('export', () => layoutApi.exportDxf(selectedId.value, layout.value.result_id, selected.value.name))
  }

  async function inspectRegions() {
    if (layers.value.remaining) {
      layers.value.remaining = false
      return
    }
    return perform('regions', async () => {
      const currentSequence = sequence
      const result = await layoutApi.regions(selectedId.value)
      if (currentSequence !== sequence) return
      regions.value = result
      layers.value.remaining = result.length > 0
      return regions.value
    })
  }

  async function editMark(data) {
    const result = layout.value?.result_id, id = selectedId.value
    if (!result) return
    return perform('mark', async () => {
      const updated = await layoutApi.editWasteMarks(id, result, data)
      if (id !== selectedId.value || result !== layout.value?.result_id) return
      layout.value = { ...layout.value, waste_marks: updated }
      markId.value = data.action === 'add' ? updated.at(-1).id : ''
      return true
    })
  }

  async function editDrawing(data) {
    return perform('edit', async () => {
      const id = selectedId.value
      const project = await layoutApi.edit(id, { revision_id: selected.value.revision_id, unit: 'm', ...data })
      updateProject(project)
      await select(project.id, true)
      return project
    })
  }

  async function refreshFromServer() {
    const id = selectedId.value
    const previousRevision = selected.value?.revision_id
    if (!id) return
    const project = await layoutApi.project(id)
    if (id !== selectedId.value) return
    if (project.revision_id !== previousRevision) await select(id, true)
    else { await refreshCurrent(); schedule() }
  }

  function dispose() { clearTimeout(timer); sequence++ }

  return { projects, selectedId, selected, scene, layout, jobs, regions, activeJob,
    marks, markId, selectedMark, editMark,
    capabilities, connection, connected, loading, action, error, activeTab, layers,
    budget, canGenerate, initialize, select, importDxf, removeProject, autoBoundary, adjustGeometry, generate, cancelJob,
    exportDxf, inspectRegions, editDrawing, refreshFromServer, setError, dispose }
})
