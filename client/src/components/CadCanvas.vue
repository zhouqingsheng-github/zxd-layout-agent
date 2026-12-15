<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { layoutApi } from '../api/layout'
import { AimOutlined, BorderOuterOutlined, CheckOutlined, ClearOutlined, CloseOutlined, DragOutlined, EnvironmentOutlined, LayoutOutlined, MinusOutlined, PlusOutlined, ScanOutlined, ScissorOutlined, ShopOutlined, StopOutlined, UndoOutlined } from '@ant-design/icons-vue'

const props = defineProps({ scene: Object, result: Object, layers: Object, regions: Array, loading: Boolean, drawing: Boolean,
  tool: { type: String, default: 'pan' }, editable: Boolean, busy: Boolean, canUndo: Boolean, markId: String })
const emit = defineEmits(['boundary', 'cancel-drawing', 'tool', 'edit', 'notice', 'mark'])
const container = ref(null)
const canvas = ref(null)
const topbar = ref(null)
const toolbarHeight = ref(36)
// 待确认的选区和点位整体替换，坐标保持为 Electron 能直接传递的普通对象。
const pendingDemolition = shallowRef(null)
const demolitionPreview = ref(null)
const demolitionConfirmed = ref(false)
const pendingExit = shallowRef(null)
const exitConfirmed = ref(false)
const areaTools = [
  { key: 'lobby', label: '画大堂', name: '大堂', icon: LayoutOutlined, fill: '#E9DEC9' },
  { key: 'reception', label: '画前台', name: '前台', icon: ShopOutlined, fill: '#F7E6C4' },
  { key: 'toilet', label: '画卫生区', name: '卫生区域', icon: BorderOuterOutlined, fill: '#DFE8F3' },
  { key: 'forbidden', label: '画禁区', name: '禁区', icon: StopOutlined, fill: '#E4636359' },
]
const roomColors = { 1: '#D1E9F6', 2: '#CFE9D6', 3: '#E5D6F1' }
const modeHint = computed(() => props.tool === 'erase' ? '点选或框选对象，短门窗线可框线头，松开抹除标红部分'
  : props.tool === 'waste' ? '框住觉得浪费的地方，可连续标记。点击编号查看空余面积'
  : props.tool === 'demolish' ? (pendingDemolition.value && !pendingDemolition.value.preview
    ? '正在识别墙线…' : '大致框住隔墙，自动识别框内墙线，跳过保护区域')
    : props.tool === 'exit' ? '点击已核实的安全出口净开口；点击已有标记可移除，操作可撤销'
    : props.tool === 'forbidden' ? '大致框住一片，自动贴墙、沿边界填充，可连续框选'
    : `拖出矩形，保存为${areaTools.find((item) => item.key === props.tool)?.name || '功能区域'}`)
const viewport = ref({ width: 1, height: 1 })
const camera = ref({ scale: 1, x: 0, y: 0, fitted: 1 })
const points = ref([])
const pointer = ref(null)
const zoomPercent = computed(() => Math.round(camera.value.scale / camera.value.fitted * 100))
let sourcePaths = []
let sourceHits = []
let roomPaths = []
let shapes = {}
let frame = 0
let observer
let toolbarObserver
let drag

function pathFor(geometry) {
  const path = new Path2D()
  function line(coordinates, closed = false) {
    if (!coordinates?.length) return
    path.moveTo(coordinates[0][0], coordinates[0][1])
    for (let i = 1; i < coordinates.length; i++) path.lineTo(coordinates[i][0], coordinates[i][1])
    if (closed) path.closePath()
  }
  function visit(value) {
    if (!value) return
    if (value.type === 'Polygon') value.coordinates.forEach((ring) => line(ring, true))
    else if (value.type === 'MultiPolygon') value.coordinates.forEach((polygon) => polygon.forEach((ring) => line(ring, true)))
    else if (value.type === 'LineString') line(value.coordinates)
    else if (value.type === 'MultiLineString') value.coordinates.forEach((coordinates) => line(coordinates))
    else if (value.type === 'GeometryCollection') value.geometries.forEach(visit)
  }
  visit(geometry)
  return path
}

function polygonsOf(geometry) {
  if (geometry?.type === 'Polygon') return [geometry.coordinates]
  return geometry?.type === 'MultiPolygon' ? geometry.coordinates : []
}

// 只吸附沿框边延伸的直墙及楼层边线，忽略门扇圆弧和短小标记。
function wallGuides(floor) {
  const guides = [[], []]
  for (const geometry of [floor?.fixed, floor?.boundary]) {
    for (const ring of polygonsOf(geometry).flat()) {
      for (let i = 1; i < ring.length; i++) {
        const a = ring[i - 1], b = ring[i]
        for (const axis of [0, 1]) {
          if (Math.abs(a[axis] - b[axis]) > 1e-5) continue
          const low = Math.min(a[1 - axis], b[1 - axis]), high = Math.max(a[1 - axis], b[1 - axis])
          if (high - low >= .3) guides[axis].push({ at: a[axis], low, high })
        }
      }
    }
  }
  return guides
}

function dragBounds(start, end) {
  const x = Math.min(start[0], end[0]), xx = Math.max(start[0], end[0])
  const y = Math.min(start[1], end[1]), yy = Math.max(start[1], end[1])
  if (props.tool !== 'forbidden') return [x, y, xx, yy]
  function snap(axis, edge, low, high) {
    const limit = Math.min(.4, 10 / camera.value.scale, (axis ? yy - y : xx - x) / 4)
    let result = edge, best = Infinity
    for (const guide of shapes.guides[axis]) {
      const distance = Math.abs(guide.at - edge)
      if (distance > limit) continue
      const overlap = Math.min(high, guide.high) - Math.max(low, guide.low)
      if (overlap < Math.min(1, (high - low) / 2)) continue
      if (distance < best) { result = guide.at; best = distance }
    }
    return result
  }
  return [snap(0, x, y, yy), snap(1, y, x, xx), snap(0, xx, y, yy), snap(1, yy, x, xx)]
}

function compile() {
  sourcePaths = []
  const byHandle = new Map()
  const grouped = new Map()
  const guides = props.scene?.floor?.erasure_guides
  const visible = new Set(props.scene?.layers.filter((layer) => layer.visible).map((layer) => layer.name))
  for (const entity of props.scene?.entities || []) {
    if (!entity.points || !visible.has(entity.layer)) continue
    if (!byHandle.has(entity.source_handle)) byHandle.set(entity.source_handle, {
      entities: [], bounds: [Infinity, Infinity, -Infinity, -Infinity], path: new Path2D(),
      tip: guides?.tips[entity.source_handle],
      edit: { action: 'erase', target_type: 'source', target_id: entity.id },
    })
    const hit = byHandle.get(entity.source_handle)
    hit.entities.push(entity)
    const bounds = hit.bounds
    for (const [x, y] of entity.points) {
      bounds[0] = Math.min(bounds[0], x); bounds[1] = Math.min(bounds[1], y)
      bounds[2] = Math.max(bounds[2], x); bounds[3] = Math.max(bounds[3], y)
    }
    hit.path.addPath(pathFor({ type: 'LineString', coordinates: entity.points }))
    if (!grouped.has(entity.layer)) grouped.set(entity.layer, new Path2D())
    const path = grouped.get(entity.layer)
    if (entity.points.length) {
      path.moveTo(...entity.points[0])
      entity.points.slice(1).forEach((point) => path.lineTo(...point))
      if (entity.closed) path.closePath()
    }
  }
  sourcePaths = [...grouped.values()]
  sourceHits = [...byHandle.values()]
  for (const { id, geometry } of guides?.remnants || []) {
    const points = geometry.coordinates[0]
    const xs = points.map(([x]) => x), ys = points.map(([, y]) => y)
    sourceHits.push({
      path: pathFor(geometry), entities: [{ points, footprint: geometry }],
      bounds: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)],
      edit: { action: 'erase', target_type: 'remnant', target_id: id },
    })
  }
  shapes = {}
  for (const key of ['boundary', 'fixed', 'columns', 'public']) shapes[key] = pathFor(props.scene?.floor?.[key])
  shapes.corridor = pathFor(props.result?.layout.corridor)
  shapes.marks = (props.result?.waste_marks || []).map(mark => ({ ...mark, path: pathFor(mark.geometry) }))
  shapes.publicAreas = (props.scene?.floor?.public_areas || []).map((area) => ({ ...area, path: pathFor(area.geometry) }))
  shapes.guides = wallGuides(props.scene?.floor)
  // public 包括禁区。分开绘制，保留遮罩下的原图和柱位。
  shapes.reserved = new Path2D(shapes.public)
  for (const area of shapes.publicAreas) if (area.kind === 'forbidden') shapes.reserved.addPath(area.path)
  shapes.unmarked = new Path2D(shapes.boundary)
  shapes.unmarked.addPath(shapes.public)
  shapes.demolition = (props.scene?.floor?.demolition?.scopes || []).map((scope) => ({ ...scope, path: pathFor(scope.mask) }))
  shapes.exits = props.scene?.floor?.exit_markers || (props.scene?.floor?.exits || []).map((point, index) => ({ id: `E${String(index + 1).padStart(2, '0')}`, point, confirmed_actual_exit: false }))
  roomPaths = (props.result?.layout.rooms || []).map((room) => ({
    ...room, envelopePath: pathFor(room.envelope), netPath: pathFor(room.net), doorPath: pathFor(room.door),
    bedPaths: room.beds.map((bed, index) => {
      const symbol = room.bed_symbols?.[index]
      return { frame: pathFor(bed), pillow: pathFor(symbol?.pillow), cover: pathFor(symbol?.cover), folds: (symbol?.folds || []).map(pathFor) }
    }),
    center: centroid(room.net),
  }))
  paint()
}

function centroid(geometry) {
  const points = geometry?.coordinates?.[0] || []
  if (!points.length) return [0, 0]
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1])
  return [(Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2]
}

function fit() {
  if (!props.scene?.bounds) return
  const [x, y, xx, yy] = props.scene.bounds
  const top = toolbarHeight.value + 72
  const availableHeight = Math.max(1, viewport.value.height - top - 40)
  const scale = Math.max(.01, Math.min((viewport.value.width - 100) / Math.max(xx - x, .1), availableHeight / Math.max(yy - y, .1)))
  camera.value = { scale, fitted: scale, x: viewport.value.width / 2 - (x + xx) / 2 * scale, y: top + availableHeight / 2 + (y + yy) / 2 * scale }
  paint()
}

function zoom(multiplier, location) {
  const { scale, x, y } = camera.value
  const at = location || [viewport.value.width / 2, viewport.value.height / 2]
  const next = Math.max(camera.value.fitted * .15, Math.min(camera.value.fitted * 30, scale * multiplier))
  camera.value = { ...camera.value, scale: next, x: at[0] - (at[0] - x) * next / scale, y: at[1] - (at[1] - y) * next / scale }
  paint()
}

function local(event) {
  const bounds = canvas.value.getBoundingClientRect()
  return [event.clientX - bounds.left, event.clientY - bounds.top]
}

function world(pixel) {
  return [(pixel[0] - camera.value.x) / camera.value.scale, (camera.value.y - pixel[1]) / camera.value.scale]
}

function down(event) {
  if (event.button !== 0) return
  if (props.tool !== 'pan' && !props.editable) return
  if (props.busy && (props.tool !== 'pan' || props.drawing)) return
  canvas.value.setPointerCapture(event.pointerId)
  drag = { pixel: local(event), x: camera.value.x, y: camera.value.y, moved: false }
}

function move(event) {
  const pixel = local(event)
  pointer.value = world(pixel)
  if (drag && !props.drawing && props.tool === 'pan') {
    const dx = pixel[0] - drag.pixel[0], dy = pixel[1] - drag.pixel[1]
    if (Math.hypot(dx, dy) > 3) drag.moved = true
    camera.value = { ...camera.value, x: drag.x + dx, y: drag.y + dy }
  }
  if (props.drawing || drag || props.tool === 'erase') paint()
}

function pickMark([x, y]) {
  const marks = [...(shapes.marks || [])].reverse()
  const hit = marks.find(({ bounds: [a, , , d] }) => Math.hypot(x - a, y - d) * camera.value.scale <= 12)
    || marks.find(({ bounds: [a, b, c, d] }) => x >= a && x <= c && y >= b && y <= d)
  if (hit) emit('mark', { id: hit.id })
}

function up(event) {
  if (props.drawing && drag && Math.hypot(...local(event).map((n, i) => n - drag.pixel[i])) < 4) {
    const point = world(local(event))
    const previous = points.value.at(-1)
    if (!previous || Math.hypot(point[0] - previous[0], point[1] - previous[1]) > .01) points.value.push(point)
    paint()
  } else if (drag && !props.drawing && props.tool === 'pan' && !drag.moved && !props.busy) {
    pickMark(world(local(event)))
  } else if (drag && props.tool !== 'pan' && !props.busy) {
    const start = world(drag.pixel), end = world(local(event))
    const distance = Math.hypot(...local(event).map((n, i) => n - drag.pixel[i]))
    if (props.tool === 'waste') {
      if (distance < 5) pickMark(end)
      else {
        const bounds = dragBounds(start, end)
        if (bounds[0] === bounds[2] || bounds[1] === bounds[3]) emit('notice', '请拖出矩形标记范围')
        else if (props.result) emit('mark', { bounds })
      }
    } else if (props.tool === 'exit') {
      if (distance < 5) {
        const existing = shapes.exits?.find((marker) => Math.hypot(marker.point[0] - end[0], marker.point[1] - end[1]) <= 12 / camera.value.scale)
        const point = existing?.point || end
        pendingExit.value = { point: { x: point[0], y: point[1] }, existing, revision: props.scene.revision_id, project: props.scene.project_id }
        exitConfirmed.value = false
      }
    } else if (props.tool === 'erase' && distance < 5) eraseAt(end)
    else if (distance >= 5) {
      let [x, y, xx, yy] = dragBounds(start, end)
      if (props.tool === 'demolish') {
        // 沿墙水平或竖直拖动时也能选中，容差仅用于过窄的一边。
        const half = Math.min(.05, 3 / camera.value.scale)
        if (xx - x < 2 * half) [x, xx] = [(x + xx) / 2 - half, (x + xx) / 2 + half]
        if (yy - y < 2 * half) [y, yy] = [(y + yy) / 2 - half, (y + yy) / 2 + half]
      }
      const polygon = [[x, y], [xx, y], [xx, yy], [x, yy]].map(([x, y]) => ({ x, y }))
      if (props.tool === 'demolish') {
        previewDemolition(polygon)
      } else emit('edit', props.tool === 'erase' ? { action: 'erase', polygon, include_source: props.layers.source, include_rooms: props.layers.rooms || props.layers.beds } : { action: 'draw_public', kind: props.tool, polygon })
    }
  }
  if (props.tool === 'erase') pointer.value = null
  drag = null
  paint()
}

async function previewDemolition(polygon) {
  const pending = { polygon, revision: props.scene.revision_id, project: props.scene.project_id }
  pendingDemolition.value = pending
  demolitionConfirmed.value = false
  try {
    const preview = await layoutApi.previewDemolition(pending.project, { revision_id: pending.revision, polygon })
    if (pendingDemolition.value !== pending) return
    const path = pathFor({ type: 'MultiLineString', coordinates: preview.lines })
    pendingDemolition.value = { ...pending, preview, path }
    paint()
  } catch (error) {
    if (pendingDemolition.value !== pending) return
    cancelDemolition()
    emit('notice', error.message)
  }
}

function drawDemolitionPreview() {
  const element = demolitionPreview.value, pending = pendingDemolition.value
  if (!element || !pending?.preview) return
  const [start, , end] = pending.polygon
  const { width, height } = element
  const scale = Math.min((width - 80) / Math.max(end.x - start.x, 1), (height - 80) / Math.max(end.y - start.y, 1))
  const ctx = element.getContext('2d')
  ctx.resetTransform()
  ctx.clearRect(0, 0, width, height)
  ctx.translate(width / 2, height / 2)
  ctx.scale(scale, -scale)
  ctx.translate(-(start.x + end.x) / 2, -(start.y + end.y) / 2)
  ctx.fillStyle = '#FFFFFF'; ctx.fill(shapes.boundary, 'evenodd')
  ctx.fillStyle = '#D7DFE4'; ctx.fill(shapes.fixed, 'evenodd'); ctx.fill(shapes.public, 'evenodd')
  ctx.strokeStyle = '#94A3B0'; ctx.lineWidth = 1.6 / scale
  sourcePaths.forEach((path) => ctx.stroke(path))
  ctx.strokeStyle = '#526473'; ctx.stroke(shapes.boundary)
  ctx.fillStyle = '#61717A'; ctx.fill(shapes.columns, 'evenodd')
  ctx.strokeStyle = '#D52D38'; ctx.lineWidth = 6 / scale; ctx.stroke(pending.path)
}

function cancelDemolition() { pendingDemolition.value = null; demolitionConfirmed.value = false; paint() }
function confirmDemolition() {
  const pending = pendingDemolition.value
  if (!pending?.preview || !demolitionConfirmed.value || props.busy) return
  if (pending.project !== props.scene?.project_id || pending.revision !== props.scene?.revision_id) {
    emit('notice', '图纸版本已变化，请重新框选隔墙范围'); cancelDemolition(); return
  }
  emit('edit', { action: 'demolish', polygon: pending.polygon, preview_id: pending.preview.preview_id, confirm_non_load_bearing: true })
  cancelDemolition()
}

function cancelExit() { pendingExit.value = null; exitConfirmed.value = false; paint() }
function saveExit(remove = false) {
  const pending = pendingExit.value
  if (!pending || props.busy || (!remove && !exitConfirmed.value)) return
  if (pending.project !== props.scene?.project_id || pending.revision !== props.scene?.revision_id) {
    emit('notice', '图纸版本已变化，请重新选择出口位置'); cancelExit(); return
  }
  if (remove) {
    if (!pending.existing) return
    emit('edit', { action: 'remove_exit', target_id: pending.existing.id })
  } else emit('edit', { action: 'mark_exit', point: pending.point, confirm_actual_exit: true })
  cancelExit()
}

function contains(geometry, point) {
  function ring(points) {
    let inside = false
    for (let i = 0, j = points.length - 1; i < points.length; j = i++) {
      const a = points[i], b = points[j]
      if ((a[1] > point[1]) !== (b[1] > point[1]) && point[0] < (b[0] - a[0]) * (point[1] - a[1]) / (b[1] - a[1]) + a[0]) inside = !inside
    }
    return inside
  }
  return polygonsOf(geometry).some((polygon) => ring(polygon[0]) && !polygon.slice(1).some(ring))
}

function eraseHit(point) {
  const exit = shapes.exits?.find((marker) => Math.hypot(marker.point[0] - point[0], marker.point[1] - point[1]) <= 8 / camera.value.scale)
  if (exit) {
    const path = new Path2D()
    path.arc(...exit.point, 7 / camera.value.scale, 0, 2 * Math.PI)
    return { path, edit: { action: 'remove_exit', target_id: exit.id } }
  }
  const area = shapes.publicAreas?.find((area) => contains(area.geometry, point))
  if (area) return { path: area.path, edit: { action: 'erase', target_type: 'public', target_id: area.id } }
  if (props.layers.rooms || props.layers.beds) {
    const room = roomPaths.find((room) => contains(room.net, point))
    if (room) return { path: room.envelopePath, edit: { action: 'erase', target_type: 'room', target_id: room.id } }
  }
  if (!props.layers.source) return null
  let nearest = null, inside = null, best = 6 / camera.value.scale
  for (const group of sourceHits) {
    const [x, y, xx, yy] = group.bounds
    if (point[0] < x - best || point[0] > xx + best || point[1] < y - best || point[1] > yy + best) continue
    for (const entity of group.entities) {
      const solid = entity.footprint || (entity.closed && ['column', 'fixed'].includes(entity.role)
        ? { type: 'Polygon', coordinates: [entity.points] } : null)
      if (solid && contains(solid, point)) inside = group
      for (let i = 1; i < entity.points.length; i++) {
        const a = entity.points[i - 1], b = entity.points[i], dx = b[0] - a[0], dy = b[1] - a[1]
        const length = dx * dx + dy * dy
        const t = length ? Math.max(0, Math.min(1, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length)) : 0
        const distance = Math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy)
        if (distance <= best) { best = distance; nearest = group }
      }
    }
    // 门的扇形中间没有线，点击门图块内部同样选中整组。
    if (!inside && group.entities.some(e => e.role === 'wall' && e.type === 'ARC')
        && point[0] >= x && point[0] <= xx && point[1] >= y && point[1] <= yy) inside = group
  }
  const target = nearest || inside
  return target && { path: target.path, edit: target.edit }
}

function eraseAt(point) {
  const hit = eraseHit(point)
  if (hit) emit('edit', hit.edit)
  else emit('notice', '未选中对象，请点击轮廓或框选完整对象')
}

function highlightErase(stroke) {
  if (!pointer.value || props.busy) return
  const end = pointer.value
  if (!drag || Math.hypot(...world(drag.pixel).map((v, i) => v - end[i])) * camera.value.scale < 5) {
    const hit = eraseHit(end)
    if (hit) stroke(hit.path, '#D52D38', 2.5)
    return
  }
  const start = world(drag.pixel)
  const x = Math.min(start[0], end[0]), y = Math.min(start[1], end[1])
  const xx = Math.max(start[0], end[0]), yy = Math.max(start[1], end[1])
  const within = ([a, b]) => a >= x - 1e-6 && a <= xx + 1e-6 && b >= y - 1e-6 && b <= yy + 1e-6
  if (props.layers.source) for (const { bounds: [a, b, c, d], path, tip } of sourceHits) {
    if ((within([a, b]) && within([c, d])) || (tip && within(tip))) stroke(path, '#D52D38', 2.5)
  }
  for (const area of shapes.publicAreas || []) {
    if (polygonsOf(area.geometry).every(polygon => polygon[0].every(within))) stroke(area.path, '#D52D38', 2.5)
  }
  if (props.layers.rooms || props.layers.beds) for (const room of roomPaths) {
    if (room.envelope.coordinates[0].every(within)) stroke(room.envelopePath, '#D52D38', 2.5)
  }
  for (const marker of shapes.exits || []) if (within(marker.point)) {
    const path = new Path2D()
    path.arc(...marker.point, 7 / camera.value.scale, 0, 2 * Math.PI)
    stroke(path, '#D52D38', 2.5)
  }
}

function complete() {
  if (points.value.length < 3) return
  emit('boundary', points.value.map((p) => [...p]))
  points.value = []
  paint()
}

function keyboard(event) {
  if (event.key === 'Escape') emit('cancel-drawing')
  if (event.key === 'Enter' && props.drawing) complete()
  if (event.key === '+' || event.key === '=') zoom(1.2)
  if (event.key === '-') zoom(1 / 1.2)
  if (event.key.toLowerCase() === 'f') fit()
}

function paint() {
  cancelAnimationFrame(frame)
  frame = requestAnimationFrame(render)
}

function render() {
  const element = canvas.value
  if (!element) return
  const { width, height } = viewport.value
  const ratio = window.devicePixelRatio || 1
  if (element.width !== Math.round(width * ratio) || element.height !== Math.round(height * ratio)) {
    element.width = Math.round(width * ratio)
    element.height = Math.round(height * ratio)
  }
  const ctx = element.getContext('2d')
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
  ctx.clearRect(0, 0, width, height)
  const { scale, x, y } = camera.value
  const candidates = [.1, .2, .5, 1, 2, 5, 10, 20, 50, 100]
  const step = candidates.find((value) => value * scale >= 24) || 100
  ctx.strokeStyle = '#E4E8EE'; ctx.lineWidth = .6
  ctx.beginPath()
  for (let px = ((x % (step * scale)) + step * scale) % (step * scale); px < width; px += step * scale) { ctx.moveTo(px, 0); ctx.lineTo(px, height) }
  for (let py = ((y % (step * scale)) + step * scale) % (step * scale); py < height; py += step * scale) { ctx.moveTo(0, py); ctx.lineTo(width, py) }
  ctx.stroke()
  ctx.setTransform(ratio * scale, 0, 0, -ratio * scale, ratio * x, ratio * y)
  const stroke = (path, color, pixels = .8) => { ctx.strokeStyle = color; ctx.lineWidth = pixels / scale; ctx.stroke(path) }
  const fill = (path, color) => { ctx.fillStyle = color; ctx.fill(path, 'evenodd') }
  if (props.scene?.floor) fill(shapes.boundary, '#FFFFFF')
  if (props.layers.source) sourcePaths.forEach((path) => stroke(path, '#9AA6B0', .65))
  if (props.scene?.floor) {
    fill(shapes.fixed, '#C8D0D5'); fill(shapes.columns, '#61717A'); fill(shapes.reserved, '#D7DFE4')
    stroke(shapes.boundary, '#697984', 1.2)
  }
  for (const area of shapes.publicAreas || []) {
    fill(area.path, areaTools.find((item) => item.key === area.kind)?.fill || '#DFE8F3')
    stroke(area.path, area.kind === 'forbidden' ? '#D47575' : '#92A0AF', 1)
    ctx.save(); ctx.translate(...(area.label_point || centroid(area.geometry))); ctx.scale(1, -1)
    ctx.font = `${Math.max(9, Math.min(13, scale * .4)) / scale}px -apple-system, "PingFang SC", sans-serif`
    ctx.fillStyle = '#657887'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText(area.name, 0, 0); ctx.restore()
  }
  if (props.layers.corridor && props.result) { fill(shapes.corridor, '#E6EDF7'); stroke(shapes.corridor, '#A3B7D2', .7) }
  for (const room of roomPaths) {
    if (props.layers.rooms) {
      fill(room.envelopePath, '#B0BDB6'); fill(room.netPath, roomColors[room.count ?? room.beds.length] || '#E5EFE9'); fill(room.doorPath, '#F4F8FC')
      stroke(room.envelopePath, '#7B9584', .65)
    }
    if (props.layers.beds) for (const bed of room.bedPaths) {
      fill(bed.frame, '#FCFDFE'); stroke(bed.frame, '#526E82', 1)
      fill(bed.cover, '#EDF2F6'); stroke(bed.cover, '#93A6B4', .6)
      fill(bed.pillow, '#FFFDF8'); stroke(bed.pillow, '#71899C', .8)
      bed.folds.forEach((fold) => stroke(fold, '#8B9FAE', .65))
    }
    if (props.layers.rooms && scale >= 8) {
      ctx.save(); ctx.translate(...room.center); ctx.scale(1, -1)
      ctx.fillStyle = '#5C7365'; ctx.font = `${Math.min(11, Math.max(6, scale * .28)) / scale}px -apple-system, "PingFang SC", sans-serif`
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText(room.id, 0, 0)
      ctx.restore()
    }
  }
  if (props.layers.remaining) for (const region of props.regions || []) {
    const path = pathFor(region.geometry)
    fill(path, '#EFA44F33'); stroke(path, '#D99B4E', 1)
  }
  if (props.layers.demolition) for (const scope of shapes.demolition || []) {
    ctx.setLineDash([5 / scale, 3 / scale]); stroke(scope.path, '#DA5E59', 1.6); ctx.setLineDash([])
    const label = centroid(scope.mask.type === 'MultiPolygon' ? { coordinates: scope.mask.coordinates[0] } : scope.mask)
    ctx.save(); ctx.translate(...label); ctx.scale(1, -1); ctx.font = `${12 / scale}px -apple-system, sans-serif`
    ctx.fillStyle = '#C74545'; ctx.textAlign = 'center'; ctx.fillText(scope.id, 0, -8 / scale); ctx.restore()
  }
  const exitSymbol = (point, label, pending = false) => {
    ctx.save(); ctx.translate(...point); ctx.scale(1, -1)
    ctx.beginPath(); ctx.arc(0, 0, 5.5 / scale, 0, Math.PI * 2)
    ctx.fillStyle = '#FFFFFF'; ctx.fill(); ctx.strokeStyle = '#16856A'; ctx.lineWidth = 1.8 / scale
    if (pending) ctx.setLineDash([3 / scale, 2 / scale])
    ctx.stroke(); ctx.setLineDash([])
    ctx.font = `${12 / scale}px -apple-system, "PingFang SC", sans-serif`; ctx.fillStyle = '#13765F'
    ctx.textAlign = 'left'; ctx.textBaseline = 'bottom'; ctx.fillText(label, 8 / scale, -5 / scale); ctx.restore()
  }
  for (const marker of shapes.exits || []) exitSymbol(marker.point, marker.id)
  if (pendingExit.value && !pendingExit.value.existing) exitSymbol([pendingExit.value.point.x, pendingExit.value.point.y], '待确认出口', true)
  if (pendingDemolition.value?.preview) {
    stroke(pendingDemolition.value.path, '#D52D38', 3)
  } else if (pendingDemolition.value) {
    const [start, , end] = pendingDemolition.value.polygon
    ctx.setLineDash([5 / scale, 3 / scale]); ctx.strokeStyle = '#CF5B55'; ctx.lineWidth = 1.5 / scale
    ctx.strokeRect(start.x, start.y, end.x - start.x, end.y - start.y); ctx.setLineDash([])
  }
  if (props.drawing && points.value.length) {
    ctx.beginPath(); ctx.moveTo(...points.value[0]); points.value.slice(1).forEach((p) => ctx.lineTo(...p))
    if (pointer.value) ctx.lineTo(...pointer.value)
    ctx.strokeStyle = '#326BE9'; ctx.lineWidth = 2 / scale; ctx.stroke()
    for (const point of points.value) { ctx.beginPath(); ctx.arc(...point, 3 / scale, 0, Math.PI * 2); ctx.fillStyle = '#326BE9'; ctx.fill() }
  }
  for (const mark of shapes.marks || []) {
    const selected = mark.id === props.markId
    const [a, b, c, d] = mark.bounds
    const color = selected ? '#6C37CB' : '#906BC6'
    ctx.save()
    fill(mark.path, selected ? '#9154EA70' : '#9868E83D')
    stroke(mark.path, color, selected ? 1.4 : .8)
    ctx.lineWidth = (selected ? 2 : 1.2) / scale
    ctx.strokeStyle = color
    ctx.setLineDash([5 / scale, 3 / scale])
    ctx.strokeRect(a, b, c - a, d - b)
    ctx.translate(a, d); ctx.scale(1 / scale, -1 / scale)
    ctx.beginPath(); ctx.arc(0, 0, 10, 0, Math.PI * 2)
    ctx.fillStyle = color; ctx.fill()
    ctx.fillStyle = '#FFF'; ctx.font = 'bold 11px sans-serif'
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle'
    ctx.fillText(String(mark.number), 0, .5, 17)
    ctx.restore()
  }
  if (props.tool === 'erase' && !props.drawing) highlightErase(stroke)
  if (drag && pointer.value && !props.drawing && !['pan', 'exit'].includes(props.tool)) {
    const [x, y, xx, yy] = dragBounds(world(drag.pixel), pointer.value)
    const w = xx - x, h = yy - y
    const red = ['erase', 'demolish', 'forbidden'].includes(props.tool)
    ctx.fillStyle = red ? '#DD655933' : props.tool === 'lobby' || props.tool === 'reception' ? '#CDBA9244' : '#8EABD844'
    ctx.strokeStyle = red ? '#CC6A60' : '#6D92CE'; ctx.lineWidth = 1.4 / scale
    if (props.tool === 'waste') { ctx.strokeStyle = '#6C37CB'; ctx.fillStyle = '#9154EA25' }
    ctx.save()
    if (props.tool === 'forbidden') {
      ctx.clip(shapes.unmarked, 'evenodd')
      ctx.fillStyle = '#E4636380'
    }
    ctx.fillRect(x, y, w, h)
    ctx.restore()
    ctx.setLineDash([5 / scale, 3 / scale]); ctx.strokeRect(x, y, w, h); ctx.setLineDash([])
  }
}

watch(() => [props.scene, props.result], async ([scene], [previous]) => {
  await nextTick(); compile()
  if (scene?.project_id !== previous?.project_id || JSON.stringify(scene?.bounds) !== JSON.stringify(previous?.bounds)) fit()
})
watch(() => [props.layers, props.regions], paint, { deep: true })
watch(() => props.markId, paint)
watch(() => props.drawing, () => { points.value = []; paint() })
watch([() => props.scene?.project_id, () => props.scene?.revision_id, () => props.result?.result_id, () => props.tool], () => {
  drag = null
  pointer.value = null
  cancelDemolition()
})
watch([demolitionPreview, pendingDemolition], drawDemolitionPreview, { flush: 'post' })
watch(() => [props.scene?.project_id, props.scene?.revision_id], cancelExit)
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    const previous = viewport.value
    viewport.value = { width: entry.contentRect.width, height: entry.contentRect.height }
    if (previous.width <= 1 || Math.abs(camera.value.scale / camera.value.fitted - 1) < .001) fit()
    else { camera.value.x += (viewport.value.width - previous.width) / 2; camera.value.y += (viewport.value.height - previous.height) / 2; paint() }
  })
  observer.observe(container.value)
  toolbarObserver = new ResizeObserver(([entry]) => {
    toolbarHeight.value = entry.contentRect.height
    if (Math.abs(camera.value.scale / camera.value.fitted - 1) < .001) fit()
  })
  toolbarObserver.observe(topbar.value)
  compile(); fit()
})
onBeforeUnmount(() => { pendingDemolition.value = null; observer?.disconnect(); toolbarObserver?.disconnect(); cancelAnimationFrame(frame) })
defineExpose({ fit, zoom })
</script>

<template>
  <section class="cad-surface" ref="container" aria-label="CAD 平面图画布" :style="{ '--cad-toolbar-height': `${toolbarHeight}px` }">
    <div class="cad-topbar" ref="topbar">
    <div class="canvas-edit-tools" role="toolbar" aria-label="基础绘图工具">
      <a-button size="small" :type="tool === 'pan' && !drawing ? 'primary' : 'text'" @click="emit('tool', 'pan')" title="拖动平移"><DragOutlined /><span>平移</span></a-button>
      <a-button size="small" :type="tool === 'waste' ? 'primary' : 'text'" :disabled="!result || !editable || busy" @click="emit('tool', 'waste')" :title="result ? '框选本方案中想进一步利用的空间' : '排房后可标记浪费的空间'"><ScanOutlined /><span>标记浪费</span></a-button>
      <a-button size="small" :type="tool === 'erase' ? 'primary' : 'text'" :disabled="!editable || busy" @click="emit('tool', 'erase')" title="点选或框选完整对象，可清理门窗残线，房间按整间抹除"><ClearOutlined /><span>抹除</span></a-button>
      <a-button v-for="item in areaTools" :key="item.key" size="small" :type="tool === item.key ? 'primary' : 'text'" :disabled="!editable || busy" @click="emit('tool', item.key)"><component :is="item.icon" /><span>{{ item.label }}</span></a-button>
      <a-button size="small" :type="tool === 'demolish' ? 'primary' : 'text'" :disabled="!editable || busy" @click="emit('tool', 'demolish')"><ScissorOutlined /><span>拆隔墙</span></a-button>
      <a-button size="small" :type="tool === 'exit' ? 'primary' : 'text'" :disabled="!editable || busy" @click="emit('tool', 'exit')" title="点击实际安全出口净开口，需人工确认"><EnvironmentOutlined /><span>标出口</span></a-button>
      <span class="tool-divider"></span>
      <a-button v-if="tool === 'waste'" size="small" type="text" :disabled="!markId || busy" @click="emit('mark', { remove: markId })" title="移除选中的浪费标记" aria-label="移除选中的浪费标记"><CloseOutlined /></a-button>
      <a-button v-else size="small" type="text" :disabled="!canUndo || busy" @click="emit('edit', { action: 'undo' })" aria-label="撤销编辑"><UndoOutlined /></a-button>
    </div>
    <div class="canvas-tools">
      <a-button size="small" @click="fit" aria-label="适应画布"><AimOutlined />适应画布</a-button>
      <span class="tool-divider"></span>
      <a-button type="text" size="small" aria-label="缩小" @click="zoom(1 / 1.2)"><MinusOutlined /></a-button>
      <span class="zoom-label">{{ zoomPercent }}%</span>
      <a-button type="text" size="small" aria-label="放大" @click="zoom(1.2)"><PlusOutlined /></a-button>
    </div>
    </div>
    <div class="canvas-mode-hint" v-if="tool !== 'pan'">{{ modeHint }}<span>Esc 退出</span></div>
    <div v-if="drawing" class="drawing-tools">
      <span>逐点标出边界 · {{ points.length }} 个点</span>
      <a-button type="primary" size="small" :disabled="points.length < 3" @click="complete"><CheckOutlined />完成</a-button>
      <a-button type="text" size="small" @click="emit('cancel-drawing')" aria-label="取消画边界"><CloseOutlined /></a-button>
    </div>
    <canvas ref="canvas" class="cad-canvas" :class="{ drawing: drawing || tool !== 'pan' }" tabindex="0" aria-label="拖动画布平移，滚轮缩放，F键适应画布"
      @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="drag = null; paint()" @pointerleave="pointer = null; paint()"
      @wheel.prevent="zoom(Math.exp(-$event.deltaY * .0015), local($event))" @keydown="keyboard" />
    <div v-if="loading" class="canvas-loading"><a-spin /><span>读取真实图纸…</span></div>
    <div v-else-if="!scene" class="canvas-empty"><AimOutlined /><strong>导入 DXF，开始布局</strong><span>确认可排范围后生成房间与床位</span></div>
    <div class="canvas-coordinate" v-if="scene"><span>米 · Y 向上</span><span v-if="pointer">X {{ pointer[0].toFixed(2) }}　Y {{ pointer[1].toFixed(2) }}</span></div>
    <div class="canvas-scale" v-if="scene"><span :style="{ width: `${Math.max(20, camera.scale * (camera.scale < 25 ? 5 : 1))}px` }"></span>{{ camera.scale < 25 ? 5 : 1 }} m</div>
    <a-modal :open="Boolean(pendingDemolition?.preview)" title="确认隔墙拆改范围" ok-text="确认拆改" cancel-text="取消" :ok-button-props="{ disabled: !demolitionConfirmed || busy, danger: true }" @ok="confirmDemolition" @cancel="cancelDemolition">
      <canvas ref="demolitionPreview" class="demolition-preview" width="944" height="408" aria-label="红色为本次选中的墙线"></canvas>
      <p v-if="pendingDemolition?.preview" class="muted-copy">只拆改标红的 {{ pendingDemolition.preview.lines.length }} 段墙线，已跳过边界和保护区域。原图保留，操作可撤销。</p>
      <div class="demolition-confirmation"><a-checkbox v-model:checked="demolitionConfirmed">我已确认所选墙为允许拆改的非承重隔墙</a-checkbox></div>
    </a-modal>
    <a-modal :open="Boolean(pendingExit)" :title="pendingExit?.existing ? `${pendingExit.existing.id} 安全出口标记` : '确认安全出口位置'" :footer="null" @cancel="cancelExit">
      <p class="muted-copy">请依据现场或已核实图纸标注。出口位置会参与通路验收，完整疏散条件仍需核验。</p>
      <p v-if="pendingExit" class="exit-coordinate-preview">X {{ pendingExit.point.x.toFixed(3) }} m　Y {{ pendingExit.point.y.toFixed(3) }} m</p>
      <div v-if="!pendingExit?.existing" class="demolition-confirmation"><a-checkbox v-model:checked="exitConfirmed">我已依据现场或已核实图纸确认此处为实际安全出口</a-checkbox></div>
      <p v-else class="field-note">调整位置可先移除再标注。移除后重新验收已有方案，操作可撤销。</p>
      <div class="exit-dialog-actions"><a-button @click="cancelExit">取消</a-button><a-button v-if="pendingExit?.existing" danger :disabled="busy" @click="saveExit(true)">移除标记</a-button><a-button v-else type="primary" :disabled="!exitConfirmed || busy" @click="saveExit()">保存出口</a-button></div>
    </a-modal>
  </section>
</template>

<style scoped>
.demolition-preview { display: block; width: 100%; height: auto; margin: 12px 0; background: #F1F4F8; border: 1px solid #DFE5EB; border-radius: 6px; }
</style>
