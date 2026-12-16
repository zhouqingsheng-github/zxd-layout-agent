import { CanvasTexture, RepeatWrapping, SRGBColorSpace } from 'three'

// 离线生成可平铺的材质。固定纹理种子，切换视图时木纹和织物保持一致。
function texture(draw, width = 512, height = width) {
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  let seed = 481
  const random = () => (seed = seed * 16807 % 2147483647) / 2147483647
  draw(canvas.getContext('2d'), random)
  const map = new CanvasTexture(canvas)
  map.colorSpace = SRGBColorSpace
  map.wrapS = map.wrapT = RepeatWrapping
  map.anisotropy = 4
  return map
}

export function parquet() {
  const map = texture((ctx, random) => {
    ctx.fillStyle = '#9e7856'
    ctx.fillRect(0, 0, 512, 512)
    for (let row = 0; row < 8; row++) {
      const y = row * 64
      const offset = Math.floor(random() * 256)
      for (let x = offset - 256; x < 512; x += 256) {
        ctx.fillStyle = ['#d6b594', '#dabc9c', '#dbbb97', '#d3b18c'][Math.floor(random() * 4)]
        ctx.fillRect(x, y, 255, 63)
      }
      for (let i = 0; i < 240; i++) {
        const x = random() * 512, v = y + random() * 62
        ctx.fillStyle = random() > .5 ? '#6f43200d' : '#ffffff1c'
        ctx.fillRect(x, v, 90 * random(), random() + .25)
      }
    }
  })
  map.repeat.set(.42, .62)
  return map
}

export function carpet() {
  const map = texture((ctx, random) => {
    ctx.fillStyle = '#52686e'
    ctx.fillRect(0, 0, 512, 512)
    for (let i = 0; i < 40000; i++) {
      ctx.fillStyle = random() < .5 ? '#1c3b422d' : '#ffffff23'
      ctx.fillRect(random() * 512, random() * 512, 1.5, 5)
    }
    ctx.strokeStyle = '#decba350'
    ctx.lineWidth = 2
    for (let i = -512; i <= 512; i += 128) {
      ctx.beginPath()
      ctx.moveTo(i, 0)
      ctx.lineTo(i + 512, 512)
      ctx.moveTo(i + 512, 0)
      ctx.lineTo(i, 512)
      ctx.stroke()
    }
  })
  map.repeat.set(.55, .55)
  return map
}

export function wallFinish() {
  return texture((ctx, random) => {
    const shade = ctx.createLinearGradient(0, 0, 0, 512)
    for (const [stop, color] of [[0, '#a49988'], [.03, '#dfd5c4'], [.17, '#fff8ec'],
      [.54, '#f6eee0'], [.89, '#eae0d0'], [1, '#b4a18a']]) shade.addColorStop(stop, color)
    ctx.fillStyle = shade
    ctx.fillRect(0, 0, 256, 512)
    for (let i = 0; i < 14000; i++) {
      ctx.fillStyle = '#8055310c'
      ctx.fillRect(random() * 256, random() * 512, 1, 1.5)
    }
    ctx.fillStyle = '#9d7754'
    ctx.fillRect(0, 494, 256, 18)
    ctx.fillStyle = '#60442f'
    ctx.fillRect(0, 495, 256, 2)
    ctx.fillRect(0, 509, 256, 3)
  }, 256, 512)
}

// 床头的木饰面、暖光和双联挂画烘焙成一张贴图，避免为每间客房增加独立光源。
export function headPanel() {
  return texture((ctx, random) => {
    const light = ctx.createLinearGradient(0, 0, 0, 1024)
    for (const [at, value] of [[0, '#5e3d29'], [.12, '#bc8657'], [.6, '#ad774d'],
      [.85, '#d5a46e'], [.94, '#ffdda2'], [1, '#805034']]) light.addColorStop(at, value)
    ctx.fillStyle = light
    ctx.fillRect(0, 0, 1024, 1024)
    for (let x = 0; x < 1024; x += 16) {
      ctx.fillStyle = '#4e2d2170'
      ctx.fillRect(x, 0, 3, 1024)
      ctx.fillStyle = '#ffe9c652'
      ctx.fillRect(x + 3, 0, 2, 1024)
    }
    for (let i = 0; i < 2000; i++) {
      ctx.fillStyle = random() > .5 ? '#6c39150f' : '#ffefca1a'
      ctx.fillRect(random() * 1024, random() * 1024, random() * 3, 160 * random())
    }
    ctx.shadowColor = '#27191090'
    ctx.shadowBlur = 22
    ctx.shadowOffsetY = 13
    ctx.fillStyle = '#4d3525'
    ctx.fillRect(70, 222, 884, 576)
    ctx.shadowColor = 'transparent'
    ctx.fillStyle = '#f8f0da'
    ctx.fillRect(80, 230, 864, 560)
    ctx.beginPath()
    ctx.rect(134, 264, 756, 492)
    ctx.clip()
    ctx.fillStyle = '#e8dfc9'
    ctx.fillRect(134, 264, 756, 492)
    ctx.fillStyle = '#ce7146'
    ctx.beginPath()
    ctx.ellipse(698, 424, 80, 46, 0, 0, Math.PI * 2)
    ctx.fill()
    for (const [i, color] of ['#a7b5a9', '#708e8c', '#42676b', '#23434a'].entries()) {
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.moveTo(130, 760)
      for (let x = 130; x < 900; x += 2) {
        ctx.lineTo(x, 465 + i * 80 + Math.cos(x / 106 + i * 2) * 55 + Math.sin(x / 42) * 9 + random() * 4)
      }
      ctx.lineTo(900, 760)
      ctx.fill()
    }
  }, 1024, 1024)
}

export function numberSigns(rooms, columns) {
  const rows = Math.ceil(rooms.length / columns)
  return texture(ctx => {
    ctx.fillStyle = '#224046'
    ctx.fillRect(0, 0, columns * 128, rows * 48)
    ctx.font = '600 28px sans-serif'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    rooms.forEach((room, index) => {
      const x = index % columns * 128, y = Math.floor(index / columns) * 48
      ctx.strokeStyle = '#d8b685'
      ctx.lineWidth = 2
      ctx.strokeRect(x + 4, y + 4, 120, 40)
      ctx.fillStyle = '#fff4da'
      ctx.fillText(room.id, x + 64, y + 25, 105)
    })
  }, columns * 128, rows * 48)
}

export function podVeneer() {
  return texture((ctx, random) => {
    ctx.fillStyle = '#e0ba90'
    ctx.fillRect(0, 0, 512, 512)
    for (let i = 0; i < 2100; i++) {
      ctx.fillStyle = random() > .55 ? '#59381911' : '#fff7df20'
      ctx.fillRect(random() * 512, random() * 512, random() * 1.7, 40 + random() * 238)
    }
  })
}

export function stoneTiles() {
  const map = texture((ctx, random) => {
    ctx.fillStyle = '#ada99f'
    ctx.fillRect(0, 0, 512, 512)
    for (let x = 0; x < 512; x += 256) for (let y = 0; y < 512; y += 256) {
      ctx.fillStyle = random() > .5 ? '#e8e4db' : '#e3dfd7'
      ctx.fillRect(x, y, 254, 254)
    }
    for (let i = 0; i < 18000; i++) {
      ctx.fillStyle = random() > .5 ? '#635b4912' : '#ffffff38'
      ctx.fillRect(random() * 512, random() * 512, 1 + random() * 3, 1.8)
    }
  })
  map.repeat.set(1 / 1.2, 1 / 1.2)
  return map
}

export function receptionSign() {
  return texture(ctx => {
    const g = ctx.createLinearGradient(0, 0, 0, 320)
    g.addColorStop(0, '#365958')
    g.addColorStop(1, '#193436')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 1024, 320)
    ctx.textAlign = 'center'
    ctx.fillStyle = '#ffedc5'
    ctx.shadowColor = '#e4b171aa'
    ctx.shadowBlur = 14
    ctx.font = '600 122px "PingFang SC", sans-serif'
    ctx.fillText('住 小 叮', 512, 166)
    ctx.font = '500 38px sans-serif'
    ctx.fillText('R E C E P T I O N', 512, 248)
    for (const x of [70, 818]) ctx.fillRect(x, 140, 136, 3)
  }, 1024, 320)
}

export function mirrorGlass() {
  return texture(ctx => {
    const g = ctx.createLinearGradient(0, 0, 270, 400)
    for (const [stop, color] of [[0, '#8da2a9'], [.34, '#d7e2e4'], [.36, '#eaf1f1'],
      [.52, '#d2ddde'], [.54, '#c0cdc9'], [1, '#829b9e']]) g.addColorStop(stop, color)
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 256, 384)
  }, 256, 384)
}

export function contactShadow() {
  return texture(ctx => {
    const g = ctx.createRadialGradient(64, 64, 0, 64, 64, 64)
    g.addColorStop(0, '#30221595')
    g.addColorStop(.55, '#30221542')
    g.addColorStop(1, '#30221500')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, 128, 128)
  }, 128, 128)
}

// 自助机的静态示意屏。与招牌一样离线绘制，不依赖网络或业务系统。
export function kioskScreen() {
  return texture(ctx => {
    const type = (text, y, size, color) => {
      ctx.fillStyle = color
      ctx.font = '600 ' + size + 'px "PingFang SC", sans-serif'
      ctx.fillText(text, 360, y)
    }
    const sky = ctx.createLinearGradient(0, 0, 0, 850)
    sky.addColorStop(0, '#103f47')
    sky.addColorStop(.6, '#347877')
    sky.addColorStop(1, '#e5cd9a')
    ctx.fillStyle = sky
    ctx.fillRect(0, 0, 720, 900)
    ctx.textAlign = 'center'
    type('住 小 叮', 99, 43, '#f3d8a6')
    type('欢迎入住', 238, 90, '#ffffff')
    type('W E L C O M E', 300, 32, '#d2e6e0')
    ctx.fillStyle = '#ffdfa3'
    ctx.beginPath()
    ctx.arc(527, 436, 72, 0, Math.PI * 2)
    ctx.fill()
    for (const [i, color] of ['#82b3a4', '#4b918c', '#1e6166', '#123e47'].entries()) {
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.moveTo(0, 900)
      for (let x = 0; x <= 720; x += 4) {
        ctx.lineTo(x, 443 + i * 60 + Math.sin(x / 142 + i * 2) * 61 + Math.cos(x / 49 + i) * 15)
      }
      ctx.lineTo(720, 900)
      ctx.fill()
    }
    for (const [i, title] of ['自助入住', '自助退房'].entries()) {
      const y = 576 + 145 * i
      ctx.fillStyle = i ? '#e2efed' : '#ffd99d'
      ctx.beginPath()
      ctx.roundRect(65, y, 590, 112, 23)
      ctx.fill()
      type(title, y + 75, 54, '#113f46')
      ctx.strokeStyle = '#275258'
      ctx.lineWidth = 7
      ctx.beginPath()
      ctx.moveTo(570, y + 38)
      ctx.lineTo(588, y + 56)
      ctx.lineTo(570, y + 74)
      ctx.stroke()
    }
  }, 720, 900)
}

export function kioskLabels() {
  return texture(ctx => {
    ctx.fillStyle = '#1d3036'
    ctx.fillRect(0, 0, 768, 88)
    ctx.fillStyle = '#fff4dd'
    ctx.textAlign = 'center'
    ctx.font = '500 44px "PingFang SC", sans-serif'
    ctx.fillText('证件读取', 183, 61)
    ctx.fillText('房卡插取', 583, 61)
  }, 768, 88)
}

export function podSigns(pods, columns) {
  const rows = Math.ceil(pods.length / columns)
  return texture(ctx => {
    ctx.fillStyle = '#143d40'
    ctx.fillRect(0, 0, columns * 192, rows * 80)
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    pods.forEach(({ pod }, index) => {
      const x = index % columns * 192, y = Math.floor(index / columns) * 80
      ctx.strokeStyle = '#d6b27b'
      ctx.lineWidth = 2
      ctx.strokeRect(x + 4, y + 4, 184, 72)
      ctx.fillStyle = '#fce6b9'
      ctx.font = '500 23px sans-serif'
      ctx.fillText(pod.id.slice(0, -3), x + 47, y + 41, 66)
      ctx.fillRect(x + 88, y + 21, 1.5, 38)
      ctx.fillStyle = '#fff8e8'
      ctx.font = 'bold 53px sans-serif'
      ctx.fillText(pod.number, x + 136, y + 42, 77)
    })
  }, columns * 192, rows * 80)
}
