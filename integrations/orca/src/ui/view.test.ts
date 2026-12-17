import { assert, test } from 'orca/testing'
import { brainFixture, liveFixture } from '../fixtures'
import type { Snapshot } from '../protocol'
import { areaChart, dayLabel, sparkline } from './charts'
import { elapsed } from './format'
import { ago, compact, DEFAULT_UI, esc, renderPanel, type UiState } from './view'

function snap(over: Partial<Snapshot> = {}): Snapshot {
  return {
    at: Date.parse('2026-12-17T10:28:00'),
    configured: true,
    brain: brainFixture(),
    brainError: null,
    agents: [
      { agent: 'claude', sessions: 3, tokens: 1_250_000, messages: 80, running: 1, trend: [1, 5, 9] },
      { agent: 'codex', sessions: 1, tokens: 40_000, messages: 9, running: 0, trend: [] }
    ],
    agentsError: null,
    live: liveFixture(),
    resources: {
      at: 0,
      memory: 680 * 1024 ** 2,
      memoryHistory: [600, 650, 680].map((m) => m * 1024 ** 2),
      cpu: 24,
      cpuHistory: [10, 30, 24],
      cores: 12,
      machinePercent: 61.2,
      appMemory: 1.2 * 1024 ** 3,
      error: null
    },
    status: 'soou · sin runs en curso',
    lastSync: null,
    syncing: false,
    ...over
  }
}

const ui = (over: Partial<UiState> = {}): UiState => ({ ...DEFAULT_UI, ...over })

test('dibuja recursos, actividad, grafo, uso de agentes y la fila de sync', () => {
  const html = renderPanel(snap(), ui({ range: 7 }))
  // Tarjetas: suma de los ultimos 7 dias (4 de 1 + 3 + 7 + 10 = 24 sesiones; 4*2+23+2+25 = 58).
  for (const text of ['RAM terminales', '680 MB', 'Máq 61% · Orca 1.2 GB', 'CPU terminales', '2.0%', '0.2 de 12 núcleos', '>24<', '>58<', 'hoy 10', '320', '1.2k', '93%', 'Tocadas 7d', 'claude', '1.3M', '3 sesiones', '1 sesión', 'hace 3 min', '2 por sincronizar', '1 nota privada fuera del dibujo']) {
    assert.ok(html.includes(text), `falta «${text}»`)
  }
  // 3 muestras de RAM + 3 de CPU + 7 dias x 2 tarjetas
  assert.equal((html.match(/<g class="hit">/g) ?? []).length, 20)
  assert.match(html, /<polyline points=/) // tendencia de claude
})

test('el panel compacto ya no lista notas del sync ni repite las consultas', () => {
  const html = renderPanel(snap())
  for (const gone of ['sesion-claude-code-abc', 'nota-reciente', 'Último sync con notas', 'Actualizadas hace poco', 'Consultas al cerebro']) {
    assert.ok(!html.includes(gone), `sobra «${gone}»`)
  }
})

test('sin CLI de Orca no hay tarjetas de recursos; con error, se dice', () => {
  assert.ok(!renderPanel(snap({ resources: null })).includes('RAM terminales'))
  const failing = snap()
  failing.resources = { ...failing.resources!, error: 'orca no responde' }
  assert.match(renderPanel(failing), /RAM y CPU: orca no responde/)
})

test('el grafo colorea 3 verticales y junta el resto en "otras"', () => {
  const html = renderPanel(snap())
  assert.match(html, /<i class="v2"><\/i>ops/)
  assert.match(html, /<i class="vo"><\/i>otras <b>50<\/b>/)
  assert.ok(!html.includes('class="v3"'))
})

test('la pestaña Orquestación dibuja el mapa en vivo y su lista', () => {
  const html = renderPanel(snap(), ui({ tab: 'mapa' }))
  assert.match(html, /Orquestación · 1/)
  assert.match(html, /<svg class="map"/)
  assert.match(html, /class="node working/)
  assert.match(html, /class="node waiting/)
  assert.match(html, /animateMotion/) // particulas del agente que trabaja
  assert.match(html, /Bash · 12 s/)
  assert.match(html, /<span class="tag">\+1<\/span>/)
  assert.match(html, /run b2c3/) // el run de soou esperando decision
  assert.match(html, /espera tu decisión/)
  assert.ok(!html.includes('<ul class="rows">'))
})

test('sin agentes el mapa lo dice en vez de quedar vacio', () => {
  const brain = { ...brainFixture(), runs: [] }
  const html = renderPanel(snap({ brain, live: { at: 0, workspaces: [], error: null } }), ui({ tab: 'mapa' }))
  assert.match(html, /Ningún agente activo en Orca/)
})

test('los controles reflejan el estado: rango, pestaña y tema', () => {
  const html = renderPanel(snap(), ui({ range: 30, theme: 'dark' }))
  assert.match(html, /<button data-range="30" role="tab" aria-selected="true" class="on">/)
  assert.match(html, /<button data-tab="uso" role="tab" aria-selected="true" class="on">/)
  assert.match(html, /data-theme-next title="Tema: oscuro"/)
})

test('los nombres de notas y agentes se escapan: nada puede inyectar HTML', () => {
  const brain = brainFixture()
  brain.grafo.nodes[1].id = '<script>x</script>'
  const live = liveFixture()
  live.workspaces[0].agents[0].agent = '<img src=x onerror=alert(1)>'
  const html = renderPanel(snap({ brain, live }), ui({ tab: 'mapa' })) + renderPanel(snap({ brain }))
  assert.ok(!html.includes('<script>x</script>'))
  assert.ok(!html.includes('<img src=x'))
  assert.ok(html.includes('&#60;script&#62;'))
})

test('sin carpeta pide configurarla y no dibuja nada mas', () => {
  const html = renderPanel(snap({ configured: false, brain: null }))
  assert.match(html, /Carpeta de soou/)
  assert.ok(!html.includes('<svg class="graph"'))
  assert.ok(!html.includes('class="cards"'))
})

test('un soou sin series (anterior al plugin) no rompe el panel', () => {
  const brain = brainFixture()
  delete brain.series
  delete brain.runs
  const html = renderPanel(snap({ brain }))
  assert.ok(!html.includes('>Sesiones<'))
  assert.ok(html.includes('RAM terminales')) // los recursos vienen de Orca, no de soou
  assert.ok(!html.includes('data-range'))
  assert.match(html, /<svg class="graph"/)
})

test('errores visibles sin perder lo que si llego', () => {
  const html = renderPanel(snap({ brainError: 'soou panel falló', agents: [], agentsError: 'capability_denied', lastSync: { at: 1, ok: false, summary: 'python no está' } }))
  assert.match(html, /soou panel falló/)
  assert.match(html, /No pude leer las sesiones de Orca: capability_denied/)
  assert.match(html, /El último sync desde Orca falló: python no está/)
  assert.ok(html.includes('<svg class="graph"'))
})

test('durante un sync el boton queda deshabilitado', () => {
  assert.match(renderPanel(snap({ syncing: true })), /<button class="btn" id="sync" disabled>Sincronizando…/)
})

test('graficos: una franja por dia con su tooltip, y lineas que no se salen', () => {
  const svg = areaChart([0, 2, 5], (i, v) => `${dayLabel('2026-12-15', i)} · ${v} x`, 'serie')
  assert.equal((svg.match(/<g class="hit">/g) ?? []).length, 3)
  assert.match(svg, /<title>17 dic · 5 x<\/title>/)
  const tip = (i: number, v: number) => `${i}:${v}`
  assert.ok(!/NaN/.test(svg + areaChart([0, 0], tip, 'a') + areaChart([4], tip, 'b') + areaChart([7, 7, 7], tip, 'c', 'auto') + areaChart([], tip, 'd')))
  assert.match(sparkline([]), /class="flat"/)
  assert.ok(!/NaN/.test(sparkline([3, 3, 3])))
  assert.equal(dayLabel('2026-12-31', 1), '1 ene')
})

test('formatos', () => {
  assert.equal(esc(`a&<>"'`), 'a&#38;&#60;&#62;&#34;&#39;')
  assert.equal(compact(999), '999')
  assert.equal(compact(12_345), '12k')
  assert.equal(compact(2_500_000), '2.5M')
  const now = Date.parse('2026-12-17T12:00:00')
  assert.equal(ago(null, now), 'nunca')
  assert.equal(ago('2026-12-17T11:59:30', now), 'hace un momento')
  assert.equal(ago('2026-12-17T10:00:00', now), 'hace 2 h')
  assert.equal(ago('2026-12-14T12:00:00', now), 'hace 3 d')
  assert.equal(elapsed(now - 12_000, now), '12 s')
  assert.equal(elapsed(now - 600_000, now), '10 min')
})

test('las etiquetas del mapa quedan dentro del dibujo y no encima de su nodo', () => {
  const live = liveFixture()
  live.workspaces.push({ id: 'w2', name: 'otro', agents: [{ ...live.workspaces[0].agents[0], terminalId: 't9', agent: 'claude', tool: { name: 'trabajando largo', since: 0 } }] })
  const html = renderPanel(snap({ live }), ui({ tab: 'mapa' }))
  for (const m of html.matchAll(/<text class="lbl" x="([\d.]+)" y="[\d.]+" text-anchor="(\w+)">([^<]*)<tspan class="det"[^>]*>([^<]*)</g)) {
    const [, xs, anchor, name, detail] = m
    const x = Number(xs)
    const w = Math.max(name.length * 5, detail.length * 4.6)
    const left = anchor === 'end' ? x - w : anchor === 'middle' ? x - w / 2 : x
    assert.ok(left >= 2 && left + w <= 318 && Number(m[0].match(/y="([\d.]+)"/)![1]) <= 200, `${name} se sale: ${left}..${left + w}`)
  }
})

test('la fila de sync: forma corta y sin el total cuando hay pendientes (cabe junto al boton)', () => {
  const brain = brainFixture()
  brain.sync.ultimo = '2026-12-17T10:27:50'
  const busy = renderPanel(snap({ brain }))
  assert.match(busy, /<b>ahora<\/b><\/span><em class="badge warn"[^>]*>2 por sincronizar<\/em>/)
  brain.sync.sesiones.pendientes = 0
  assert.match(renderPanel(snap({ brain })), /<b>ahora<\/b> · 120 sesiones<\/span>/)
})

test('lo que espera la IA no se muestra como pendiente de sincronizar', () => {
  const brain = brainFixture()
  brain.sync.sesiones = { ...brain.sync.sesiones, pendientes: 0, sin_ia: 2 }
  const html = renderPanel(snap({ brain }))
  assert.ok(!html.includes('badge warn'))
  assert.match(html, /<em class="badge" title="Ya sincronizadas[^"]*">2 sin IA<\/em>/)
  assert.match(html, /2 esperan la destilación con IA/)
})

test('los nodos del grafo son botones; elegir uno marca vecinos y muestra su ficha', () => {
  const plain = renderPanel(snap())
  assert.equal((plain.match(/<circle class="[^"]*" data-i="\d+" tabindex="0" role="button"/g) ?? []).length, 3)
  assert.ok(!plain.includes('class="ncard"'))
  const loading = renderPanel(snap(), ui({ selected: 'proyecto-demo' }))
  assert.match(loading, /<svg class="graph focus"/)
  assert.match(loading, /class="v1 sel" data-i="0"/)
  assert.match(loading, /class="v0 nb" data-i="2"/)
  assert.match(loading, /<line data-a="0" data-b="1" class="on"/)
  assert.match(loading, /Cargando…/)
  const card = {
    name: 'proyecto-demo', encontrada: true as const, type: 'project', vert: 'core', updated: '2026-11-04',
    extracto: 'Proyecto <b>core</b>', salen: ['vert-demo'], entran: ['a', 'b', 'c', 'd', 'e', 'f'], total_salen: 1, total_entran: 40
  }
  const full = renderPanel(snap(), ui({ selected: 'proyecto-demo' }), null, { card, error: null })
  assert.match(full, /core · project · 41 enlaces · 2026-11-04/)
  assert.match(full, /Proyecto &#60;b&#62;core&#60;\/b&#62;/)
  assert.match(full, /<button class="chip" data-note="vert-demo">vert-demo<\/button>/)
  assert.match(full, /<span class="more">\+37<\/span>/) // 3 chips de 40
  assert.ok(!full.includes('data-note="d"'))
  assert.match(full, /data-close/)
  // Va dentro de las tarjetas de arriba, no sobre el grafo.
  assert.match(full, /<div class="cards">.*<div class="ncard">.*<\/div><section>/s)
  assert.ok(!/<div class="graphwrap"><div class="ncard"/.test(full))
})

test('sin tarjetas arriba, la ficha va sobre el grafo', () => {
  const brain = brainFixture()
  delete brain.series
  const html = renderPanel(snap({ brain, resources: null }), ui({ selected: 'proyecto-demo' }))
  assert.match(html, /<div class="graphwrap"><div class="ncard"/)
  assert.ok(!html.includes('class="cards"'))
})

test('una nota privada se elige pero no muestra contenido', () => {
  const html = renderPanel(snap(), ui({ selected: 'x' }), null, { card: { name: 'x', encontrada: false }, error: null })
  assert.match(html, /Nota privada o inexistente: sin contenido/)
  assert.ok(!html.includes('class="ex"'))
})

test('en el mapa los agentes de Orca llevan su terminal y los workspaces su id; los pasos de run no', () => {
  const html = renderPanel(snap(), ui({ tab: 'mapa' }))
  assert.match(html, /class="node working go"[^>]*data-terminal="term_1" tabindex="0" role="button"/)
  assert.match(html, /<g class="go" data-workspace="w1"/)
  assert.match(html, /clic: ir a su terminal/)
  assert.equal((html.match(/data-terminal=/g) ?? []).length, 2) // claude y codex; el run b2c3 no
})
