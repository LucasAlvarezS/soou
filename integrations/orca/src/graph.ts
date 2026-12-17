// Layout de fuerzas (Fruchterman-Reingold) para el grafo chico del panel. Determinista: el mismo
// grafo da las mismas posiciones, asi el dibujo no salta cada vez que el panel se refresca.

export type Point = { x: number; y: number }

export function layout(count: number, edges: readonly (readonly [number, number])[], width: number, height: number, iterations = 250): Point[] {
  if (count === 0) return []
  const cx = width / 2
  const cy = height / 2
  if (count === 1) return [{ x: cx, y: cy }]
  // Arranque en espiral: sin azar, y sin dos nodos en el mismo punto.
  const pos: Point[] = Array.from({ length: count }, (_, i) => {
    const angle = i * 2.399963 // angulo aureo
    const radius = Math.sqrt((i + 0.5) / count) * Math.min(width, height) * 0.45
    return { x: cx + Math.cos(angle) * radius, y: cy + Math.sin(angle) * radius }
  })
  const k = Math.sqrt((width * height) / count) * 0.75
  let temperature = Math.min(width, height) / 8
  const cooling = temperature / (iterations + 1)
  const gravity = k * 0.05
  const valid = edges.filter(([a, b]) => a !== b && a >= 0 && b >= 0 && a < count && b < count)

  for (let step = 0; step < iterations; step++) {
    const disp: Point[] = pos.map(() => ({ x: 0, y: 0 }))
    for (let i = 0; i < count; i++) {
      for (let j = i + 1; j < count; j++) {
        const dx = pos[i].x - pos[j].x
        const dy = pos[i].y - pos[j].y
        const dist = Math.max(0.01, Math.hypot(dx, dy))
        const force = (k * k) / dist
        disp[i].x += (dx / dist) * force
        disp[i].y += (dy / dist) * force
        disp[j].x -= (dx / dist) * force
        disp[j].y -= (dy / dist) * force
      }
    }
    for (const [a, b] of valid) {
      const dx = pos[a].x - pos[b].x
      const dy = pos[a].y - pos[b].y
      const dist = Math.max(0.01, Math.hypot(dx, dy))
      const force = (dist * dist) / k
      disp[a].x -= (dx / dist) * force
      disp[a].y -= (dy / dist) * force
      disp[b].x += (dx / dist) * force
      disp[b].y += (dy / dist) * force
    }
    for (let i = 0; i < count; i++) {
      // La gravedad hacia el centro evita que un nodo suelto (sin enlaces dentro del dibujo) se aleje
      // y deje al resto apretado en un rincon al escalar.
      disp[i].x += (cx - pos[i].x) * gravity
      disp[i].y += (cy - pos[i].y) * gravity
      const len = Math.max(0.01, Math.hypot(disp[i].x, disp[i].y))
      const move = Math.min(len, temperature)
      pos[i].x += (disp[i].x / len) * move
      pos[i].y += (disp[i].y / len) * move
    }
    temperature = Math.max(0.5, temperature - cooling)
  }
  return fit(pos, width, height, 10)
}

/** Escala y centra los puntos dentro del rectangulo, con un margen. */
function fit(points: Point[], width: number, height: number, margin: number): Point[] {
  const xs = points.map((p) => p.x)
  const ys = points.map((p) => p.y)
  const minX = Math.min(...xs)
  const minY = Math.min(...ys)
  const spanX = Math.max(1e-6, Math.max(...xs) - minX)
  const spanY = Math.max(1e-6, Math.max(...ys) - minY)
  const scale = Math.min((width - 2 * margin) / spanX, (height - 2 * margin) / spanY)
  const offX = (width - spanX * scale) / 2
  const offY = (height - spanY * scale) / 2
  return points.map((p) => ({ x: offX + (p.x - minX) * scale, y: offY + (p.y - minY) * scale }))
}
