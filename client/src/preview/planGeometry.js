// 所有平面计算沿用 CAD 的米制坐标。只有渲染时才把 (x, y) 转成 (x, 高度, -y)。
export function polygons(geometry) {
  if (geometry?.type === 'Polygon' && geometry.coordinates[0]?.length) return [geometry.coordinates]
  if (geometry?.type === 'MultiPolygon') return geometry.coordinates.filter(p => p[0]?.length)
  return []
}

export function bounds(areas) {
  let x = Infinity, y = Infinity, right = -Infinity, top = -Infinity
  for (const [ring] of areas) for (const [a, b] of ring) {
    x = Math.min(x, a)
    y = Math.min(y, b)
    right = Math.max(right, a)
    top = Math.max(top, b)
  }
  return { x, y, right, top, width: right - x, depth: top - y, cx: (x + right) / 2, cy: (y + top) / 2 }
}

// 用同一组墙体多边形做渲染和碰撞。奇偶规则保留内洞，半径检查避免视点紧贴墙面。
export function contains(rings, x, y) {
  let inside = false
  for (const ring of rings) for (let i = 1; i < ring.length; i++) {
    const [ax, ay] = ring[i - 1], [bx, by] = ring[i]
    if ((ay > y) !== (by > y) && x < ax + (bx - ax) * (y - ay) / (by - ay)) inside = !inside
  }
  return inside
}
