<script setup>
import { computed, ref, watch } from 'vue'
import { BorderOutlined, CheckCircleOutlined } from '@ant-design/icons-vue'
import { useWorkspace } from '../stores/workspace'

const store = useWorkspace()
const props = defineProps({ boundary: Array })
const emit = defineEmits(['draw'])
const unit = ref(null)
const candidateId = ref(null)
const reviewed = ref(false)
const manual = ref(null)
watch(() => store.scene?.revision_id, () => {
  unit.value = store.scene?.frame.unit_confirmed ? store.scene.frame.millimeters_per_unit : null
  candidateId.value = store.scene?.boundary_candidates.length === 1 ? store.scene.boundary_candidates[0].id : null
  reviewed.value = false
  manual.value = null
}, { immediate: true })
watch(() => props.boundary, (value) => { if (value?.length >= 3) { manual.value = value; candidateId.value = null } })
const selected = computed(() => manual.value || store.scene?.boundary_candidates.find((c) => c.id === candidateId.value)?.geometry.coordinates[0])
const area = computed(() => {
  if (!selected.value || !unit.value) return 0
  const polygon = selected.value
  let sum = 0
  for (let i = 0; i < polygon.length; i++) { const next = polygon[(i + 1) % polygon.length]; sum += polygon[i][0] * next[1] - next[0] * polygon[i][1] }
  return Math.abs(sum / 2) * (unit.value / store.scene.frame.millimeters_per_unit) ** 2
})
async function confirm() {
  const frame = store.scene.frame
  const boundary_source = selected.value.map(([x, y]) => ({ x: x * 1000 / frame.millimeters_per_unit + frame.origin[0], y: y * 1000 / frame.millimeters_per_unit + frame.origin[1] }))
  await store.confirm({ millimeters_per_unit: unit.value, boundary_source })
}
</script>

<template>
  <div class="geometry-review inspector-body">
    <section class="inspector-section"><h3>确认图纸</h3><p class="muted-copy">图纸存在歧义。确认单位和可排范围后，服务端保留识别到的墙、柱及结构，再生成布局。</p></section>
    <section class="inspector-section">
      <h3>图纸单位</h3>
      <label class="stacked-field"><span>每图纸单位对应毫米数</span><a-input-number v-model:value="unit" :min=".001" :max="1000000" :step="1" placeholder="例如毫米图为1" /></label>
      <p class="field-note">毫米图填1，米图填1000；单位错误会改变面积与床位尺寸。</p>
    </section>
    <section class="inspector-section">
      <h3>可排房边界</h3>
      <a-select v-model:value="candidateId" placeholder="选择识别到的闭合边界" class="full-width" @change="manual = null" :options="store.scene?.boundary_candidates.map((c, i) => ({ value: c.id, label: `${i + 1}. ${c.layer} · ${c.area_m2.toFixed(1)}㎡` }))" />
      <a-button class="draw-boundary-button" block @click="emit('draw')"><BorderOutlined />在画布上标边界</a-button>
      <p class="field-note" v-if="manual">已标出 {{ manual.length }} 个边界点</p>
      <div class="review-area" v-if="selected && unit">范围面积 <strong>{{ area.toFixed(2) }} ㎡</strong></div>
    </section>
    <section class="inspector-section findings-section"><h3>需要核对</h3><p v-for="finding in store.scene?.findings" :key="finding">{{ finding }}</p></section>
    <section class="inspector-section">
      <a-checkbox v-model:checked="reviewed">已核对单位、边界与保护对象</a-checkbox>
      <a-button type="primary" block class="confirm-geometry-button" :loading="store.action === 'review'" :disabled="!reviewed || !unit || !selected || area < 4" @click="confirm"><CheckCircleOutlined />确认并进入排房</a-button>
    </section>
  </div>
</template>
