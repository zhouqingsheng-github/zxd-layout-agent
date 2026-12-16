<script>
// 随工作台读取同一构建的模块，避免窗口打开期间重新打包清掉旧文件。
// 单独处理加载失败，保证 2D 编辑仍可用。仅切换画布视图时创建 WebGL 场景。
const previewModule = import('../preview/viewer').catch(failure => {
  console.error('三维组件加载失败', failure)
  return null
})
</script>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import {
  AimOutlined, ArrowLeftOutlined, BlockOutlined, DownOutlined, EnvironmentOutlined, EyeOutlined,
  LeftOutlined, RightOutlined, UpOutlined,
} from '@ant-design/icons-vue'

const props = defineProps({ floor: Object, layout: Object, roomId: String })
const emit = defineEmits(['close'])
const canvas = ref(null)
const map = ref(null)
const walking = ref(false)
const loading = ref(true)
const error = ref('')
const rooms = shallowRef([])
const current = ref('')
const area = ref('')
const hover = shallowRef(null)
const canWalk = computed(() => rooms.value.some(room => !room.disabled))
const activeRoom = computed(() => rooms.value.find(r => r.value === current.value))
const arrows = [
  { code: 'KeyW', name: '向前走', icon: UpOutlined },
  { code: 'KeyA', name: '向左移', icon: LeftOutlined },
  { code: 'KeyS', name: '向后退', icon: DownOutlined },
  { code: 'KeyD', name: '向右移', icon: RightOutlined },
]
let viewer
let disposed = false

function press(event, code) {
  event.currentTarget.setPointerCapture(event.pointerId)
  canvas.value.focus({ preventScroll: true })
  viewer.press(code, true)
}
function contextLost() {
  if (disposed) return
  error.value = '图形连接已中断，请返回平面后重新打开预览。'
  viewer?.dispose()
  viewer = null
}
onMounted(async () => {
  canvas.value.focus({ preventScroll: true })
  try {
    const module = await previewModule
    if (disposed) return
    if (!module) {
      error.value = '未能加载三维组件。请保存当前操作后刷新工作台，再切换三维视图。'
      return
    }
    viewer = module.createViewer(canvas.value, map.value, props.floor, props.layout, {
      mode: value => { walking.value = value },
      location: (id, name) => { current.value = id; area.value = name },
      hover: value => { hover.value = value },
    })
    rooms.value = viewer.rooms
    if (props.roomId && !viewer.jump(props.roomId)) {
      error.value = `${props.roomId} 门口没有可站立的位置，请返回平面选择其他房间。`
    }
  } catch (failure) {
    error.value = failure?.message?.includes('WebGL') ? failure.message : '三维场景初始化失败，请返回平面后重试。'
    console.error('三维场景初始化失败', failure)
  } finally {
    loading.value = false
  }
})
onBeforeUnmount(() => {
  disposed = true
  viewer?.dispose()
})
</script>

<template>
  <div class="preview" role="region" aria-label="三维看房" @keydown.esc.stop="emit('close')">
    <header>
      <a-button size="small" aria-label="2D 平面" @click="emit('close')" title="返回 2D 平面 (Esc)"><ArrowLeftOutlined />2D 平面</a-button>
      <template v-if="!loading && !error">
        <div class="switch" role="group" aria-label="视图模式">
          <a-button size="small" aria-label="3D 鸟瞰" :type="walking ? 'text' : 'primary'" :aria-pressed="!walking" @click="viewer.mode(false)"><BlockOutlined />3D 鸟瞰</a-button>
          <a-button size="small" aria-label="VR 漫游" :type="walking ? 'primary' : 'text'" :disabled="!canWalk" :aria-pressed="walking" @click="viewer.mode(true)"><EyeOutlined />VR 漫游</a-button>
        </div>
        <div class="actions">
          <template v-if="walking">
            <a-button v-for="desk in activeRoom?.desks" :key="desk.id" size="small"
              :title="desk.loft ? '查看上床下桌' : '查看床位书桌'" @click="viewer.jump(desk.id)">桌 {{ desk.number }}</a-button>
          </template>
          <a-select size="small" show-search :value="walking && current || undefined" :options="rooms"
            option-filter-prop="label" placeholder="房间或公区" aria-label="按房号或公区进入"
            :disabled="!canWalk" @select="viewer.jump($event)" />
          <a-button size="small" title="重置视角" aria-label="重置视角" @click="viewer.reset()"><AimOutlined /></a-button>
        </div>
      </template>
    </header>
    <section>
      <canvas ref="canvas" tabindex="0" class="scene" :class="{ selectable: hover }"
        :aria-label="walking ? '第一人称漫游，拖动环视，WASD 行走' : '三维鸟瞰，拖动旋转，滚轮缩放，点击房间进入'"
        @webglcontextlost="contextLost" />
      <div v-if="error" class="message" role="alert">
        {{ error }}<a-button @click="emit('close')">返回平面</a-button>
      </div>
      <div class="message" role="status" v-else-if="loading"><a-spin />正在构建三维布局…</div>
      <template v-else>
        <div v-if="hover" class="room-tip" :style="{ left: hover.x + 'px', top: hover.y + 'px' }">{{ hover.label }}</div>
        <div v-if="walking" class="movement" role="group" aria-label="移动方向">
          <button v-for="item in arrows" :key="item.code" :aria-label="item.name"
            @pointerdown.prevent="press($event, item.code)" @lostpointercapture="viewer?.press(item.code, false)"
            @keydown.space.prevent="viewer.press(item.code, true)" @keyup.space="viewer.press(item.code, false)"
            @blur="viewer?.press(item.code, false)" @contextmenu.prevent><component :is="item.icon" /></button>
        </div>
        <div class="hint" v-if="walking">拖动环视　WASD 行走　{{ activeRoom?.hasPods ? '点击床舱开合床帘' : '← → 转向' }}</div>
        <div class="hint" v-else>拖动旋转　右键平移　滚轮缩放　点击房间进入</div>
      </template>
      <div v-show="walking && !error" class="map">
        <span><EnvironmentOutlined />{{ area || current }}</span>
        <canvas ref="map" aria-label="楼层小地图，点击切换房间" title="点击房间进入" />
      </div>
    </section>
    <footer>示意层高 2.8 m · 门高 2.1 m · 视高 1.6 m</footer>
  </div>
</template>

<style scoped>
.preview {
  position: absolute; inset: 0;
  display: flex; flex-direction: column; margin: 0; padding: 0; border: 0;
  background: var(--canvas); color: var(--ink); overflow: hidden;
}
header, .actions, .switch, .map span { display: flex; align-items: center; gap: 6px; }
header { flex-wrap: wrap; padding: 10px 14px; background: white; border-bottom: 1px solid var(--line); }
header .ant-btn { height: 28px; font-size: 12px; }
footer { color: #687988; font-size: 10px; padding: 4px 14px; text-align: right; }
.actions { margin-left: auto; }
.actions .ant-select { width: 125px; }
.switch { gap: 2px; background: #f0f3f7; padding: 3px; border-radius: 8px; }
section { position: relative; flex: 1; min-height: 0; overflow: hidden; }
.scene { position: absolute; inset: 0; width: 100%; height: 100%; touch-action: none; cursor: grab; outline: 0; }
.selectable { cursor: pointer; }
.scene:active { cursor: grabbing; }
.message { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 14px; background: var(--canvas); padding: 16px; }
.room-tip, .hint { pointer-events: none; padding: 9px 14px; border-radius: 6px; color: #fff; background: #192d40da; white-space: nowrap; font-size: 12px; }
.room-tip { position: absolute; transform: translate(-50%, -125%); }
.hint { position: absolute; left: 50%; bottom: 18px; transform: translateX(-50%); }
.map { position: absolute; bottom: 20px; right: 20px; border-radius: 9px; width: 205px; overflow: hidden; background: #fffffff2; box-shadow: 0 3px 20px #1f2a3d33; }
.map span { padding: 9px 12px 0; font-weight: 600; font-size: 12px; gap: 5px; }
.map .anticon { color: var(--accent); }
.map canvas { display: block; width: 100%; cursor: pointer; }
.movement { position: absolute; bottom: 20px; left: 20px; display: grid; grid-template-columns: repeat(3, 40px); gap: 5px; }
.movement button { touch-action: none; user-select: none; cursor: pointer; width: 40px; height: 40px; color: var(--ink); background: #ffffffed; font-size: 16px; border: 0; border-radius: 7px; box-shadow: 0 2px 7px #18243133; }
.movement button:first-child { grid-column: 2; }
.movement button:nth-child(2) { grid-column: 1; }
.movement button:active { color: white; background: var(--accent); }
@container (max-width: 780px) {
  .movement + .hint { display: none; }
  .map { right: 12px; bottom: 12px; width: 150px; }
  .movement { left: 12px; bottom: 12px; }
  header, footer { padding-inline: 12px; }
}
@container (max-width: 500px) {
  header { height: auto; padding-block: 9px; flex-wrap: wrap; }
  .switch { order: 3; width: 100%; }
  .switch .ant-btn { flex: 1; }
  .actions .ant-select { width: 130px; }
  footer { font-size: 10px; }
  .hint { font-size: 11px; }
}
@media (pointer: coarse) {
  .hint { display: none; }
}
</style>
