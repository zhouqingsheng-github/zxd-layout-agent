import clipping from 'polygon-clipping'

import { polygons, bounds, contains } from './planGeometry.js'
import { furnishAreas } from './publicAreas.js'

function inBox(box, x, y, margin = 0) {
  return x >= box.x - margin && x <= box.right + margin && y >= box.y - margin && y <= box.top + margin
}

const radius = .18
function nearEdge(rings, x, y) {
  for (const ring of rings) for (let i = 1; i < ring.length; i++) {
    const [ax, ay] = ring[i - 1], dx = ring[i][0] - ax, dy = ring[i][1] - ay
    const t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy || 1)))
    if ((x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2 < radius ** 2) return true
  }
  return false
}

const inward = { N: [0, -1], S: [0, 1], E: [-1, 0], W: [1, 0] }

function parseRoom(room) {
  const envelope = polygons(room.envelope), net = polygons(room.net), opening = polygons(room.door)
  const door = bounds(opening)
  const beds = room.beds.map((bed, i) => {
    const area = polygons(bed), box = bounds(area)
    const pillow = polygons(room.bed_symbols?.[i]?.pillow)
    const head = pillow.length ? bounds(pillow) : box
    const angle = box.width > box.depth ? (head.cx > box.cx ? Math.PI / 2 : -Math.PI / 2)
      : (head.cy > box.cy ? 0 : Math.PI)
    const symbol = room.bed_symbols?.[i]
    const desk = symbol?.desk
    const table = polygons(desk?.top)
    return { area, ...box, angle, pod: symbol?.pod, desk: desk && {
      ...desk, ...bounds(table), area: table, seat: bounds(polygons(desk.chair)),
    } }
  })
  const [nx, ny] = inward[room.front]
  return {
    id: room.id, envelope, net, beds, door, nx, ny, box: bounds(envelope),
    walls: clipping.difference(envelope, net, opening),
  }
}

function entrance(room, canStand) {
  const { door, nx, ny, beds } = room
  const half = (nx ? door.width : door.depth) / 2
  const target = bounds(beds.flatMap(bed => bed.area))
  // 从门口朝床位看。遇到柱边、紧邻床的门，沿门宽寻找可站立点。
  for (const distance of [half + .08, half + .28, 0, -half - .25]) {
    for (const side of [0, .14, -.14]) {
      const x = door.cx + distance * nx - side * ny, y = door.cy + distance * ny + side * nx
      if (canStand(x, y)) return { x, y, yaw: Math.atan2(target.cx - x, target.cy - y) }
    }
  }
  return null
}

export function createFloorPlan(floor, layout) {
  const boundary = polygons(floor.boundary), fixed = polygons(floor.fixed), columns = polygons(floor.columns)
  const reserved = polygons(floor.public), corridor = polygons(layout.corridor)
  const forbidden = (floor.public_areas || []).filter(area => area.kind === 'forbidden').flatMap(area => polygons(area.geometry))
  const rooms = layout.rooms.map(parseRoom)
  const places = furnishAreas(floor, layout)
  const kiosks = places.map(place => place.kiosk).filter(Boolean)
  const walls = rooms.flatMap(room => room.walls)
  const obstacles = [...fixed, ...columns, ...forbidden, ...walls, ...places.flatMap(place => place.blocks),
    ...rooms.flatMap(room => room.beds.flatMap(bed => bed.desk && !bed.desk.loft
      ? [...bed.area, ...bed.desk.area] : bed.area))].map(rings => ({ rings, box: bounds([rings]) }))

  function canStand(x, y) {
    return boundary.some(rings => contains(rings, x, y) && !nearEdge(rings, x, y)) &&
      !obstacles.some(({ rings, box }) => inBox(box, x, y, radius) && (contains(rings, x, y) || nearEdge(rings, x, y)))
  }
  function roomAt(x, y) {
    return rooms.find(room => inBox(room.box, x, y) && room.envelope.some(rings => contains(rings, x, y)))
  }
  function destinationAt(x, y) {
    return roomAt(x, y) || kiosks.find(k => contains(k.approach, x, y) || contains(k.envelope[0], x, y)) ||
      places.find(area => inBox(area.box, x, y) && area.envelope.some(rings => contains(rings, x, y)))
  }
  function isCorridor(x, y) {
    return corridor.some(rings => contains(rings, x, y))
  }
  function areaAt(x, y) {
    if (isCorridor(x, y)) return '走廊'
    return (floor.public_areas || []).find(area =>
      polygons(area.geometry).some(rings => contains(rings, x, y)))?.name || '房间外'
  }
  function move(position, dx, dy) {
    // 每步小于视点半径，即使帧率波动也不会跨过薄墙。分轴检测使贴墙行走自然滑动。
    const steps = Math.ceil(Math.hypot(dx, dy) / .06)
    for (let i = 0; i < steps; i++) {
      if (canStand(position.x + dx / steps, position.y)) position.x += dx / steps
      if (canStand(position.x, position.y + dy / steps)) position.y += dy / steps
    }
  }
  for (const room of rooms) {
    room.entry = entrance(room, canStand)
    // 只给紧靠实墙的床头加装饰板，跳过门洞、床间通道和柱边。
    for (const bed of room.beds) {
      const desk = bed.desk
      if (desk?.stand) {
        const [nx, ny] = inward[desk.side]
        let [x, y] = desk.stand
        // 从后端验收过的座位或梯前站点后退取景，不跳过家具、墙角或门洞。
        if (canStand(x, y)) {
          for (let i = 0; i < (desk.loft ? 22 : 10); i++) {
            const a = x - nx * .055, b = y - ny * .055
            if (!canStand(a, b) || !room.net.some(r => contains(r, a, b))) break
            x = a
            y = b
          }
          const distance = Math.hypot(desk.cx - x, desk.cy - y)
          desk.entry = { x, y, yaw: Math.atan2(desk.cx - x, desk.cy - y),
            pitch: -Math.atan2(desk.loft ? .37 : .79, distance) }
        }
      }
      const dx = Math.sin(bed.angle), dy = Math.cos(bed.angle)
      const offset = Math.max(bed.width, bed.depth) / 2 + .01
      const half = Math.min(bed.width, bed.depth) * .48
      bed.onWall = [-half, 0, half].every(side => room.walls.some(rings =>
        contains(rings, bed.cx + dx * offset - dy * side, bed.cy + dy * offset + dx * side)))
    }
  }
  return { boundary, fixed, columns, reserved, forbidden, corridor, walls, rooms, box: bounds(boundary),
    places, destinations: [...places, ...kiosks, ...rooms], roomAt, destinationAt, areaAt, isCorridor, canStand, move }
}
