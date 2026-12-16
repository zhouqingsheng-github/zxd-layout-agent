import {
  BackSide, BoxGeometry, Color, DirectionalLight, ExtrudeGeometry, Group, HemisphereLight,
  InstancedMesh, Mesh, MeshBasicMaterial, MeshStandardMaterial, Object3D, Path, PlaneGeometry,
  PointLight, Scene, ShadowMaterial, Shape, ShapeGeometry, Vector2,
} from 'three'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { carpet, headPanel, numberSigns, parquet, stoneTiles, wallFinish } from './materials'
import { createBedPods } from './bedPods'
import { addPublicFixtures } from './publicFixtures'
import { addDesks } from './desks'

export const wallHeight = 2.8
export const doorHeight = 2.1
export const eyeHeight = 1.6

function shapes(areas) {
  const points = ring => ring.map(([x, y]) => new Vector2(x, y))
  return areas.map(([outer, ...holes]) => {
    const shape = new Shape(points(outer))
    shape.holes = holes.map(ring => new Path(points(ring)))
    return shape
  })
}

function surface(parent, areas, material, height, thickness = 0) {
  if (!areas.length) return
  const contours = shapes(areas)
  const geometry = thickness
    ? new ExtrudeGeometry(contours, { depth: thickness, bevelEnabled: false })
    : new ShapeGeometry(contours)
  if (Array.isArray(material)) {
    const { position, uv } = geometry.attributes
    for (let i = 0; i < position.count; i++) uv.setY(i, position.getZ(i) / thickness)
  }
  geometry.rotateX(-Math.PI / 2)
  const mesh = new Mesh(geometry, material)
  mesh.position.y = height
  mesh.castShadow = thickness > 0
  mesh.receiveShadow = true
  parent.add(mesh)
  return mesh
}

// 相同的床品、门框等合批实例化，整层房间共享网格和材质。
function fixtures() {
  const batches = new Map()
  const transform = new Object3D()
  function box(parent, color, x, h, z, w, height, d, angle = 0, rounding = 0, lit = false, map = null) {
    const key = [parent.id, rounding, lit, map?.id].join('-')
    if (!batches.has(key)) batches.set(key, { parent, rounding, lit, map, items: [] })
    transform.position.set(x, h, z)
    transform.rotation.y = angle
    transform.scale.set(w, height, d)
    transform.updateMatrix()
    batches.get(key).items.push({ matrix: transform.matrix.clone(), color: new Color(color) })
  }
  function build() {
    for (const { parent, rounding, lit, map, items } of batches.values()) {
      const shape = rounding ? new RoundedBoxGeometry(1, 1, 1, rounding > .15 ? 2 : 1, rounding) : new BoxGeometry()
      const mesh = new InstancedMesh(shape, lit ? new MeshBasicMaterial({ map }) : new MeshStandardMaterial({ map }), items.length)
      items.forEach(({ matrix, color }, i) => {
        mesh.setMatrixAt(i, matrix)
        mesh.setColorAt(i, color)
      })
      mesh.castShadow = mesh.receiveShadow = !lit
      parent.add(mesh)
    }
    batches.clear()
  }
  return { box, build }
}

function makeBed(box, scene, bed, panels, index) {
  const w = Math.min(bed.width, bed.depth) - (bed.pod ? .105 : 0)
  const d = Math.max(bed.width, bed.depth) - (bed.pod ? .11 : 0)
  const angle = -bed.angle
  if (bed.onWall && !bed.pod) {
    const panel = new PlaneGeometry(.985 * w, wallHeight - 1.05)
    panel.rotateY(angle)
    const offset = d / 2 - .012
    panel.translate(bed.cx - Math.sin(angle) * offset, (wallHeight + 1.05) / 2, -bed.cy - Math.cos(angle) * offset)
    if (index % 2) {
      const uv = panel.attributes.uv
      for (let i = 0; i < uv.count; i++) uv.setX(i, 1 - uv.getX(i))
    }
    panels.push(panel)
  }
  function part(color, along, h, width, height, depth, rounding = 0, lit = false) {
    const scale = bed.pod?.stacked || bed.pod?.loft ? .76 : 1
    box(scene, color, bed.cx + Math.sin(angle) * along, (bed.pod?.elevation || 0) + h * scale,
      -bed.cy + Math.cos(angle) * along, width, height * scale, depth, angle, rounding, lit)
  }
  part('#533d30', 0, .115, w * .89, .21, d * .92)
  part('#936343', 0, .25, w * .99, .16, d * .99, .035)
  part('#986947', -.5 * d + .034, .6, w * .99, 1.18, .065)
  part('#527678', -.5 * d + .078, .85, w * .93, .54, .055, .075)
  part('#ffdc95', -.5 * d + .07, 1.155, w * .92, .014, .018, 0, true)
  part('#e0d9cc', .022, .41, w * .97, .22, d - .09, .065)
  part('#fffdf6', -.31 * d, .6, w * .73, .195, .21 * d, .25)
  part('#f9f6ef', .14 * d, .544, w * .986, .105, .694 * d, .065)
  part('#fffdf8', -.145 * d, .606, w * .978, .056, .117 * d, .07)
  part('#427276', .325 * d, .583, w * .993, .055, .172 * d, .025)
  for (const at of [.253, .395]) part('#dbc49e', at * d, .612, w * .97, .005, .012)
}

function addDoors(plan, walls, interior, box) {
  const signs = [], columns = Math.ceil(Math.sqrt(plan.rooms.length))
  for (const [i, room] of plan.rooms.entries()) {
    const { door, nx, ny } = room
    const w = nx ? door.depth : door.width, d = nx ? door.width : door.depth
    const angle = Math.atan2(-nx, ny)
    const x = door.cx, z = -door.cy
    for (const side of [-1, 1]) {
      const offset = side * (w + .042) / 2
      box(walls, '#835336', x + ny * offset, doorHeight / 2, z + nx * offset, .054, doorHeight, d + .04, angle)
    }
    box(interior, '#eadfcd', x, (doorHeight + wallHeight) / 2, z, w, wallHeight - doorHeight, d, angle)
    box(interior, '#805237', x, doorHeight + .028, z, w + .096, .058, d + .04, angle)
    const plate = new PlaneGeometry(.44, .165)
    const uv = plate.attributes.uv
    for (let j = 0; j < uv.count; j++) {
      uv.setXY(j, (i % columns + uv.getX(j)) / columns,
        1 - (Math.floor(i / columns) + 1 - uv.getY(j)) / Math.ceil(plan.rooms.length / columns))
    }
    plate.rotateY(angle)
    plate.translate(x - nx * (d / 2 + .005), doorHeight + .21, z + ny * (d / 2 + .005))
    signs.push(plate)
    const { cx, cy } = room.box
    box(interior, '#fffae6', cx, wallHeight - .018, -cy, .44, .03, .44, 0, 0, true)
    const lampX = x - nx * .52, lampZ = z + ny * .52
    if (plan.isCorridor(lampX, -lampZ)) {
      box(interior, '#7f7466', lampX, wallHeight - .01, lampZ, .18, .018, .18)
      box(interior, '#fff7dc', lampX, wallHeight - .021, lampZ, .145, .008, .145, 0, 0, true)
    }
  }
  if (signs.length) {
    interior.add(new Mesh(mergeGeometries(signs), new MeshBasicMaterial({ map: numberSigns(plan.rooms, columns) })))
    signs.forEach(geometry => geometry.dispose())
  }
}

export function createHotelScene(plan) {
  const scene = new Scene()
  scene.background = new Color('#e8edf1')
  const walls = new Group(), interior = new Group()
  scene.add(walls, interior)
  const solid = (color, map) => new MeshStandardMaterial({ color, map: map || null })
  const cap = solid('#766553'), finish = solid('#ffffff', wallFinish())
  surface(scene, plan.boundary, solid('#c4bdb2'), -.25, .25)
  surface(scene, plan.reserved, solid('#cfb28a'), .002)
  const tiled = plan.places.flatMap(place => place.envelope)
  if (tiled.length) surface(scene, tiled, solid('#ffffff', stoneTiles()), .008)
  surface(scene, plan.forbidden, solid('#b87562'), .004, .06)
  surface(scene, plan.corridor, solid('#ffffff', carpet()), .006)
  surface(scene, plan.rooms.flatMap(room => room.net), solid('#ffffff', parquet()), .009)
  surface(walls, plan.walls, [cap, finish], 0, wallHeight)
  surface(walls, plan.columns, solid('#918375'), 0, wallHeight)
  surface(walls, plan.fixed, [solid('#65625f'), finish], 0, wallHeight)
  surface(interior, plan.boundary, new MeshStandardMaterial({ color: '#f5f0e6', side: BackSide }), wallHeight)
  const { box, build } = fixtures()
  const panels = []
  for (const room of plan.rooms) room.beds.forEach((bed, index) =>
    makeBed(box, bed.pod?.level === 2 || bed.pod?.loft ? interior : scene, bed, panels, index))
  if (panels.length) {
    interior.add(new Mesh(mergeGeometries(panels), solid('#ffffff', headPanel())))
    panels.forEach(panel => panel.dispose())
  }
  addDoors(plan, walls, interior, box)
  addPublicFixtures(plan.places, scene, interior, walls, box)
  addDesks(plan.rooms, scene, box)
  const pods = createBedPods(plan, scene, interior, box)
  build()

  const { cx, cy, width, depth } = plan.box
  const span = Math.hypot(width, depth) + wallHeight * 2
  const ground = new Mesh(new PlaneGeometry(span * 2, span * 2), new ShadowMaterial({ opacity: .15 }))
  ground.rotation.x = -Math.PI / 2
  ground.position.set(cx, -.27, -cy)
  ground.receiveShadow = true
  scene.add(ground)
  const sky = new HemisphereLight('#fffcf7', '#dedde2', 1.95)
  const light = new PointLight('#ffdfb8', 3.6, 5)
  interior.add(light)
  const sun = new DirectionalLight('#fff2db', 1.94)
  sun.target.position.set(cx, 0, -cy)
  sun.position.set(cx - span * .42, span, -cy + span * .32)
  sun.castShadow = true
  sun.shadow.mapSize.set(2048, 2048)
  const extent = span * .52
  Object.assign(sun.shadow.camera, { left: -extent, right: extent, top: extent, bottom: -extent, far: span * 2 })
  sun.shadow.camera.updateProjectionMatrix()
  sun.shadow.normalBias = .015
  sun.shadow.bias = -.00015
  scene.add(sun, sun.target, sky)
  function illuminate(room, position) {
    // 只点亮当前房间，走出房门后光源跟随走廊位置。
    const follow = !room || room.kind
    light.position.set(follow ? position.x : room.box.cx, wallHeight - .23, -(follow ? position.y : room.box.cy))
  }
  function setWalk(walking) {
    // 鸟瞰采用剖切视图，进入漫游时恢复门楣、吊顶和完整墙高。
    walls.scale.y = walking ? 1 : 1.05 / wallHeight
    pods?.setWalk(walking)
    interior.visible = walking
    sky.intensity = walking ? 1.84 : 1.95
    sun.intensity = walking ? .48 : 1.72
  }
  function dispose() {
    const resources = new Set()
    scene.traverse(node => {
      if (!node.isMesh) return
      resources.add(node.geometry)
      if (node.isInstancedMesh) resources.add(node)
      for (const material of [node.material].flat()) {
        resources.add(material)
        if (material.map) resources.add(material.map)
      }
    })
    resources.forEach(resource => resource.dispose())
    sun.shadow.dispose()
  }
  return { scene, setWalk, illuminate, pods, dispose }
}
