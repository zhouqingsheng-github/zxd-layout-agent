<script setup>
import { computed, ref, watchPostEffect } from 'vue'
import { useWorkspace } from '../stores/workspace'

const props = defineProps({ plan: { type: Object, required: true }, sending: Boolean })
const emit = defineEmits(['decide'])
const store = useWorkspace()
const preview = ref(null)
const confirmed = ref(false)
const variantIndex = ref(0)
const merge = computed(() => props.plan.variants?.[variantIndex.value])
const loss = computed(() => merge.value ? merge.value.beds_before - merge.value.beds_after : 0)
const oldRooms = computed(() => store.layout?.layout.rooms.filter(r => merge.value?.room_ids.includes(r.id)) || [])
const viewBox = computed(() => {
  const points = oldRooms.value.flatMap(room => room.envelope.coordinates[0])
  const xs = points.map(p => p[0]), ys = points.map(p => -p[1])
  const x = Math.min(...xs), y = Math.min(...ys)
  return [x - .24, y - .24, Math.max(...xs) - x + .48, Math.max(...ys) - y + .48].join(' ')
})
function path(geometry) {
  return geometry.coordinates.map(ring => 'M' + ring.map(([x, y]) => x + ',' + -y).join('L') + 'Z').join(' ')
}
function polyline(points) {
  return points.map(([x, y]) => x + ',' + -y).join(' ')
}
const stale = computed(() => props.plan.project_id !== store.selectedId ||
  props.plan.revision_id !== store.scene?.revision_id ||
  props.plan.result_id !== (store.layout?.result_id ?? null) ||
  props.plan.marks.some(m => !store.marks.some(active => active.id === m.id)))
const check = computed(() => ({
  demolish: '我已确认红色墙线属于允许拆改的非承重隔墙',
  mark_exit: '我已根据现场或图纸核实实际安全出口',
})[props.plan.action])
function apply() {
  emit('decide', {
    decision: 'apply',
    ...(merge.value ? { merge_beds: merge.value.beds } : {}),
    confirm_non_load_bearing: props.plan.action === 'demolish' && confirmed.value,
    confirm_actual_exit: props.plan.action === 'mark_exit' && confirmed.value,
  })
}

// 只画本轮服务端选中的对象，底图按整个图块标红，包括平面视图隐藏的文字和家具。
watchPostEffect(() => {
  if (!preview.value || stale.value) return
  const { plan } = props
  const { floor, entities } = store.scene
  const red = [], background = []
  const handles = new Set(plan.handles)
  function rings(area) {
    if (area?.type === 'Polygon') return area.coordinates
    return area?.type === 'MultiPolygon' ? area.coordinates.flat() : []
  }
  background.push(...rings(floor.boundary))
  for (const e of entities) {
    if (handles.has(e.source_handle)) red.push(e.points || [e.position])
    else if (e.points && e.role !== 'ignore') background.push(e.points)
  }
  for (const r of store.layout?.layout.rooms || []) {
    const target = plan.room_ids?.includes(r.id) ? red : background
    target.push(...rings(r.envelope))
  }
  for (const area of floor.public_areas || []) {
    if (area.id === plan.target_id) red.push(...rings(area.geometry))
  }
  for (const item of floor.erasure_guides?.remnants || []) {
    if (plan.remnants?.includes(item.id)) red.push(...rings(item.geometry))
  }
  if (plan.point) red.push([plan.point])
  if (plan.lines) red.push(...plan.lines)
  if (['draw', 'add_mark', 'remove_mark'].includes(plan.action)) {
    for (const [x,y,xx,yy] of plan.frames) red.push([[x,y],[xx,y],[xx,yy],[x,yy],[x,y]])
  }
  const ctx = preview.value.getContext('2d')
  const { width, height } = preview.value
  let left = Infinity, bottom = Infinity, right = -Infinity, top = -Infinity
  for (const line of red) for (const [x,y] of line) {
    left = Math.min(left, x); right = Math.max(right, x)
    bottom = Math.min(bottom, y); top = Math.max(top, y)
  }
  if (!red.length) return
  const scale = Math.min((width - 54) / Math.max(right - left, 3), (height - 54) / Math.max(top - bottom, 3))
  ctx.resetTransform()
  ctx.clearRect(0, 0, width, height)
  ctx.translate(width / 2, height / 2)
  ctx.scale(scale, -scale)
  ctx.translate(-(left + right) / 2, -(top + bottom) / 2)
  for (const lines of [background, red]) {
    ctx.strokeStyle = lines === red ? '#c53c32' : '#a3afb9'
    ctx.lineWidth = (lines === red ? 3.2 : 1.3) / scale
    ctx.beginPath()
    for (const line of lines) {
      if (!line.length) continue
      ctx.moveTo(...line[0])
      if (line.length === 1) ctx.arc(...line[0], 7 / scale, 0, 2 * Math.PI)
      else for (const point of line) ctx.lineTo(...point)
    }
    ctx.stroke()
  }
})
</script>

<template>
  <div class="canvas-action">
    <span v-if="stale" role="status">图纸或标记已更新，请重新发起操作。</span>
    <template v-else>
      <div v-if="merge" class="merge">
        <div v-if="plan.variants.length > 1" class="bed-options" role="group" aria-label="合并后床位">
          <button v-for="(variant, index) in plan.variants" :key="variant.beds" :aria-pressed="index === variantIndex"
            :disabled="sending" @click="variantIndex = index">{{ variant.beds }} 床方案</button>
        </div>
        <div class="comparison">
          <div v-for="(group, index) in [oldRooms, [merge.merged_room]]" :key="index">
            <svg :viewBox="viewBox" role="img" :aria-label="index ? '合并后平面图' : '原房间平面图'" fill-rule="evenodd">
              <g v-for="room in group" :key="room.id">
                <path :d="path(room.envelope)" fill="#6c8492" />
                <path :d="path(room.net)" :fill="index ? '#bde6d1' : '#e1eaf2'" />
                <path :d="path(room.door)" fill="#2867df" />
                <g v-for="(bed, i) in room.beds" :key="i">
                  <path v-if="room.bed_symbols?.[i]?.pod?.level !== 2" :d="path(bed)" fill="white" stroke="#668193" stroke-width=".035" />
                  <g v-if="room.bed_symbols?.[i]?.pod">
                    <polyline :points="polyline(room.bed_symbols[i].pod.outline)" fill="none" stroke="#805b40" stroke-width=".09" />
                    <polyline v-for="(curtain, j) in room.bed_symbols[i].pod.curtains" :key="j" :points="polyline(curtain)" fill="none" stroke="#087c79" stroke-width=".075" />
                    <text v-if="!room.bed_symbols[i].pod.loft" :x="room.bed_symbols[i].pod.center[0]" :y="-room.bed_symbols[i].pod.center[1]" text-anchor="middle" dominant-baseline="central" fill="#22575a" :font-size="room.bed_symbols[i].pod.stacked ? .29 : .38">{{ room.bed_symbols[i].pod.stacked ? (room.bed_symbols[i].pod.level === 2 ? '上' : '下') : '' }}{{ room.bed_symbols[i].pod.number }}</text>
                  </g>
                  <g v-if="room.bed_symbols?.[i]?.desk">
                    <path :d="path(room.bed_symbols[i].desk.chair)" fill="#57928b" />
                    <path :d="path(room.bed_symbols[i].desk.top)" fill="#f4ce9c" stroke="#875430" stroke-width=".026" />
                  </g>
                </g>
              </g>
            </svg>
            <span>{{ index ? '合并后' : '当前' }} · {{ index ? merge.beds : merge.before_beds }} 床</span>
            <strong>{{ (index ? merge.after_area : merge.before_area).toFixed(2) }} ㎡</strong>
          </div>
        </div>
        <div>净宽 × 净深 {{ merge.width.toFixed(2) }} × {{ merge.depth.toFixed(2) }} 米</div>
        <div>全层 {{ merge.rooms_before }} → {{ merge.rooms_after }} 间，{{ merge.beds_before }} → {{ merge.beds_after }} 床</div>
        <div class="validation">几何复核通过{{ merge.loop_ok ? ' · 走廊成环' : '' }} · 消防待核验</div>
      </div>
      <canvas v-else-if="plan.action !== 'undo'" ref="preview" width="600" height="310" aria-label="本次操作预览，红色为选中对象" />
      <a-checkbox v-if="check" v-model:checked="confirmed">{{ check }}</a-checkbox>
      <div class="actions">
        <a-button size="small" aria-label="取消" :disabled="sending" @click="emit('decide', { decision: 'cancel' })">取消</a-button>
        <a-button type="primary" size="small" :loading="sending" :disabled="!!store.action || !!store.activeJob || (!!check && !confirmed)" @click="apply">{{ plan.title }}{{ loss > 0 ? '（减少 ' + loss + ' 床）' : '' }}</a-button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.canvas-action { margin-top: 8px; font-size: 12px; color: #806949; }
.merge { line-height: 1.8; color: #425b70; font-variant-numeric: tabular-nums; }
.comparison, .bed-options { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-bottom: 8px; }
.comparison > div { min-width: 0; text-align: center; background: #f5f8fa; border-radius: 6px; padding: 6px; }
.comparison svg { width: 100%; height: 85px; display: block; }
.comparison strong { display: block; color: #20394b; font-size: 14px; }
.bed-options button { cursor: pointer; color: #4a6276; background: white; border: 1px solid #dbe2ec; border-radius: 5px; padding: 3px; }
.bed-options button[aria-pressed=true] { background: #edf4ff; color: var(--accent); border-color: var(--accent); }
.validation { font-size: 11px; color: #61788b; }
.canvas-action canvas { display: block; width: 100%; height: auto; background: #f6f8fa; border: 1px solid #dfe5eb; border-radius: 6px; }
.canvas-action .ant-checkbox-wrapper { font-size: 12px; margin-top: 8px; }
.actions { margin-top: 9px; display: flex; justify-content: flex-end; gap: 8px; }
</style>
