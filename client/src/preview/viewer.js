import {
  MathUtils, PCFSoftShadowMap, PerspectiveCamera, Plane, Raycaster, Vector3, WebGLRenderer,
} from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { createFloorPlan } from './floorPlan'
import { createHotelScene, eyeHeight } from './hotelScene'
import { createMiniMap } from './miniMap'

const directions = new Set(['KeyW', 'KeyS', 'KeyA', 'KeyD', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'])

export function createViewer(canvas, map, floor, layout, hooks) {
  const plan = createFloorPlan(floor, layout)
  const { cx, cy, width, depth } = plan.box
  const span = Math.hypot(width, depth)
  const context = canvas.getContext('webgl2', { antialias: true, alpha: false })
  if (!context) throw new Error('当前环境无法启动 WebGL 2，请检查图形加速设置或返回 2D 平面。')
  const model = createHotelScene(plan)
  const renderer = new WebGLRenderer({ canvas, context, antialias: true })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75))
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = PCFSoftShadowMap
  renderer.shadowMap.autoUpdate = false
  const orbit = new PerspectiveCamera(36, 1, .05, span * 12 + 100)
  const eyes = new PerspectiveCamera(74, 1, .035, span + 20)
  const controls = new OrbitControls(orbit, canvas)
  controls.minPolarAngle = .02
  controls.maxPolarAngle = 1.34
  controls.minDistance = 6
  controls.screenSpacePanning = false
  controls.zoomToCursor = true
  const miniMap = createMiniMap(map, plan, enter)
  const keys = new Set()
  const position = { x: 0, y: 0, yaw: 0, pitch: 0 }
  const events = new AbortController()
  const listen = (target, name, fn) => target.addEventListener(name, fn, { signal: events.signal })
  const defaultRoom = plan.rooms.find(room => room.entry && room.beds.length === 2 &&
    room.beds.every(bed => bed.onWall && Math.sin(bed.angle) * room.nx + Math.cos(bed.angle) * room.ny > .99))
    || plan.rooms.find(room => room.entry) || plan.places[0]
  let walking = false, hasPosition = false, fitted = true, drag = null, frame = 0, last = 0

  function renderSoon() {
    if (!frame) frame = requestAnimationFrame(render)
  }
  function held(...codes) { return Number(codes.some(code => keys.has(code))) }
  function updateLocation() {
    const room = plan.destinationAt(position.x, position.y)
    model.illuminate(room, position)
    miniMap.draw(position, room)
    hooks.location(room?.id || '', room ? room.name || '' : plan.areaAt(position.x, position.y))
  }
  function render(now) {
    frame = 0
    if (walking) {
      const dt = last ? Math.min(.08, (now - last) / 1000) : 0
      last = now
      const forward = held('KeyW', 'ArrowUp') - held('KeyS', 'ArrowDown')
      const right = held('KeyD') - held('KeyA')
      position.yaw += (held('ArrowRight') - held('ArrowLeft')) * dt * 1.75
      const speed = dt * 1.65 / Math.max(1, Math.hypot(forward, right))
      const s = Math.sin(position.yaw), c = Math.cos(position.yaw)
      if (keys.size) hooks.hover(null)
      if (forward || right) plan.move(position, (forward * s + right * c) * speed, (forward * c - right * s) * speed)
      eyes.position.set(position.x, eyeHeight, -position.y)
      eyes.rotation.set(position.pitch, -position.yaw, 0, 'YXZ')
      updateLocation()
      if (keys.size) renderSoon()
    } else {
      // 远景提高深度精度，避免走廊与底板相距几毫米时出现条纹。
      orbit.near = Math.max(.08, controls.getDistance() * .012)
      orbit.updateProjectionMatrix()
    }
    if (model.pods?.animate(now)) renderSoon()
    renderer.render(model.scene, walking ? eyes : orbit)
  }
  function fit() {
    controls.target.set(cx, .34, -cy + depth * .065)
    // 将外框各顶点投影到相机坐标，按当前窗口比例留出边距。
    const direction = new Vector3(.34, 1.42, 1).normalize()
    const right = new Vector3().crossVectors(orbit.up, direction).normalize()
    const up = new Vector3().crossVectors(direction, right)
    const tan = Math.tan(MathUtils.degToRad(orbit.fov / 2))
    let distance = 6
    for (const [ring] of plan.boundary) for (const [x, y] of ring) {
      for (const h of [-.25, 1.2]) {
        const point = new Vector3(x, h, -y).sub(controls.target)
        const halfHeight = Math.max(Math.abs(point.dot(right)) / orbit.aspect, Math.abs(point.dot(up)))
        distance = Math.max(distance, point.dot(direction) + halfHeight * 1.1 / tan)
      }
    }
    controls.maxDistance = distance * 3
    orbit.far = distance * 5 + span
    orbit.updateProjectionMatrix()
    orbit.position.copy(controls.target).addScaledVector(direction, distance)
    controls.update()
    fitted = true
    renderSoon()
  }
  function eyeLens() {
    eyes.fov = MathUtils.clamp(86 - 12 * eyes.aspect, 63, 82) + (position.extraFov || 0)
    eyes.updateProjectionMatrix()
  }
  function resize() {
    const w = canvas.clientWidth, h = canvas.clientHeight
    if (!w || !h) return
    renderer.setSize(w, h, false)
    orbit.aspect = eyes.aspect = w / h
    orbit.updateProjectionMatrix()
    eyeLens()
    if (fitted) fit()
    renderSoon()
  }
  function stop() {
    keys.clear()
    last = 0
    drag = null
  }
  function mode(walk) {
    if (walk && !hasPosition) return enter(defaultRoom)
    stop()
    if (walking !== walk || !hasPosition) renderer.shadowMap.needsUpdate = true
    walking = walk
    controls.enabled = !walk
    model.setWalk(walk)
    if (walk) updateLocation()
    hooks.mode(walk)
    hooks.hover(null)
    canvas.focus({ preventScroll: true })
    renderSoon()
  }
  function enter(room) {
    if (!room?.entry) return false
    const loft = room.beds?.some(b => b.pod?.loft)
    const extraFov = room.kiosk || room.loft || loft ? 18 : room.kind || room.top ? 12 : 0
    Object.assign(position, { extraFov, pitch: loft ? -.08 : room.beds?.some(bed => bed.pod) ? -.17 : -.26 }, room.entry)
    eyeLens()
    hasPosition = true
    mode(true)
    return true
  }
  function reset() {
    if (!walking) fit()
    else enter(plan.destinationAt(position.x, position.y) || defaultRoom)
    canvas.focus({ preventScroll: true })
  }

  const ray = new Raycaster(), plane = new Plane(new Vector3(0, 1, 0), -.45), hit = new Vector3()
  function pick(event, area = canvas.getBoundingClientRect()) {
    ray.setFromCamera({ x: (event.clientX - area.left) * 2 / area.width - 1,
      y: 1 - (event.clientY - area.top) * 2 / area.height }, walking ? eyes : orbit)
    if (walking) return model.pods?.pick(plan.roomAt(position.x, position.y), ray.ray)
    return ray.ray.intersectPlane(plane, hit) && plan.destinationAt(hit.x, -hit.z)
  }
  listen(canvas, 'pointerdown', event => {
    canvas.focus({ preventScroll: true })
    hooks.hover(null)
    if (event.button !== 0 || !event.isPrimary) { drag = null; return }
    if (walking) canvas.setPointerCapture(event.pointerId)
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, distance: 0 }
  })
  listen(canvas, 'pointermove', event => {
    if (!drag) {
      if (!event.buttons && event.pointerType === 'mouse') {
        const area = canvas.getBoundingClientRect()
        const target = pick(event, area)
        hooks.hover(target?.entry || target?.pod ? {
          label: walking ? `${target.pod.id} · ${target.closed ? '拉开' : '拉上'}床帘` : target.name || `${target.id} · ${target.beds.length} 床`,
          x: MathUtils.clamp(event.clientX - area.left, 84, area.width - 84),
          y: Math.max(48, event.clientY - area.top),
        } : null)
      }
      return
    }
    if (event.pointerId !== drag.id) return
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y
    drag.distance += Math.hypot(dx, dy)
    drag.x = event.clientX
    drag.y = event.clientY
    if (walking) {
      position.yaw += dx * .005
      position.pitch = MathUtils.clamp(position.pitch - dy * .005, -1.45, 1.45)
      renderSoon()
    }
  })
  listen(canvas, 'pointerup', event => {
    if (drag?.id !== event.pointerId) return
    if (drag.distance <= 4) {
      const target = pick(event)
      if (!walking) enter(target)
      else if (target) {
        model.pods.toggle(target)
        renderSoon()
      }
    }
    drag = null
  })
  listen(canvas, 'pointercancel', stop)
  listen(canvas, 'pointerleave', () => hooks.hover(null))
  function press(code, down) {
    if (!walking) return
    if (down) {
      if (!keys.size) last = 0
      keys.add(code)
      renderSoon()
    } else keys.delete(code)
  }
  for (const type of ['keydown', 'keyup']) listen(canvas, type, event => {
    if (!walking || !directions.has(event.code) || event.altKey || event.ctrlKey || event.metaKey) return
    event.preventDefault()
    press(event.code, type === 'keydown')
  })
  listen(canvas, 'blur', stop)
  listen(window, 'blur', stop)
  listen(document, 'visibilitychange', stop)
  controls.addEventListener('change', () => { fitted = false; hooks.hover(null); renderSoon() })
  const observer = new ResizeObserver(resize)
  observer.observe(canvas)
  resize()
  mode(false)
  const desks = plan.rooms.flatMap(r => r.beds.map(b => b.desk).filter(Boolean))
  return {
    mode, reset, press, rooms: plan.destinations.map(room => ({
      value: room.id, label: room.name || `${room.id} · ${room.beds.length} 床`, disabled: !room.entry, hasPods: room.beds?.some(b => b.pod),
      desks: room.beds?.map(b => b.desk).filter(d => d?.entry),
    })),
    jump: id => enter(plan.destinations.find(room => room.id === id) || desks.find(desk => desk.id === id)),
    dispose() {
      stop()
      observer.disconnect()
      events.abort()
      controls.dispose()
      cancelAnimationFrame(frame)
      miniMap.dispose()
      model.dispose()
      renderer.dispose()
    },
  }
}
