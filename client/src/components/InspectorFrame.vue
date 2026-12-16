<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { BorderRightOutlined, HolderOutlined, SwitcherOutlined } from '@ant-design/icons-vue'

const minWidth = 304
const minHeight = 540
const minCanvas = 448
const inset = 8
const panel = ref(null)
const space = ref({ width: 0, height: 0, canvasLeft: 0 })
const desktop = computed(() => space.value.width > 760)
const dockWidth = ref(null)
const floating = ref(false)
const position = ref(null)
const drag = ref(null)
let observer

onMounted(() => {
  const workspace = panel.value.parentElement
  const drawing = workspace.querySelector('.drawing-workspace')
  observer = new ResizeObserver(([{ contentRect }]) => {
    const { width, height } = contentRect
    if (width <= 760) drag.value = null
    space.value = { width, height, canvasLeft: drawing.offsetLeft }
  })
  observer.observe(workspace)
})
onBeforeUnmount(() => observer?.disconnect())

function clamp(value, min, max) { return Math.max(min, Math.min(value, max)) }
const dockMax = computed(() => Math.max(minWidth, space.value.width - space.value.canvasLeft - minCanvas))
const panelRect = computed(() => {
  const { width: w, height: h } = space.value
  const docked = clamp(dockWidth.value ?? (w > 1280 ? 340 : minWidth), minWidth, dockMax.value)
  if (!floating.value || !desktop.value) return { width: docked }

  // 只限制实际显示区域，窗口恢复大小时仍可回到上次拖放的位置。
  const saved = position.value
  const width = clamp(saved?.width ?? Math.max(420, docked), minWidth, w - 2 * inset)
  const height = Math.max(0, Math.min(saved?.height ?? clamp(h - 208, 560, 760), h - 2 * inset))
  const left = clamp(saved?.left ?? w - width - 16, inset, w - width - inset)
  const top = clamp(saved?.top ?? h - height - 16, inset, h - height - inset)
  return { left, top, width, height }
})
const panelStyle = computed(() => desktop.value
  ? Object.fromEntries(Object.entries(panelRect.value).map(([key, value]) => [key, value + 'px']))
  : null)
const widthLimit = computed(() => desktop.value && floating.value
  ? panelRect.value.left + panelRect.value.width - inset : dockMax.value)

function resizeLeft(rect, delta) {
  const width = clamp(rect.width - delta, minWidth, widthLimit.value)
  if (floating.value) position.value = { ...rect, left: rect.left + rect.width - width, width }
  else dockWidth.value = width
}
function startDrag(event, mode) {
  if (!desktop.value || event.button !== 0 || drag.value) return
  if (mode === 'move' && (!floating.value || event.target.closest('button'))) return
  event.preventDefault()
  event.currentTarget.setPointerCapture(event.pointerId)
  drag.value = { id: event.pointerId, mode, x: event.clientX, y: event.clientY, rect: panelRect.value }
}
function move(event) {
  if (event.pointerId !== drag.value?.id) return
  const { rect, x, y, mode } = drag.value
  const dx = event.clientX - x
  const dy = event.clientY - y
  const { width, height } = space.value
  if (mode === 'left') resizeLeft(rect, dx)
  else if (mode === 'move') {
    position.value = {
      ...rect,
      left: clamp(rect.left + dx, inset, width - rect.width - inset),
      top: clamp(rect.top + dy, inset, height - rect.height - inset),
    }
  } else {
    position.value = {
      ...rect,
      width: clamp(rect.width + dx, minWidth, width - rect.left - inset),
      height: clamp(rect.height + dy, minHeight, height - rect.top - inset),
    }
  }
}
function endDrag(event) {
  if (event.pointerId !== drag.value?.id) return
  // 画布重绘时，最后一次 pointermove 可能被合并，松手处才是最终位置。
  if (event.type === 'pointerup') move(event)
  drag.value = null
}
</script>

<template>
  <aside ref="panel" class="layout-inspector" aria-label="布局约束与助手"
    :class="{ floating: desktop && floating, dragging: drag }" :style="panelStyle"
    @pointermove="move" @pointerup="endDrag" @pointercancel="endDrag" @lostpointercapture="endDrag">
    <div v-if="desktop" class="inspector-resizer" role="separator" tabindex="0" aria-orientation="vertical"
      aria-label="调整布局面板宽度" title="拖动调整宽度" :aria-valuemin="minWidth"
      :aria-valuemax="widthLimit" :aria-valuenow="panelRect.width"
      @pointerdown="startDrag($event, 'left')" @keydown.left.prevent="resizeLeft(panelRect, -16)"
      @keydown.right.prevent="resizeLeft(panelRect, 16)" />
    <div class="inspector-header" @pointerdown="startDrag($event, 'move')">
      <div class="inspector-tabs" role="tablist" aria-label="布局面板"><slot name="tabs" /></div>
      <div v-if="desktop && floating" class="inspector-grip" title="拖动移动面板"><HolderOutlined aria-hidden="true" /></div>
      <button v-if="desktop" class="inspector-toggle" type="button" :title="floating ? '停靠到右侧' : '悬浮在画布上方'"
        @click="floating = !floating">
        <BorderRightOutlined v-if="floating" aria-hidden="true" /><SwitcherOutlined v-else aria-hidden="true" />
        {{ floating ? '停靠' : '悬浮' }}
      </button>
    </div>
    <slot />
    <div v-if="desktop && floating" class="inspector-corner" title="拖动调整大小" @pointerdown="startDrag($event, 'corner')" />
  </aside>
</template>
