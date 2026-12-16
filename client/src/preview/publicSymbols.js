// 俯视图与三维模型共用家具外包尺寸及旋转方向。缩远后保留洁具和台面的轮廓。
export function drawPublicSymbols(ctx, place, scale) {
  const detail = scale >= 24
  const line = '#697d87', white = '#fffefa', teal = '#426569', wood = '#bf916a'
  function rect(x, z, w, d, color, stroke = line, r = 0) {
    ctx.beginPath()
    ctx.roundRect(x - w / 2, z - d / 2, w, d, r)
    ctx.fillStyle = color
    ctx.fill()
    if (stroke) { ctx.strokeStyle = stroke; ctx.stroke() }
  }
  function oval(x, z, w, d, color, stroke = line) {
    ctx.beginPath()
    ctx.ellipse(x, z, w / 2, d / 2, 0, 0, 2 * Math.PI)
    ctx.fillStyle = color
    ctx.fill()
    if (stroke) { ctx.strokeStyle = stroke; ctx.stroke() }
  }
  ctx.save()
  ctx.lineWidth = Math.max(.018, .65 / scale)
  for (const { kind, x, y, w, d, angle, stations, sinks } of place.items) {
    ctx.save()
    ctx.translate(x, y)
    ctx.rotate(angle)
    ctx.scale(1, -1)
    if (kind === 'partition' || kind === 'backdrop') {
      rect(0, 0, w, d, kind === 'partition' ? '#91a8ac' : wood)
    } else if (kind === 'counter') {
      rect(0, 0, w, d, '#f3e5d7', '#8f694c', .08)
      rect(0, .24, w, .28, white, '#ae865a', .06)
      for (const u of stations) {
        rect(u, -.045, .59, .1, '#304349', null, .03)
        if (!detail) continue
        rect(u, -.245, .39, .125, '#52636c', null, .02)
        oval(u + .29, -.24, .072, .12, '#52636c', null)
      }
      if (detail) oval(w / 2 - .32, .22, .155, .155, '#e5b059', '#997145')
    } else if (kind === 'kiosk') {
      rect(0, 0, w, d, '#fdfbf4', '#456467', .085)
      rect(0, -.056, .595, .28, '#23373d', null, .044)
      rect(0, .046, .48, .067, '#5ad1c2', null, .016)
      rect(-.13, .18, .225, .124, teal, null, .025)
      rect(.138, .161, .171, .062, '#35484e', null)
      rect(.138, .206, .139, .052, '#d3ab66', null)
    } else if (kind === 'chair') {
      rect(0, 0, .5, .5, teal, line, .12)
      rect(0, -.215, .52, .12, '#294749', null, .05)
    } else if (kind === 'plant') {
      oval(0, 0, .43, .43, '#97785b')
      for (let i = 0; i < 9; i++) {
        ctx.rotate(2.4)
        oval(0, .17, .16, .42, i % 2 ? '#769974' : '#48775f', null)
      }
    } else if (kind === 'stall') {
      rect(0, 0, w, d, '#ebf2f4')
      const top = -d / 2
      rect(0, top + .18, .43, .20, white, line, .055)
      oval(0, top + .52, .416, .56, white)
      if (detail) oval(0, top + .52, .27, .388, '#dee8ed', '#9aadba')
      rect(-w / 2 + .095, d / 2 - .405, .06, .74, teal, null)
      rect(w / 2 - .10, d / 2 - .03, .20, .06, teal, null)
      if (detail) {
        ctx.beginPath()
        ctx.arc(-w / 2 + .095, d / 2 - .035, .74, -Math.PI / 2, 0)
        ctx.strokeStyle = '#b4c4ca'
        ctx.stroke()
      }
    } else if (kind === 'vanity') {
      rect(0, 0, w, d, '#c1d3d5', line, .035)
      for (let i = 0; i < sinks; i++) {
        const u = ((i + .5) / sinks - .5) * w
        oval(u, .055, .59, .41, white)
        rect(u, -.165, .056, .19, '#596e76', null)
        if (detail) oval(u, .055, .055, .055, line, null)
      }
    }
    ctx.restore()
  }
  if (place.kiosk && detail) {
    ctx.translate(...place.kiosk.label)
    ctx.scale(1, -1)
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillStyle = '#165958'
    ctx.font = `500 ${Math.min(12 / scale, .32)}px "PingFang SC", sans-serif`
    ctx.fillText('自助机', 0, 0)
  }
  ctx.restore()
}
