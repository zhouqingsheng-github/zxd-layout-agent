<script setup>
import { computed, ref } from 'vue'
import { ScanOutlined } from '@ant-design/icons-vue'
import { useWorkspace } from '../stores/workspace'

defineProps({ area: Number })
const store = useWorkspace()
const editing = ref(false)
const frame = computed(() => store.scene.frame)
const missing = computed(() => store.selected?.status === 'needs_review')
const busy = computed(() => Boolean(store.action || store.loading || store.activeJob))
const lock = computed(() => store.scene.floor?.geometry_lock)
const findings = computed(() => {
  if (store.selected?.reference) return []
  // 旧版手绘项目仍带着导入时的待选范围提示。
  if (missing.value && !store.autoBoundary) return ['当前服务不支持自动识别，请更新并重启布局服务。']
  if (!frame.value.unit_source) return store.scene.findings.filter(
    (item) => !item.startsWith('没有唯一的明确边界') && !item.startsWith('DXF 未标明可靠单位'))
  return store.scene.findings
})
const units = [
  { value: 1, label: '毫米' }, { value: 10, label: '厘米' }, { value: 1000, label: '米' },
  { value: 25.4, label: '英寸' }, { value: 304.8, label: '英尺' },
]
const unitName = computed(() => {
  const scale = frame.value.millimeters_per_unit
  const name = units.find((u) => u.value === scale)?.label || `${scale} 毫米/单位`
  return frame.value.unit_source === 'default' || !frame.value.unit_confirmed ? `默认${name}` : name
})
const custom = ref(false)
const scale = ref(frame.value.millimeters_per_unit)
const candidates = computed(() => store.scene.boundary_candidates.map((candidate, i) => ({
  value: candidate.id, label: `${i + 1}. ${candidate.layer} · ${candidate.area_m2.toFixed(2)} ㎡`,
})))

function setUnit(unit) {
  custom.value = unit === 'custom'
  if (!custom.value && unit !== frame.value.millimeters_per_unit) store.adjustGeometry({ unit })
}
function chooseBoundary(id) {
  const candidate = store.scene.boundary_candidates.find((item) => item.id === id)
  if (candidate) store.adjustGeometry({ points: candidate.geometry.coordinates[0] })
}
</script>

<template>
  <section class="inspector-section drawing-range">
    <div class="range-heading">
      <h3>可排房范围</h3>
      <a-button v-if="!missing && store.autoBoundary && !lock" size="small" type="link" :disabled="busy" @click="editing = !editing">
        {{ editing ? '收起' : '调整' }}
      </a-button>
    </div>
    <div v-if="!missing && area != null" class="range-summary">
      <strong>{{ area.toFixed(2) }} ㎡</strong><span>{{ unitName }}</span>
    </div>
    <p v-for="finding in findings" :key="finding" class="range-note">{{ finding }}</p>
    <p v-if="lock && !store.selected?.reference" class="field-note">{{ lock }}</p>
    <div v-if="(missing || editing) && !lock && store.autoBoundary" class="range-controls">
      <p v-if="store.layout" class="range-note">调整后需重新生成布局，可撤销恢复。</p>
      <div class="constraint-row">
        <span>图纸单位</span>
        <a-select :value="custom ? '自定义' : unitName" :disabled="busy" aria-label="图纸单位"
          :options="[...units, { value: 'custom', label: '自定义' }]" @change="setUnit" />
      </div>
      <div v-if="custom" class="constraint-row">
        <a-input-number v-model:value="scale" :min=".001" :max="1000000" :disabled="busy" aria-label="每图纸单位对应毫米数" addon-after="毫米/单位" />
        <a-button :disabled="busy || !scale" @click="setUnit(scale)">应用</a-button>
      </div>
      <a-select v-if="missing && candidates.length > 1" class="full-width" :disabled="busy"
        placeholder="选择楼层轮廓" :options="candidates" @change="chooseBoundary" />
      <a-button v-if="!missing" :disabled="busy" :loading="store.action === 'review'" @click="store.adjustGeometry({ auto: true })"><ScanOutlined />重新识别</a-button>
    </div>
  </section>
</template>

<style scoped>
.range-heading, .range-summary { display: flex; align-items: center; justify-content: space-between; }
.range-heading h3 { margin: 0; }
.range-heading .ant-btn { padding: 0; height: 18px; font-size: 12px; }
.range-summary { margin-top: 12px; font-size: 12px; color: #738398; }
.range-summary strong { font-weight: 500; color: #344e65; font-size: 14px; font-variant-numeric: tabular-nums; }
.range-note { color: #946930; margin-top: 10px; font-size: 12px; line-height: 1.7; }
.range-controls { display: grid; gap: 10px; margin-top: 14px; }
.range-controls .constraint-row, .range-controls .range-note { margin: 0; }
.constraint-row .ant-select { width: 148px; }
</style>
