export function createMiniMap(canvas, plan, enter) {
  const base = document.createElement('canvas')
  base.width = canvas.width = 440
  base.height = canvas.height = 320
  const { cx, cy, width, depth } = plan.box
  const scale = Math.min(404 / width, 284 / depth)
  const sx = x => 220 + (x - cx) * scale
  const sy = y => 160 - (y - cy) * scale
  const ctx = base.getContext('2d')
  const marker = canvas.getContext('2d')
  function path(areas) {
    const p = new Path2D()
    for (const rings of areas) for (const ring of rings) {
      p.moveTo(sx(ring[0][0]), sy(ring[0][1]))
      for (const [x, y] of ring) p.lineTo(sx(x), sy(y))
      p.closePath()
    }
    return p
  }
  for (const [areas, color] of [[plan.boundary, '#d4dadf'], [plan.corridor, '#fdfefe'],
    [plan.fixed, '#788793'], [plan.columns, '#788793'], [plan.forbidden, '#cc8d79']]) {
    ctx.fillStyle = color
    ctx.fill(path(areas), 'evenodd')
  }
  const paths = new Map()
  for (const room of plan.destinations) {
    const p = path(room.envelope)
    paths.set(room, p)
    ctx.fillStyle = ({ reception: '#e6ba84', kiosk: '#196a66', toilet: '#9db7dc' })[room.kind] || '#b5c8cd'
    ctx.strokeStyle = '#748992'
    ctx.fill(p, 'evenodd')
    ctx.stroke(p)
  }
  function draw(position, room) {
    marker.clearRect(0, 0, canvas.width, canvas.height)
    marker.drawImage(base, 0, 0)
    if (room) {
      marker.fillStyle = '#769df3'
      marker.fill(paths.get(room), 'evenodd')
    }
    marker.save()
    marker.translate(sx(position.x), sy(position.y))
    marker.rotate(position.yaw)
    marker.fillStyle = '#326be950'
    marker.beginPath()
    marker.moveTo(0, 0)
    marker.arc(0, 0, 40, -2.25, -.89)
    marker.fill()
    marker.fillStyle = '#2258e0'
    marker.strokeStyle = '#fff'
    marker.lineWidth = 3
    marker.beginPath()
    marker.arc(0, 0, 7.5, 0, Math.PI * 2)
    marker.fill()
    marker.stroke()
    marker.restore()
  }
  function jump(event) {
    const rect = canvas.getBoundingClientRect()
    const x = cx + ((event.clientX - rect.left) / rect.width * 440 - 220) / scale
    const y = cy - ((event.clientY - rect.top) / rect.height * 320 - 160) / scale
    const room = plan.destinationAt(x, y)
    if (room?.entry) enter(room)
  }
  canvas.addEventListener('click', jump)
  return { draw, dispose: () => canvas.removeEventListener('click', jump) }
}
