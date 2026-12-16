<script setup>
import { ref } from 'vue'
import { DeleteOutlined, FileOutlined, ImportOutlined, SettingOutlined } from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import { layoutApi } from '../api/layout'
import { useWorkspace } from '../stores/workspace'

const store = useWorkspace()
const emit = defineEmits(['connection', 'model', 'selected'])
const fileInput = ref(null)
const removalTarget = ref(null)
const removalError = ref('')
const roomTypes = [
  { count: '1', label: '单人间', color: '#D1E9F6' },
  { count: '2', label: '双人间', color: '#CFE9D6' },
  { count: '3', label: '三人间', color: '#E5D6F1' },
]
const layerRows = [
  { key: 'source', label: '原始图纸', color: '#A0AAB3' },
  { key: 'rooms', label: '房间', color: '#A4C1AF' },
  { key: 'beds', label: '床位', color: '#7D9B88' },
  { key: 'corridor', label: '走廊', color: '#8AA9D5' },
  { key: 'demolition', label: '拆改范围', color: '#D9716B' },
]
async function importFile() {
  if (layoutApi.isDesktop) await store.importDxf()
  else fileInput.value.click()
}
async function changed(event) {
  const file = event.target.files?.[0]
  if (file) await store.importDxf(file)
  event.target.value = ''
}
function requestRemoval(project) {
  removalError.value = ''
  removalTarget.value = project
}
async function confirmRemoval() {
  if (!removalTarget.value || store.action) return
  if (await store.removeProject(removalTarget.value.id)) {
    removalTarget.value = null
    message.success('项目已移除')
  } else {
    removalError.value = store.error
  }
}
</script>

<template>
  <aside class="project-sidebar" aria-label="项目与图层">
    <div class="sidebar-section projects-section">
      <div class="section-heading"><h2>项目</h2><span>{{ store.projects.length }}</span></div>
      <nav class="project-list" aria-label="图纸项目">
        <div v-for="project in store.projects" :key="project.id" class="project-row" :class="{ selected: store.selectedId === project.id }">
          <button class="project-select" @click="store.select(project.id); emit('selected')" :disabled="Boolean(store.action)"
            :title="project.filename" :aria-current="store.selectedId === project.id ? 'page' : undefined">
            <FileOutlined class="project-file-icon" />
            <span class="project-name">{{ project.filename }}<small v-if="project.reference">实图验证参考</small><small v-else-if="project.status === 'needs_review'">范围待识别</small></span>
          </button>
          <button class="project-remove" title="移除项目" :aria-label="`移除项目 ${project.filename}`"
            :disabled="Boolean(store.action)" @click="requestRemoval(project)"><DeleteOutlined /></button>
        </div>
      </nav>
      <a-button class="import-button" block @click="importFile" :loading="store.action === 'import'" :disabled="Boolean(store.action)"><ImportOutlined />导入图纸</a-button>
      <input ref="fileInput" class="file-input" type="file" accept=".dxf" @change="changed" aria-label="选择DXF文件" />
      <a-modal :open="Boolean(removalTarget)" title="移除项目" ok-text="移除" cancel-text="取消"
        :ok-button-props="{ danger: true }" :confirm-loading="store.action === 'remove'"
        @ok="confirmRemoval" @cancel="!store.action && (removalTarget = null)">
        <p>确定从项目列表移除「{{ removalTarget?.filename }}」？原始 DXF 文件和已生成的方案会保留在磁盘上。</p>
        <a-alert v-if="removalError" type="error" :message="removalError" show-icon />
      </a-modal>
    </div>
    <div class="sidebar-section layers-section">
      <div class="section-heading"><h2>图层</h2></div>
      <label v-for="layer in layerRows" :key="layer.key" class="layer-row">
        <a-checkbox v-model:checked="store.layers[layer.key]" :aria-label="`显示${layer.label}`" />
        <span class="layer-color" :style="{ background: layer.color }"></span><span>{{ layer.label }}</span>
      </label>
      <label v-if="store.regions.length" class="layer-row">
        <a-checkbox v-model:checked="store.layers.remaining" aria-label="显示剩余区域" />
        <span class="layer-color" style="background: #dda45a"></span><span>剩余区域</span>
      </label>
      <div class="room-type-legend" aria-label="房型颜色图例">
        <div v-for="type in roomTypes" :key="type.count"><i :style="{ background: type.color }"></i><span>{{ type.label }}</span><small>{{ store.layout ? (store.layout.metrics.room_mix[type.count] ?? 0) : '—' }} 间</small></div>
      </div>
    </div>
    <div class="sidebar-note" v-if="store.scene?.floor?.demolition">{{ store.scene.floor.demolition.approved_ids.join('、') }} 已确认可拆改<br />仅处理已标出的非承重隔墙</div>
    <div class="sidebar-footer">
      <a-button type="text" block @click="emit('model')"><SettingOutlined />模型配置</a-button>
      <a-button type="text" block @click="emit('connection')"><SettingOutlined />服务连接</a-button>
      <span>C/S · v{{ store.capabilities?.version || '0.2.0' }}</span>
    </div>
  </aside>
</template>
