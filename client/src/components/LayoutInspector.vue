<script setup>
import { computed, ref, watch } from 'vue'
import { CheckCircleFilled, ClockCircleOutlined, LoadingOutlined, ReloadOutlined, StopOutlined } from '@ant-design/icons-vue'
import { layoutApi } from '../api/layout'
import { useWorkspace } from '../stores/workspace'
import GeometryReview from './GeometryReview.vue'
import ChatPanel from './ChatPanel.vue'
import InspectorFrame from './InspectorFrame.vue'

const emit = defineEmits(['model', 'mark', 'view'])
const store = useWorkspace()
const draft = ref(null)
const verifyMessage = ref('')
const chat = ref(null)
watch(() => store.scene?.revision_id, () => {
  if (store.action !== 'review' || !draft.value || !store.scene?.floor) {
    draft.value = store.scene?.floor ? structuredClone(store.scene.floor.rules) : null
  }
  verifyMessage.value = ''
}, { immediate: true })
const dirty = computed(() => draft.value && JSON.stringify(draft.value) !== JSON.stringify(store.scene?.floor?.rules))
const fieldRows = [
  { key: 'area_per_bed', label: '最低净面积 / 人', unit: '㎡', min: 3, max: 30, step: .5 },
  { key: 'corridor_width', label: '走廊净宽', unit: 'm', min: 1.2, max: 4, step: .1 },
  { key: 'door_width', label: '门净宽', unit: 'm', min: .7, max: 1.6, step: .1 },
  { key: 'bed_width', label: '床宽', unit: 'm', min: .8, max: 2, step: .1 },
  { key: 'bed_length', label: '床长', unit: 'm', min: 1.8, max: 2.4, step: .1 },
  { key: 'bed_access', label: '床侧通行净宽', unit: 'm', min: .5, max: 1.5, step: .1 },
]
const statusNames = { completed: '已完成', canceled: '已取消', timed_out: '超时', failed: '失败', unknown: '待核实', queued: '等待中', running: '生成中' }
function areaM2(geometry) {
  const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates
  const ringArea = (ring) => Math.abs(ring.reduce((sum, point, index) => { const next = ring[(index + 1) % ring.length]; return sum + point[0] * next[1] - next[0] * point[1] }, 0) / 2)
  return polygons.reduce((sum, polygon) => sum + ringArea(polygon[0]) - polygon.slice(1).reduce((n, ring) => n + ringArea(ring), 0), 0)
}
async function verify() {
  try {
    const result = await layoutApi.verify(store.selectedId, store.layout.result_id)
    verifyMessage.value = result.passed ? `独立几何复核通过，${result.metrics.beds}床；消防条件仍待补充` : '独立几何复核未通过'
  } catch (error) { store.setError(error) }
}
function currentRules() { return draft.value ? { ...draft.value } : null }
function refreshModel() { chat.value?.refreshModel() }
defineExpose({ currentRules, refreshModel })
</script>

<template>
  <InspectorFrame>
    <template #tabs>
      <button role="tab" :aria-selected="store.activeTab === 'constraints'" :class="{ active: store.activeTab === 'constraints' }" @click="store.activeTab = 'constraints'">布局约束</button>
      <button role="tab" :aria-selected="store.activeTab === 'assistant'" :class="{ active: store.activeTab === 'assistant' }" @click="store.activeTab = 'assistant'">布局助手</button>
    </template>
    <div v-if="store.activeTab === 'constraints' && store.scene" class="inspector-body">
      <GeometryReview :key="store.scene.revision_id" :area="store.scene.floor ? areaM2(store.scene.floor.boundary) : null" />
      <template v-if="draft && store.selected?.status === 'ready'">
      <section class="inspector-section"><h3>房型与容量</h3>
        <div class="checkbox-line"><a-checkbox :checked="true" disabled>单人间、双人间为主</a-checkbox></div>
        <div class="checkbox-line"><a-checkbox v-model:checked="draft.allow_residual_triples" :disabled="Boolean(store.activeJob)">三人间仅用于补充</a-checkbox></div>
        <p class="field-note">每床一桌，可上床下桌。房间长宽比 ≤ 3，上下铺净开间 ≥ 1.8 m。</p>
        <div v-if="store.layout?.metrics.desk_count != null" class="field-note">
          书桌 {{ store.layout.metrics.desk_count }} 张 · 其中上床下桌 {{ store.layout.metrics.loft_beds }} 套
        </div>
        <div v-if="store.layout?.validation.desk_issues?.length" class="confirmation-row pending"
          :title="store.layout.validation.desk_issues.join('、')">
          <ClockCircleOutlined />{{ store.layout.validation.desk_issues.length }} 间需重新排房才能配齐书桌
        </div>
        <div v-if="store.layout?.metrics?.bed_layouts?.flat != null || store.layout?.metrics?.upper_beds" class="field-note">
          常规 {{ store.layout.metrics.bed_layouts.flat || 0 }} 间 · 错位 {{ store.layout.metrics.bed_layouts.staggered || 0 }} 间 · 上下铺 {{ store.layout.metrics.bed_layouts.bunk || 0 }} 间
        </div>
        <div v-if="store.layout?.validation.shape_violations?.length" class="confirmation-row pending"
          :title="store.layout.validation.shape_violations.join('、')">
          <ClockCircleOutlined />{{ store.layout.validation.shape_violations.length }} 间超出新尺寸，优化剩余空间时重排
        </div>
      </section>
      <section class="inspector-section"><h3>空间要求</h3>
        <label class="constraint-row" v-for="field in fieldRows" :key="field.key"><span>{{ field.label }}</span><span class="number-with-unit"><a-input-number v-model:value="draft[field.key]" :min="field.min" :max="field.max" :step="field.step" :precision="2" :controls="false" :disabled="Boolean(store.activeJob)" :aria-label="field.label" /><span>{{ field.unit }}</span></span></label>
        <div class="checkbox-line loop-option"><a-checkbox v-model:checked="draft.require_loop" :disabled="Boolean(store.activeJob)">要求闭环通路</a-checkbox></div>
      </section>
      <section class="inspector-section"><h3>结构与出口</h3>
        <div v-if="store.scene.floor.erased_source_count" class="confirmation-row pending"><ClockCircleOutlined /><span>底图已抹除 {{ store.scene.floor.erased_source_count }} 个对象，请核对结构和边界</span></div>
        <div v-else class="confirmation-row"><CheckCircleFilled /><span>保护对象已保留</span></div>
        <div class="confirmation-row pending"><ClockCircleOutlined /><span>{{ store.selected?.known_exits ? `${store.selected.known_exits}处出口已记录，疏散待核验` : '安全出口待补充' }}</span></div>
        <div class="exit-marker-list" v-if="store.scene?.floor?.exit_markers?.length"><div class="exit-marker-row" v-for="exit in store.scene.floor.exit_markers" :key="exit.id"><strong>{{ exit.id }}</strong><span>X {{ exit.point[0].toFixed(2) }} m<br />Y {{ exit.point[1].toFixed(2) }} m</span><a-button type="text" size="small" :disabled="Boolean(store.activeJob || store.action)" :aria-label="`移除出口 ${exit.id}`" @click="store.editDrawing({ action: 'remove_exit', target_id: exit.id })">移除</a-button></div></div>
        <p class="field-note">使用画布“标出口”补录已核实的位置，标记和移除均可撤销。</p>
        <p class="field-note">配置与几何验收不能替代消防核验。</p>
      </section>
      <section class="inspector-section optimization-section">
        <div class="constraint-row"><span>求解时间</span><a-select v-model:value="store.budget" :disabled="Boolean(store.activeJob)" :options="[{ value: 20, label: '20 秒' }, { value: 60, label: '60 秒' }, { value: 120, label: '120 秒' }, { value: 300, label: '300 秒' }, { value: 600, label: '600 秒' }]" /></div>
        <a-button v-if="!store.activeJob" type="primary" block :disabled="!store.canGenerate || (!store.layout && !dirty)" @click="store.generate(dirty ? 'solve' : 'refine', currentRules())"><ReloadOutlined />{{ dirty ? '按新约束生成' : '优化剩余空间' }}</a-button>
        <a-button v-else block danger :disabled="store.activeJob.status === 'unknown'" :loading="store.action === 'cancel'" @click="store.cancelJob"><StopOutlined />取消当前任务</a-button>
        <p class="field-note" v-if="dirty">约束有修改，将保存为新版本并重新生成。</p>
      </section>
      <section v-if="store.scene?.floor?.public_areas?.length" class="inspector-section public-list-section"><h3>区域标记</h3><div class="public-area-row" v-for="area in store.scene.floor.public_areas" :key="area.id" :class="{ forbidden: area.kind === 'forbidden' }"><span>{{ area.name }}</span><strong>{{ areaM2(area.geometry).toFixed(2) }}㎡</strong><a-button type="text" size="small" :disabled="Boolean(store.activeJob || store.action)" @click="store.editDrawing({ action: 'erase', target_type: 'public', target_id: area.id })">抹除</a-button></div><p class="field-note">禁区禁止房间和通路穿越；其他功能区预留使用，内部设施需另行设计。</p></section>
      <section class="inspector-section task-section"><h3>最近任务</h3>
        <div v-if="store.activeJob" class="active-task"><LoadingOutlined v-if="store.activeJob.status !== 'unknown'" spin /><ClockCircleOutlined v-else /><strong>{{ store.activeJob.stage }}</strong><span>{{ store.activeJob.elapsed_seconds.toFixed(0) }}s / {{ store.activeJob.budget_seconds }}s</span></div>
        <div v-for="job in store.jobs.slice(0, 3)" :key="job.id" class="task-row"><span class="task-state" :class="job.status"></span><div><strong>{{ job.mark_numbers?.length ? '标记区域优化' : job.mode === 'refine' ? '剩余空间优化' : '完整方案生成' }}</strong><small>{{ job.stage }}</small></div><span>{{ statusNames[job.status] }}</span></div>
        <div v-if="!store.jobs.length && store.layout" class="reference-task"><CheckCircleFilled /><div><strong>{{ store.layout.reference ? '实图验证方案已载入' : '完整方案已载入' }}</strong><small>独立几何校验已通过；导出时复核 DXF</small></div></div>
        <p v-if="!store.jobs.length && !store.layout" class="field-note">尚未生成布局</p>
        <div v-if="store.layout" class="validation-mini"><span>实际床位 <strong>{{ store.layout.metrics.beds }}</strong></span><span>尽端 <strong>{{ store.layout.validation.topology.dead_ends }}</strong></span><span>桥边 <strong>{{ store.layout.validation.topology.bridges }}</strong></span></div>
      </section>
      </template>
    </div>
    <div v-else-if="store.activeTab === 'assistant'" class="assistant-surface">
      <div class="assistant-quick-tools">
        <a-button size="small" :aria-pressed="store.layers.remaining" :disabled="!store.layers.remaining && !store.selected?.geometry_confirmed" :loading="store.action === 'regions'" @click="store.inspectRegions">{{ store.layers.remaining ? '隐藏剩余空间' : '检查剩余空间' }}</a-button>
        <a-button size="small" :disabled="!store.layout || !!store.activeJob || !!store.action" @click="emit('mark')">标记浪费</a-button>
        <a-button size="small" :disabled="!store.layout" @click="verify">几何复核</a-button>
      </div>
      <p v-if="verifyMessage" class="assistant-verification" role="status">{{ verifyMessage }}</p>
      <ChatPanel ref="chat" @model="emit('model')" @view="emit('view', $event)" />
    </div>
    <div v-else class="inspector-body"><p class="muted-copy">选择或导入一张 DXF 图纸。</p></div>
  </InspectorFrame>
</template>
