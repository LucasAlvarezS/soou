import { assert, test } from 'orca/testing'
import { layout } from './graph'

const star = (n: number): [number, number][] => Array.from({ length: n - 1 }, (_, i) => [0, i + 1] as [number, number])

test('el mismo grafo da las mismas posiciones', () => {
  assert.deepEqual(layout(30, star(30), 280, 190), layout(30, star(30), 280, 190))
})

test('todo punto cae dentro del dibujo y ninguno es NaN', () => {
  for (const points of [layout(60, star(60), 280, 190), layout(2, [], 280, 190), layout(5, [[0, 0], [1, 9]], 280, 190)]) {
    for (const p of points) {
      assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y))
      assert.ok(p.x >= 0 && p.x <= 280 && p.y >= 0 && p.y <= 190, `${p.x},${p.y}`)
    }
  }
})

test('casos chicos', () => {
  assert.deepEqual(layout(0, [], 100, 100), [])
  assert.deepEqual(layout(1, [], 100, 80), [{ x: 50, y: 40 }])
})

test('los nodos enlazados quedan mas cerca que los sueltos', () => {
  const p = layout(12, [[0, 1], ...star(6).map(([a, b]) => [a + 6, b + 6] as [number, number])], 280, 190)
  const d = (a: number, b: number) => Math.hypot(p[a].x - p[b].x, p[a].y - p[b].y)
  assert.ok(d(0, 1) < d(0, 2), `${d(0, 1)} >= ${d(0, 2)}`)
})
