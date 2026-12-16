import {
  Color, CylinderGeometry, InstancedMesh, LatheGeometry, MeshBasicMaterial, MeshStandardMaterial,
  Object3D, PlaneGeometry, SphereGeometry, TorusGeometry, Vector2,
} from 'three'
import { contactShadow, kioskLabels, kioskScreen, mirrorGlass, podVeneer, receptionSign } from './materials'
import { localPoint } from './publicAreas.js'

const porcelain = '#fffcf6', brass = '#c99a57', chrome = '#899597', ink = '#272e32'
const oak = '#daab7e', petrol = '#356266'

// 旋转剖面同时表现陶瓷外壳、圆唇和内凹盆底。不同尺度的洁具和五金共享几何。
const primitives = {
  shadow: () => new PlaneGeometry().rotateX(-Math.PI / 2),
  round: () => new CylinderGeometry(.5, .5, 1, 24),
  pot: () => new CylinderGeometry(.5, .38, 1, 32),
  oval: () => new SphereGeometry(.5, 20, 14),
  rim: () => new TorusGeometry(.433, .067, 10, 40).rotateX(-Math.PI / 2),
  bowl: () => new LatheGeometry([[0, 0], [.26, 0], [.33, .12], [.46, .53], [.5, .89], [.495, .98],
    [.47, 1], [.43, .99], [.4, .92], [.36, .62], [.22, .34], [.12, .28], [0, .28]]
    .map(([x, y]) => new Vector2(x, y)), 40),
}

function checkInKiosk({ part, shape, texture }) {
  const shell = '#f4f3e9', bezel = '#17252b', led = '#65f3ce'
  shape('shadow', '#ffffff', 0, .012, 0, .98, 1, .90)
  part(ink, 0, .048, 0, .675, .08, .593, .07)
  part(brass, 0, .098, -.012, .61, .024, .51, .045)
  part(shell, 0, .526, -.039, .604, .843, .415, .055)
  part('#28464b', 0, .515, .17, .531, .726, .013, .037)
  part('#34585b', 0, .516, .179, .514, .704, .018, .033)
  for (let i = 0; i < 7; i++) part(bezel, 0, .242 + i * .021, .191, .305, .008, .008)
  shape('oval', chrome, .20, .767, .19, .028, .028, .017)

  // 立式屏幕、镜头和状态灯。
  part(shell, 0, 1.373, -.059, .653, .935, .302, .055)
  part(bezel, 0, 1.412, .094, .606, .794, .038, .05)
  part('#ffffff', 0, 1.411, .116, .528, .66, .006, 0, true, texture(kioskScreen))
  shape('oval', chrome, 0, 1.773, .114, .045, .045, .01)
  shape('oval', '#19374d', 0, 1.773, .121, .031, .031, .009)
  shape('oval', '#d6faff', -.006, 1.778, .126, .009, .009, .004)
  part(led, .055, 1.773, .116, .014, .009, .006, .3, true)
  part('#ffffff', 0, 1.038, .12, .54, .062, .012, 0, true, texture(kioskLabels))

  // 前伸的证件台和发卡槽保持在机座的占地范围内。
  part(shell, 0, .94, .065, .646, .128, .452, .055)
  part('#354349', -.142, 1.009, .202, .205, .019, .132, .07)
  part(led, -.142, 1.02, .202, .174, .005, .106, .035, true)
  part('#477882', -.142, 1.024, .202, .165, .005, .097, .035)
  part(bezel, .141, .952, .291, .208, .077, .015, .052)
  part(led, .141, .970, .299, .153, .006, .002, 0, true)
  part('#050c0e', .141, .947, .299, .151, .022, .002)
  part('#dfbc78', .141, .939, .297, .106, .007, .006)
}

function reception({ item, part, shape, top, texture }) {
  const { kind, w, stations } = item
  if (kind === 'backdrop') {
    const sign = Math.min(2.3, w * .73)
    top('#71462d', 0, 1.4, -.068, w, 2.8, .05)
    const count = Math.floor(w / .085)
    for (let i = 0; i < count; i++) {
      top(i % 3 ? oak : '#c6976e', (i + .5) * w / count - w / 2, 1.4, -.02, .064, 2.8, .064, .015)
    }
    top('#ffe3ab', 0, 2.68, .026, w, .026, .03, 0, true)
    top(brass, 0, 1.91, .041, sign + .029, sign * .3125 + .029, .042)
    top('#ffffff', 0, 1.91, .068, sign, sign * .3125, .017, 0, true, texture(receptionSign))
  } else if (kind === 'counter') {
    shape('shadow', '#ffffff', 0, .012, 0, w * 1.24, 1, 1.4)
    part('#543c30', 0, .11, 0, w - .18, .205, .57)
    part('#fff0be', 0, .16, .30, w - .17, .027, .019, 0, true)
    part('#9d7150', 0, .58, .21, w - .045, .81, .215, .018, false, texture(podVeneer))
    const n = Math.floor(w / .055)
    for (let i = 1; i < n; i++) {
      part(i % 3 ? '#ca9264' : '#ba8254', i * w / n - w / 2, .575, .323, .039, .808, .045, .04)
    }
    part(brass, 0, .995, .226, w - .035, .035, .27)
    part('#fff5df', 0, 1.048, .23, w, .078, .30, .045)
    part('#dcbf9f', 0, .794, -.14, w - .05, .051, .47, .025)
    for (const side of [-1, 1]) {
      part('#f0e7d7', side * (w / 2 - .055), .55, 0, .095, .91, .725, .032)
      const u = side * w * .398
      top('#3e392e', u, 2.565, -.025, .016, .47, .016)
      top(brass, u, 2.31, -.025, .105, .13, .105, .18)
      top('#ffe6ac', u, 2.157, -.025, .25, .25, .25, .48, true)
    }
    for (const u of stations) {
      part(ink, u, .843, -.10, .205, .036, .145, .1)
      part(ink, u, .985, -.08, .064, .286, .048)
      part(ink, u, 1.175, -.055, .589, .363, .048, .045)
      part('#45565b', u, 1.18, -.082, .55, .322, .009)
      part(chrome, u, 1.175, -.029, .055, .02, .006)
      part(ink, u, .84, -.274, .39, .028, .131, .045)
      for (let row = 0; row < 4; row++) part('#6c7375', u, .855, -.321 + .03 * row, .356, .003, .021)
      shape('oval', ink, u + .291, .835, -.27, .075, .066, .111)
      // 客人一侧的读卡器。
      part(ink, u - .31, 1.112, .214, .154, .051, .208, .13)
      part('#67bfc1', u - .31, 1.139, .18, .115, .006, .085, .06, true)
      for (let k = 0; k < 3; k++) part('#828990', u - .31, 1.139, .244 + k * .021, .101, .005, .014)
    }
    const bell = w / 2 - .28
    shape('round', ink, bell, 1.103, .206, .164, .031, .164)
    shape('oval', brass, bell, 1.128, .206, .142, .097, .142)
    shape('round', brass, bell, 1.19, .206, .026, .035, .026)
    shape('round', brass, bell, 1.211, .206, .046, .009, .046)
  } else if (kind === 'chair') {
    shape('shadow', '#ffffff', 0, .012, 0, .89, 1, .88)
    shape('round', chrome, 0, .26, 0, .074, .4, .074)
    for (let i = 0; i < 5; i++) {
      const angle = i * Math.PI * .4
      const x = Math.sin(angle) * .128, z = Math.cos(angle) * .128
      shape('oval', chrome, x, .109, z, .056, .057, .28, angle)
      shape('oval', ink, 2 * x, .062, 2 * z, .08, .092, .08)
    }
    part(petrol, 0, .477, 0, .50, .125, .49, .18)
    part('#2e5255', 0, .75, -.216, .49, .525, .106, .16)
    for (const side of [-1, 1]) {
      part(ink, side * .262, .66, 0, .049, .048, .305, .18)
      part(ink, side * .252, .567, -.055, .032, .177, .048, .07)
    }
  } else if (kind === 'plant') {
    shape('shadow', '#ffffff', 0, .012, 0, .79, 1, .79)
    shape('pot', '#eee5d2', 0, .265, 0, .465, .51, .465)
    shape('round', '#4e392b', 0, .52, 0, .399, .012, .399)
    for (let i = 0; i < 21; i++) {
      const a = i * 2.4, length = .52 + (i % 5) * .135
      const tilt = .63 - .112 * (i % 5)
      const offset = length * Math.sin(tilt) * .48
      shape('oval', ['#547f53', '#376149', '#719055'][i % 3], Math.cos(a) * offset,
        .52 + length * Math.cos(tilt) * .45, -Math.sin(a) * offset, .077, length, .157, a, -tilt)
    }
  }
}

function restroom({ item, part, shape, top, wall, texture }) {
  const { kind, w, d, sinks } = item
  if (kind === 'partition') {
    wall('#e1e6e0', 0, 1.4, 0, w, 2.8, d)
    wall('#687e7c', 0, .092, .041, w, .167, .009)
  } else if (kind === 'vanity') {
    shape('shadow', '#ffffff', 0, .012, .084, w * 1.17, 1, 1.04)
    part('#af8060', 0, .494, -.04, w - .04, .438, .537, .022, false, texture(podVeneer))
    part('#f2e8d5', 0, .741, 0, w, .077, d, .015)
    part('#ffedbc', 0, .69, .236, w - .075, .022, .016, 0, true)
    for (let i = 0; i < sinks; i++) {
      const u = ((i + .5) / sinks - .5) * w
      const panel = w / sinks - .089
      part('#785237', u - w / sinks / 2 + .04, .494, .231, .009, .424, .005)
      part('#553f31', u, .52, .231, .33, .022, .029)
      top('#fff2cc', u, 1.605, -.305, panel, 1.065, .036, .04, true)
      top('#ffffff', u, 1.605, -.28, panel - .057, 1.012, .031, .04, false, texture(mirrorGlass))
      shape('bowl', porcelain, u, .778, .058, .595, .146, .421)
      shape('round', chrome, u, .822, .058, .045, .009, .045)
      shape('round', chrome, u, .928, -.191, .046, .293, .046)
      part(chrome, u, 1.05, -.115, .044, .034, .185, .18)
      part(chrome, u, 1.086, -.22, .04, .019, .088, .1)
      part('#709a99', u + .322, .87, -.178, .093, .18, .089, .13)
      part(chrome, u + .322, .984, -.178, .028, .05, .028)
      part(chrome, u + .302, 1.016, -.178, .07, .014, .018)
    }
    top('#fff9ec', 0, 2.766, .14, w * .88, .035, .15, .04, true)
  } else if (kind === 'stall') {
    const back = -d / 2, front = d / 2
    shape('shadow', '#ffffff', 0, .012, back + .51, .86, 1, .985)
    wall('#a4bab8', 0, 1.09, back + .032, w, 2.17, .06)
    wall('#5c8081', 0, 1.18, back + .068, w - .08, .037, .01)
    wall('#557976', 0, .075, back + .065, w - .08, .14, .01)
    for (const side of [-1, 1]) {
      const u = side * (w - .05) / 2
      wall('#879f9d', u, 1.14, 0, .05, 2.01, d)
      wall('#496e6e', side * (w / 2 - .084), 1.14, front - .039, .158, 2.01, .06)
      part(chrome, u, .088, front - .145, .046, .16, .05)
    }
    // 开启的门扇靠左侧隔板，门锁、挂钩及纸巾架面对隔间内部。
    const leaf = .1 - w / 2
    wall(petrol, leaf, 1.134, front - .4, .047, 1.982, .74)
    wall(brass, leaf + .048, 1.025, front - .651, .054, .056, .154, .15)
    top('#3d5659', 0, 2.151, front - .038, w, .06, .073)
    top('#fff7dc', 0, 2.768, .185, .46, .025, .19, .08, true)
    part(porcelain, 0, .528, back + .176, .434, .596, .20, .123)
    part('#fffef8', 0, .836, back + .176, .458, .039, .22, .096)
    shape('round', chrome, 0, .858, back + .167, .064, .016, .064)
    shape('oval', porcelain, 0, .185, back + .434, .336, .349, .488)
    shape('bowl', porcelain, 0, .168, back + .53, .419, .264, .546)
    shape('oval', '#9ebbc0', 0, .278, back + .53, .201, .017, .272)
    shape('rim', '#fefdf8', 0, .461, back + .53, .431, .354, .534)
    shape('oval', porcelain, 0, .645, back + .282, .407, .463, .042)
    part(chrome, w / 2 - .09, .753, back + .88, .146, .027, .196, .13)
    part('#fffaf1', w / 2 - .114, .677, back + .88, .115, .132, .124, .42)
  }
}

export function addPublicFixtures(places, scene, interior, walls, box) {
  const batches = new Map(), maps = new Map(), transform = new Object3D()
  function texture(make) {
    if (!maps.has(make)) maps.set(make, make())
    return maps.get(make)
  }
  for (const place of places) for (const item of place.items) {
    const block = parent => (color, u, h, z, w, height, d, ...finish) => {
      const [x, y] = localPoint(item, u, z)
      box(parent, color, x, h, -y, w, height, d, item.angle, ...finish)
    }
    function shape(type, color, u, h, z, w, height, d, angle = 0, tilt = 0) {
      const [x, y] = localPoint(item, u, z)
      transform.position.set(x, h, -y)
      transform.rotation.set(0, item.angle + angle, tilt, 'YXZ')
      transform.scale.set(w, height, d)
      transform.updateMatrix()
      if (!batches.has(type)) batches.set(type, [])
      batches.get(type).push({ matrix: transform.matrix.clone(), color: new Color(color) })
    }
    const draw = item.kind === 'kiosk' ? checkInKiosk : place.kind === 'reception' ? reception : restroom
    draw({ item, part: block(scene), top: block(interior), wall: block(walls), shape, texture })
  }
  for (const [type, entries] of batches) {
    const shadow = type === 'shadow'
    const material = shadow
      ? new MeshBasicMaterial({ map: contactShadow(), transparent: true, depthWrite: false })
      : new MeshStandardMaterial({ roughness: .35 })
    const mesh = new InstancedMesh(primitives[type](), material, entries.length)
    entries.forEach(({ matrix, color }, index) => {
      mesh.setMatrixAt(index, matrix)
      mesh.setColorAt(index, color)
    })
    mesh.castShadow = mesh.receiveShadow = !shadow
    scene.add(mesh)
  }
}
