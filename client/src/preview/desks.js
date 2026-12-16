import { InstancedMesh, MeshBasicMaterial, Object3D, PlaneGeometry } from 'three'
import { contactShadow, podSigns, podVeneer } from './materials'

const angles = { S: 0, E: Math.PI / 2, N: Math.PI, W: -Math.PI / 2 }

// 桌椅中心和朝向来自排房结果，局部 Z 正向指向座椅。所有工位共用几何批次。
export function addDesks(rooms, scene, box) {
  const desks = rooms.flatMap(room => room.beds.map(b => b.desk).filter(Boolean))
  if (!desks.length) return
  const wood = podVeneer()
  const signs = new Map()
  const shadows = new InstancedMesh(new PlaneGeometry().rotateX(-Math.PI / 2),
    new MeshBasicMaterial({ map: contactShadow(), transparent: true, depthWrite: false }), desks.length)
  const transform = new Object3D()
  let index = 0
  for (const desk of desks) {
    const angle = angles[desk.side]
    const c = Math.round(Math.cos(angle)), s = Math.round(Math.sin(angle))
    const w = Math.max(desk.width, desk.depth), d = Math.min(desk.width, desk.depth)
    const h = desk.height, front = d / 2
    const ink = '#2b4241', gold = '#be9157'
    const part = (x, y, z, width, height, depth, color, round = 0, lit = false, map = null) =>
      box(scene, color, desk.cx + x * c + z * s, y, -desk.cy - x * s + z * c,
        width, height, depth, angle, round, lit, map)
    part(0, h - .029, 0, w, .058, d, '#f3d6af', .045, false, wood)
    part(0, h - .058, front - .009, w - .025, .009, .016, gold)
    part(0, h - .23, .024 - front, w - .065, .36, .039, '#bc946c', 0, false, wood)
    for (const side of [-1, 1]) {
      const u = side * (w / 2 - .04)
      for (const v of [-1, 1]) part(u, h / 2, v * (front - .044), .039, h - .024, .04, ink, .055)
      part(u, .062, 0, .042, .039, d - .051, ink)
    }
    // 软垫凳可收入桌下，架空床利用床内纵深容纳凳子。
    const z = s * (desk.seat.cx - desk.cx) - c * (desk.seat.cy - desk.cy)
    const size = desk.seat.width
    transform.position.set(desk.seat.cx, .011, -desk.seat.cy)
    transform.scale.set(.65, 1, .65)
    transform.updateMatrix()
    shadows.setMatrixAt(index++, transform.matrix)
    part(0, .437, z, size, .094, size, '#347073', .16)
    part(0, .381, z, size - .039, .043, size - .039, '#955e38', .055)
    for (const i of [-1, 1]) for (const j of [-1, 1]) {
      part(i * .126, .19, z + j * .126, .039, .376, .039, '#805333', .06)
    }
    // 书写灯、插座、打开的笔记本和随床编号牌。
    part(-.293, h + .014, -.122, .14, .028, .13, ink, .19)
    part(-.306, h + .221, -.146, .018, .418, .018, gold, .18)
    part(-.192, h + .427, -.146, .249, .035, .059, ink, .11)
    part(-.192, h + .408, -.146, .218, .006, .046, '#ffe3aa', 0, true)
    part(.145, h + .05, -.19, .13, .1, .045, '#eee2cd', .08)
    for (const x of [.109, .135, .16, .186]) part(x, h + .056, -.166, .008, .021, .006, ink)
    part(.015, h + .012, .041, .309, .022, .199, '#894e38', .027)
    for (const side of [-1, 1]) part(.015 + side * .074, h + .026, .041, .143, .01, .188, '#fff9e9', .046)
    part(.212, h + .007, .044, .011, .014, .154, ink, .2)
    if (!signs.has(desk.number)) {
      signs.set(desk.number, podSigns([{ pod: { id: '书桌-' + desk.number, number: desk.number } }], 1))
    }
    part(.283, h + .058, -.103, .18, .075, .018, ink)
    part(.283, h + .058, -.093, .179, .074, .001, '#ffffff', 0, true, signs.get(desk.number))
    part(.283, h + .011, -.103, .194, .022, .071, gold, .06)
  }
  scene.add(shadows)
}
