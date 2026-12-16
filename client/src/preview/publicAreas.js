import clipping from 'polygon-clipping'
import { bounds, contains, polygons } from './planGeometry.js'

const quarter = Math.PI / 2

// 家具以米计。局部 x 向右，z 朝正面；平面、三维和漫游碰撞均使用同一组摆放坐标。
export function localPoint({ x, y, angle }, dx, z) {
  const c = Math.round(Math.cos(angle)), s = Math.round(Math.sin(angle))
  return [x + c * dx + s * z, y + s * dx - c * z]
}

function footprint(item, w, d, dx = 0, z = 0) {
  return [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]].map(([a, b]) =>
    localPoint(item, dx + a * w / 2, z + b * d / 2))]
}

function arrange(area, usable, corridor, angle) {
  const box = bounds(usable)
  const across = Math.abs(Math.sin(angle)) > .5
  const w = across ? box.depth : box.width, d = across ? box.width : box.depth
  const center = { x: box.cx, y: box.cy, angle }
  const at = (u, v) => localPoint(center, u, d / 2 - v)
  const items = [], blocks = [], placed = []
  const fits = poly => !clipping.difference(poly, usable).length &&
    !placed.some(other => clipping.intersection(poly, other).length)
  function put(kind, u, v, width, depth, rotation = 0, extra = {}) {
    const [x, y] = at(u, v)
    const item = { kind, x, y, w: width, d: depth, angle: angle + rotation, ...extra }
    const rect = footprint(item, width, depth)
    if (!fits(rect)) return false
    items.push(item)
    placed.push(rect)
    if (kind === 'stall') {
      // 隔间门向内开启，隔板和坐便器参与碰撞，入口保持可走。
      for (const side of [-1, 1]) blocks.push(footprint(item, .05, depth, side * (width - .05) / 2))
      blocks.push(footprint(item, width, .06, 0, .03 - depth / 2),
        footprint(item, .45, .79, 0, .46 - depth / 2),
        footprint(item, .07, .74, .1 - width / 2, depth / 2 - .40))
    } else blocks.push(rect)
    return true
  }

  const reception = area.kind === 'reception'
  let kiosk, kioskSide = 0
  if (reception) {
    const counter = Math.min(4.15, w - (w >= 3.25 ? 1.9 : .18))
    const depth = d - (d >= 2.7 ? 1.46 : .98)
    if (depth < .99 || counter < 1.35) return
    for (const length of [counter, 2.5, 1.42]) {
      if (length > counter) continue
      const stations = length > 2.65 ? [-length * .26, length * .26] : [0]
      if (!put('counter', 0, depth, length, .76, 0, { stations })) continue
      for (const x of stations) put('chair', x, depth + .78, .65, .65)
      const width = Math.min(w - .1, length + 2.25)
      put('backdrop', 0, d - .12, width, .19)
      // 先试柜台右端，再试左端。机身与前方操作区都要能放下，只有机身参与碰撞。
      const offset = Math.min(length / 2 + .97, w / 2 - .47)
      for (const side of [1, -1]) {
        if (offset - length / 2 < .45) break
        const u = side * offset, v = Math.min(depth + .43, d - .6)
        const [x, y] = at(u, v)
        const face = { x, y, angle }
        const approach = footprint(face, .9, 1.26, 0, .93)
        if (!fits(approach) || !put('kiosk', u, v, .68, .60)) continue
        const [px, py] = localPoint(face, 0, 1.22)
        kioskSide = side
        kiosk = { id: area.id + '-kiosk', kind: 'kiosk', name: '自助办理机',
          envelope: [footprint(face, .68, .60)], approach, label: localPoint(face, 0, .55),
          entry: { x: px, y: py, yaw: -angle, pitch: -.39 } }
        placed.push(approach)
        break
      }
      if (w > length + 2.65) for (const side of [-1, 1]) {
        put('plant', side * (length / 2 + .72), d - .74, .86, .86)
      }
      break
    }
  } else {
    const n = Math.min(7, Math.floor((w - .30) / 1.18))
    const span = Math.min(1.43, (w - .30) / Math.max(n, 1))
    if (d >= 2.65) for (let i = 0; i < n; i++) {
      put('stall', (i - (n - 1) / 2) * span, d - 1.015, span - .012, 1.76)
    }
    const stalls = items.length
    const length = d - (stalls ? 2.9 : .55)
    if (length >= .8 && w >= 1.61) {
      const sinks = Math.min(5, Math.floor(length / .8))
      const run = Math.min(length, sinks * 1.06)
      for (const side of [-1, 1]) {
        if (put('vanity', side * (w / 2 - .465), .36 + run / 2, run, .66, -side * quarter, { sinks })) break
      }
      if (w > 5.4 && length > 2.55) {
        const count = Math.min(5, Math.floor((length - .48) / 1.25))
        for (let i = 0; i < count; i++) put('stall', w / 2 - 1.015, 1.55 + i * 1.25, 1.235, 1.76, -quarter)
      }
    }
    if (!items.length) return
    // 只在完整容纳隔断的边上建墙，保留临走廊一侧的开口。
    put('partition', 0, d - .06, w - .04, .08)
    for (const side of [-1, 1]) {
      put('partition', side * (w / 2 - .06), d / 2, d - .22, .08, -side * quarter)
      const panel = (w - 2) / 2
      if (panel > .2) put('partition', side * (w / 2 - .02 - panel / 2), .06, panel, .08, Math.PI)
    }
  }
  if (!items.length) return
  let entry, label
  // 有自助机时把视点略移向机身一侧，保留整个柜台的视野。
  for (const v of [kiosk ? .26 : .39, .75, d * .42, d / 2]) {
    for (const u of [kioskSide * .46, 0, -.45, .45, -w / 4, w / 4]) {
      const [x, y] = at(u, v)
      if (!fits(footprint({ x, y, angle }, .46, .46))) continue
      const vanity = items.find(item => item.kind === 'vanity')
      const turn = vanity ? Math.sign(angle - vanity.angle) * .19 : 0
      entry = { x, y, yaw: -angle + turn, pitch: reception ? -.135 : -.16 }
      label = at(kiosk ? 0 : u, Math.min(d * .27, 1.58))
      if (!fits(footprint({ x: label[0], y: label[1], angle: 0 }, .95, .42))) label = [x, y]
      break
    }
    if (entry) break
  }
  if (!entry) return
  let access = 0
  for (const offset of [-.75, -.4, 0, .4, .75]) {
    if ([.12, .36, .68].some(delta => corridor.some(poly => contains(poly, ...at(offset, -delta))))) access++
  }
  const score = access * 3 + (reception ? Math.min(w, 6) + (kiosk ? 2 : 0) : items.filter(i => i.kind === 'stall').length +
    (items.some(i => i.kind === 'vanity') ? 4 : 0))
  return { id: area.id, kind: area.kind, name: reception ? '酒店前台' : '卫生间',
    box, envelope: usable, entry, label, items, blocks, score, kiosk }
}

export function furnishAreas(floor, layout) {
  const areas = (floor?.public_areas || []).filter(a => ['toilet', 'reception'].includes(a.kind))
  if (!areas.length) return []
  const corridor = polygons(layout?.corridor)
  const obstacles = [...polygons(floor.fixed), ...polygons(floor.columns),
    ...(floor.exits || []).map(([x, y]) => footprint({ x, y, angle: 0 }, 1.8, 1.8))]
  const result = []
  for (const area of areas) {
    const usable = clipping.difference(polygons(area.geometry), ...obstacles)
    if (!usable.length) continue
    const best = [0, quarter, Math.PI, -quarter].map(angle => arrange(area, usable, corridor, angle))
      .filter(Boolean).sort((a, b) => b.score - a.score)[0]
    if (best) {
      const index = result.filter(place => place.kind === area.kind).length
      if (index) {
        best.name += ' ' + (index + 1)
        if (best.kiosk) best.kiosk.name += ' ' + (index + 1)
      }
      result.push(best)
    }
  }
  return result
}
