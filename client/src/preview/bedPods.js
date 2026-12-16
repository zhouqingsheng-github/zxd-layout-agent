import {
  DoubleSide, Group, InstancedMesh, Mesh, MeshBasicMaterial, MeshStandardMaterial,
  Object3D, PlaneGeometry,
} from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { podSigns, podVeneer } from './materials'

const normals = { N: [0, 1], S: [0, -1], E: [1, 0], W: [-1, 0] }
const singleHeight = 2.05
const thickness = .035

// 以开口为正面，局部 X 沿舱口向右，Z 指向过道。床位原矩形是外包尺寸。
function podFrame(bed) {
  const { pod, width, depth, cx, cy } = bed
  const [nx, ny] = normals[pod.side]
  const [[ax, ay], [bx, by]] = pod.opening
  const w = nx ? depth : width, d = nx ? width : depth
  const entry = -ny * ((ax + bx) / 2 - cx) + nx * ((ay + by) / 2 - cy)
  const widthAtEntry = Math.hypot(bx - ax, by - ay)
  const ladder = pod.ladder_width || 0
  const center = entry + ladder / 2, span = widthAtEntry - ladder
  const base = pod.loft ? pod.elevation : pod.level === 2 ? 1.31 : 0
  const height = pod.loft ? 2.74 : pod.stacked ? 1.31 + pod.elevation : singleHeight
  const sill = pod.stacked || pod.loft ? .25 + pod.elevation : .33
  const angle = Math.atan2(nx, -ny)
  const world = (x, y, z) => [cx - ny * x + nx * z, y, -cy - nx * x - ny * z]
  return { pod, w, d, center, span, angle, nx, ny, world, base, height, sill, soffit: height - .21,
    ladder, entry, widthAtEntry, closed: false, progress: 0 }
}

function enclosure(frame, box, sides, interior, scene, wood) {
  const { w, d, span, center, angle, world, base, height, soffit, ladder, entry, widthAtEntry } = frame
  const panelHeight = height - base, mid = (height + base) / 2
  const shell = base ? interior : sides
  const front = d / 2
  function board(parent, x, y, z, width, h, depth, color = null, lit = false) {
    if (width <= .0001) return
    box(parent, color || '#ffffff', ...world(x, y, z), width, h, depth, angle, 0, lit, color ? null : wood)
  }
  const t = thickness
  // 两侧和背板落在床位以内；即使两床紧贴也不向过道加宽。
  for (const side of [-1, 1]) {
    board(shell, side * (w - t) / 2, mid, -t / 2, t, panelHeight, d - t)
    const jamb = (w - widthAtEntry) / 2 - side * entry
    board(shell, side * (w - jamb) / 2, mid, front - t / 2, jamb, panelHeight, t)
    board(shell, entry + side * (widthAtEntry / 2 + .008), mid, front - .012,
      .016, panelHeight - .01, .022, '#67482f')
    board(interior, side * (w / 2 - t - .008), soffit - .1, 0, .014, .018, d - .19, '#ffde9d', true)
  }
  board(shell, 0, mid, -front + t / 2, w - 2 * t, panelHeight, t)
  if (ladder) {
    // 梯位背面封板，关闭其中一层床帘后不会从梯档之间看到铺位。
    board(interior, center - (span + ladder) / 2, mid, front - .054, ladder, panelHeight, .016)
  }
  if (frame.pod.loft) {
    // 上层保留独立床帘与床号，下层前方敞开，梯子和立柱均落在本床投影内。
    for (const side of [-1, 1]) {
      board(sides, side * (w - t) / 2, base / 2, -.018, t, base, d - .036)
      board(sides, side * (w - t) / 2, base / 2, front - .018, t, base, .036, '#815936')
    }
    board(sides, 0, base / 2, -front + t / 2, w - 2 * t, base, t, '#78908b')
    board(interior, 0, base + .035, -.038, w - .07, .07, d - .092)
    board(interior, 0, base - .015, 0, Math.min(w * .7, .68), .022, .064, '#fff1c5', true)
    board(interior, 0, base + .13, front - .065, w - .07, .255, .046)
    board(interior, 0, base + .255, front - .066, w - .07, .036, .055, '#714c32')
    const rail = center - span / 2 - ladder / 2
    for (const k of [-1, 1]) board(interior, rail + k * (ladder - .027) / 2, 1, front - .019,
      .027, 2, .037, '#31434a')
    for (let i = 0; i < 7; i++) board(interior, rail, .205 + i * .24, front - .036,
      ladder - .04, .038, .068, '#bb8a52')
  } else if (!base) {
    const lip = frame.sill - .025
    board(scene, 0, lip / 2, front - .034, w - .04, lip, .064)
    board(scene, 0, .057, front - .017, w - .06, .09, .02, '#553e2d')
    board(scene, 0, lip, front - .04, w - .04, .044, .075, '#946540')
    if (ladder) {
      const rail = center - span / 2 - ladder / 2
      for (const k of [-1, 1]) board(interior, rail + k * (ladder - .026) / 2, .865, front - .016,
        .026, 1.73, .03, '#31434a')
      for (let i = 0; i < 5; i++) board(interior, rail, .23 + i * .25, front - .023,
        ladder - .04, .032, .045, '#bb8a52')
    }
  }
  // 鸟瞰不遮挡床铺，漫游时显示整块顶板、床号门楣和帘轨。
  board(interior, 0, height - .03, 0, w - 2 * t, .06, d - .07)
  board(interior, entry, (height + soffit) / 2, front - .034, widthAtEntry, height - soffit, .062)
  board(interior, center, soffit, front - .042, span, .024, .06, '#69492e')
  board(interior, center, soffit - .014, front - .047, span - .01, .012, .018, '#ffe0a6', true)
  board(interior, 0, height - .065, -.06, Math.min(w * .52, .64), .01, .075, '#ffebc5', true)
}

function addSigns(frames, interior) {
  const cols = Math.ceil(Math.sqrt(frames.length))
  const rows = Math.ceil(frames.length / cols)
  const plates = frames.map(({ world, center, d, angle, height, soffit }, i) => {
    const plate = new PlaneGeometry(.37, .154)
    const uv = plate.attributes.uv
    for (let k = 0; k < uv.count; k++) {
      uv.setXY(k, (i % cols + uv.getX(k)) / cols, 1 - (Math.floor(i / cols) + 1 - uv.getY(k)) / rows)
    }
    plate.rotateY(angle)
    plate.translate(...world(center, (height + soffit) / 2, d / 2 - .001))
    return plate
  })
  interior.add(new Mesh(mergeGeometries(plates), new MeshBasicMaterial({ map: podSigns(frames, cols) })))
  plates.forEach(p => p.dispose())
}

function curtains(frames, interior) {
  // 共用一张有褶皱的布料网格，左右帘沿各自的轨道伸缩。
  const cloth = new PlaneGeometry(1, 1, 48, 4)
  const vertex = cloth.attributes.position
  for (let i = 0; i < vertex.count; i++) {
    const u = vertex.getX(i) + .5, v = vertex.getY(i) + .5
    const wave = Math.cos(u * Math.PI * 12)
    vertex.setZ(i, (.014 + .006 * (1 - v)) * wave)
    vertex.setY(i, vertex.getY(i) + .005 * (1 - v) * wave)
  }
  cloth.computeVertexNormals()
  const material = new MeshStandardMaterial({ color: '#276466', roughness: .94, side: DoubleSide })
  const mesh = new InstancedMesh(cloth, material, frames.length * 2)
  const transform = new Object3D()
  function update(frame) {
    const { center, span, world, d, angle, progress, index, sill, soffit } = frame
    const width = span * (.135 + .365 * progress)
    for (let i = 0; i < 2; i++) {
      const x = center + (i ? 1 : -1) * (span - width) / 2
      transform.position.set(...world(x, (soffit + sill) / 2, d / 2 - .046))
      transform.rotation.y = angle
      transform.scale.set(width, soffit - sill - .038, 1)
      transform.updateMatrix()
      mesh.setMatrixAt(index * 2 + i, transform.matrix)
    }
    mesh.instanceMatrix.needsUpdate = true
  }
  frames.forEach(update)
  interior.add(mesh)
  return update
}

export function createBedPods(plan, scene, interior, box) {
  const sides = new Group()
  scene.add(sides)
  const frames = new Map()
  const wood = podVeneer()
  for (const room of plan.rooms) for (const bed of room.beds) {
    if (!bed.pod) continue
    const frame = podFrame(bed)
    frame.index = frames.size
    frames.set(bed, frame)
    enclosure(frame, box, sides, interior, scene, wood)
  }
  if (!frames.size) { wood.dispose(); return null }
  const all = [...frames.values()]
  addSigns(all, interior)
  const update = curtains(all, interior)
  const moving = new Set()
  function pick(room, ray) {
    if (!room) return null
    let best = null, nearest = Infinity
    for (const bed of room.beds) {
      const frame = frames.get(bed)
      if (!frame) continue
      const { nx, ny, center, span, d, height, sill } = frame
      const dot = ray.direction.x * nx - ray.direction.z * ny
      if (dot >= -1e-6) continue
      const x = ray.origin.x - bed.cx, z = ray.origin.z + bed.cy
      const t = (d / 2 - x * nx + z * ny) / dot
      if (t <= 0 || t >= nearest) continue
      const h = ray.origin.y + ray.direction.y * t
      const across = -ny * (x + ray.direction.x * t) - nx * (z + ray.direction.z * t)
      if (h > sill && h < height && Math.abs(across - center) <= span / 2) {
        best = frame
        nearest = t
      }
    }
    return best
  }
  return {
    pick,
    setWalk(walking) { sides.scale.y = walking ? 1 : .95 / singleHeight },
    toggle(frame) {
      frame.closed = !frame.closed
      frame.from = frame.progress
      frame.start = performance.now()
      moving.add(frame)
    },
    animate(now) {
      for (const frame of moving) {
        const t = Math.max(0, Math.min(1, (now - frame.start) / 320))
        frame.progress = frame.from + (Number(frame.closed) - frame.from) * t * t * (3 - 2 * t)
        update(frame)
        if (t >= 1) moving.delete(frame)
      }
      return moving.size > 0
    },
  }
}
