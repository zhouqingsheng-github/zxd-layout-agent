<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { CheckCircleFilled, CloseOutlined, DownloadOutlined, MenuOutlined, PlayCircleOutlined, SlidersOutlined } from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import { useWorkspace } from './stores/workspace'
import { layoutApi } from './api/layout'
import CadCanvas from './components/CadCanvas.vue'
import ConnectionDialog from './components/ConnectionDialog.vue'
import LayoutInspector from './components/LayoutInspector.vue'
import ModelDialog from './components/ModelDialog.vue'
import ProjectSidebar from './components/ProjectSidebar.vue'

const store = useWorkspace()
const inspector = ref(null)
const canvas = ref(null)
const connectionOpen = ref(false)
const modelOpen = ref(false)
const sidebarOpen = ref(false)
const inspectorOpen = ref(false)
const tool = ref('pan')
const connectionLabel = computed(() => {
  if (!store.connected) return '服务未连接'
  try { return ['127.0.0.1', 'localhost', '[::1]'].includes(new URL(store.connection.url).hostname) ? '本地服务' : '远程服务' }
  catch { return '本地服务' }
})
const metrics = computed(() => store.layout?.metrics)
const statistics = computed(() => [
  { key: 'beds', value: metrics.value?.beds ?? '—', label: '床位', unit: '床' },
  { key: 'rooms', value: metrics.value?.rooms ?? '—', label: '房间', unit: '间' },
  { key: 'utilization', value: metrics.value ? (metrics.value.net_utilization * 100).toFixed(2) : '—', label: '净利用率', unit: '%' },
  { key: 'remaining', value: (metrics.value?.leftover_m2 ?? store.scene?.floor?.available_m2)?.toFixed(2) ?? '—', label: metrics.value ? '剩余面积' : '可用面积', unit: '㎡' },
])
async function generate() { await store.generate('solve', inspector.value?.currentRules()) }
async function exportDxf() { const result = await store.exportDxf(); if (result?.saved) message.success('DXF 布局副本已导出') }
function startMarking() {
  if (!store.layout) return
  inspectorOpen.value = false
  tool.value = 'waste'
}
function changeView(command) {
  if (command.project_id !== store.selectedId || command.revision_id !== store.scene?.revision_id) return
  inspectorOpen.value = false
  const { action, layer, visible } = command.view
  if (action === 'layer' && Object.hasOwn(store.layers, layer)) {
    if (layer === 'remaining' && visible && !store.layers.remaining) return store.inspectRegions()
    store.layers[layer] = visible
  } else canvas.value?.showView(command.view)
}
async function selectMark({ id, bounds, remove }) {
  if (remove) return store.editMark({ action: 'remove', mark_id: remove })
  if (bounds && !await store.editMark({ action: 'add', bounds })) return
  if (id) store.markId = id
  store.activeTab = 'assistant'
  inspectorOpen.value = true
}
watch(() => store.layout?.result_id, () => { if (tool.value === 'waste') tool.value = 'pan' })
async function editDrawing(data) {
  const before = store.scene?.floor?.available_m2
  const project = await store.editDrawing(data)
  if (!project) return
  const notify = (content) => message.success({ key: 'drawing-edit', content, duration: 2 })
  if (data.action === 'erase' || data.kind === 'forbidden') {
    const change = store.scene?.floor?.available_m2 - before
    const delta = Math.abs(change) >= .005 ? `，可用面积${change > 0 ? '+' : ''}${change.toFixed(2)} ㎡` : ''
    notify(`${data.action === 'erase' ? '已抹除' : '已填充禁区'}${delta}，可撤销`)
    return
  }
  tool.value = 'pan'
  notify(data.action === 'undo' ? '已撤销上次编辑' : '编辑已保存，可撤销')
}
async function modelSaved() {
  try { await inspector.value?.refreshModel(); store.capabilities = await layoutApi.capabilities() }
  catch (error) { store.setError(error) }
}
watch(() => store.selectedId, () => { tool.value = 'pan' })
onMounted(store.initialize)
onBeforeUnmount(store.dispose)
</script>

<template>
  <a-config-provider :theme="{ token: { colorPrimary: '#326BE9', colorText: '#172C3C', colorBorder: '#DFE5EB', borderRadius: 6, fontFamily: '-apple-system, BlinkMacSystemFont, PingFang SC, Microsoft YaHei, sans-serif', fontSize: 13, controlHeight: 34 } }">
    <div class="workspace-shell">
      <header class="app-header">
        <a-button type="text" class="mobile-toggle" aria-label="打开项目" @click="sidebarOpen = !sidebarOpen; inspectorOpen = false"><MenuOutlined /></a-button>
        <div class="brand-wordmark">ZXD</div><h1>布局工作台</h1>
        <div class="header-separator"></div>
        <span class="current-filename" :title="store.selected?.filename">{{ store.selected?.filename || '酒店平面布局' }}</span>
        <span class="connection-state" :class="{ disconnected: !store.connected }" @click="connectionOpen = true"><i></i>{{ connectionLabel }}</span>
        <div class="header-actions">
          <a-button :disabled="!store.layout || Boolean(store.action)" :loading="store.action === 'export'" @click="exportDxf"><DownloadOutlined /><span>导出 DXF</span></a-button>
          <a-button type="primary" :disabled="!store.canGenerate" :loading="store.action === 'generate'" @click="generate"><PlayCircleOutlined /><span>生成布局</span></a-button>
          <a-button type="text" class="mobile-toggle" aria-label="打开布局约束" @click="inspectorOpen = !inspectorOpen; sidebarOpen = false"><SlidersOutlined /></a-button>
        </div>
      </header>
      <div class="error-banner" v-if="store.error" role="alert"><span>{{ store.error }}</span><a-button type="text" size="small" aria-label="关闭错误提示" @click="store.error = ''"><CloseOutlined /></a-button></div>
      <main class="workspace-main">
        <div class="mobile-panel-shade" v-if="sidebarOpen || inspectorOpen" @click="sidebarOpen = false; inspectorOpen = false"></div>
        <ProjectSidebar :class="{ 'mobile-open': sidebarOpen }" @connection="connectionOpen = true" @model="modelOpen = true" @selected="sidebarOpen = false; tool = 'pan'" />
        <section class="drawing-workspace" aria-label="布局与统计">
          <div class="statistics-toolbar">
            <div class="statistic" v-for="stat in statistics" :key="stat.key"><span class="statistic-label">{{ stat.label }}</span><div><strong>{{ stat.value }}</strong><span class="statistic-unit">{{ stat.unit }}</span></div></div>
            <span class="reference-caption" v-if="store.layout?.reference">实图验证参考</span>
          </div>
          <CadCanvas ref="canvas" :scene="store.scene" :result="store.layout" :layers="store.layers" :regions="store.regions" :loading="store.loading" :tool="tool" :editable="store.selected?.status === 'ready' && store.scene?.revision_id === store.selected?.revision_id" :busy="Boolean(store.activeJob || store.action || store.loading)" :can-undo="store.selected?.can_undo" :mark-id="store.markId" @mark="selectMark" @tool="tool = $event" @edit="editDrawing" @notice="message.info($event)" @hide-regions="store.layers.remaining = false" />
          <footer class="drawing-status" aria-live="polite">
            <span v-if="store.layout?.validation.passed" class="geometry-pass"><CheckCircleFilled />几何校验通过</span><span v-else>{{ store.selected?.status === 'needs_review' ? '未识别到唯一楼层' : store.activeJob?.stage || '等待生成布局' }}</span>
            <span class="status-dot">·</span><span class="fire-pending">消防条件待补充</span><span class="source-readonly">源图只读</span>
          </footer>
        </section>
        <LayoutInspector ref="inspector" :class="{ 'mobile-open': inspectorOpen }" @mark="startMarking" @model="modelOpen = true" @view="changeView" />
      </main>
      <ConnectionDialog v-model:open="connectionOpen" />
      <ModelDialog v-model:open="modelOpen" @saved="modelSaved" />
    </div>
  </a-config-provider>
</template>
