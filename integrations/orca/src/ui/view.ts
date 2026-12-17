// Dibuja el panel como HTML a partir de la foto del worker. Puro: se prueba sin navegador.
// Todo texto que viene de soou o de Orca pasa por `esc`. Sigue el diseño de la app de soou:
// etiquetas en mono mayusculas, divisores finos en vez de tarjetas pesadas, acento rojo.
import { layout } from '../graph'
import type { AgentUsage, BrainSummary, Live, NoteCard, Resources, Snapshot } from '../protocol'
import { areaChart, dayLabel, sparkline } from './charts'
import { ago, bytes, compact, esc, plural } from './format'
import { liveList, orchestrationMap, STATE_LABEL } from './map'

export { ago, compact, esc } from './format'

export const GRAPH_W = 300
export const GRAPH_H = 135
/** Verticales con color propio; el resto va en gris como "otras" (3 colores se distinguen entre si). */
const COLORED_VERTICALS = 3

export type Range = 7 | 14 | 30
export type Tab = 'uso' | 'mapa'
export type Theme = 'auto' | 'light' | 'dark'
export type UiState = { range: Range; tab: Tab; theme: Theme; selected?: string | null }
export const DEFAULT_UI: UiState = { range: 14, tab: 'uso', theme: 'auto', selected: null }

/** Lo que el panel sabe de la nota elegida: su ficha, si llego, o el error al pedirla. */
export type NoteState = { card: NoteCard | null; error: string | null }

const THEME_LABEL: Record<Theme, string> = { auto: 'Tema: como Orca', light: 'Tema: claro', dark: 'Tema: oscuro' }
const THEME_ICON: Record<Theme, string> = {
  auto: '<path d="M8 2a6 6 0 1 0 0 12z" fill="currentColor"/><circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  light: '<circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  dark: '<path d="M12.5 10.2A5.5 5.5 0 0 1 5.8 3.5a5.5 5.5 0 1 0 6.7 6.7z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/>'
}

function segmented(name: string, options: [string, string][], current: string): string {
  return `<div class="seg" role="tablist">${options
    .map(([value, text]) => `<button data-${name}="${value}" role="tab" aria-selected="${value === current}"${value === current ? ' class="on"' : ''}>${esc(text)}</button>`)
    .join('')}</div>`
}

function header(ui: UiState, withRange: boolean): string {
  const range = withRange ? segmented('range', [['7', '7d'], ['14', '14d'], ['30', '30d']], String(ui.range)) : ''
  return `<div class="top"><div class="brand">soou<span>cerebro</span></div><div class="tools">${range}<button class="icon" data-theme-next title="${esc(THEME_LABEL[ui.theme])}" aria-label="${esc(THEME_LABEL[ui.theme])}"><svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true">${THEME_ICON[ui.theme]}</svg></button></div></div>`
}

function heading(title: string, aside = ''): string {
  return `<div class="h"><h2>${esc(title)}</h2>${aside}</div>`
}

function card(label: string, value: string, meta: string, chart: string): string {
  return `<div class="card"><div class="k">${esc(label)}</div><div class="v">${esc(value)}</div><div class="m">${meta}</div>${chart}</div>`
}

/** RAM y CPU de las terminales, como las tarjetas de Mimamori. */
function resourceCards(r: Resources | null): string {
  if (!r) return ''
  const samples = (unit: (v: number) => string) => (i: number, v: number) => `${unit(v)} · muestra ${i + 1}`
  const ram = card(
    'RAM terminales',
    bytes(r.memory),
    `Máq ${Math.round(r.machinePercent)}% · Orca ${esc(bytes(r.appMemory))}`,
    areaChart(r.memoryHistory, samples(bytes), `RAM de las terminales, ${r.memoryHistory.length} muestras`, 'auto')
  )
  const machineCpu = r.cpu / r.cores
  const cpu = card(
    'CPU terminales',
    `${machineCpu.toFixed(1)}%`,
    `${(r.cpu / 100).toFixed(1)} de ${r.cores} núcleos`,
    areaChart(r.cpuHistory.map((v) => v / r.cores), samples((v) => `${v.toFixed(1)}%`), `CPU de las terminales, ${r.cpuHistory.length} muestras`)
  )
  return ram + cpu
}

/** Sesiones y consultas por dia en el rango elegido. */
function activityCards(brain: BrainSummary, ui: UiState): string {
  const s = brain.series
  if (!s) return ''
  const take = Math.min(ui.range, s.dias)
  const offset = s.dias - take
  const make = (label: string, values: number[], one: string, many: string) => {
    const slice = values.slice(offset)
    const total = slice.reduce((a, b) => a + b, 0)
    const today = slice[slice.length - 1] ?? 0
    return card(
      label,
      compact(total),
      `hoy ${today} · ${(total / take).toFixed(1)}/día`,
      areaChart(slice, (i, v) => `${dayLabel(s.desde, offset + i)} · ${plural(v, one, many)}`, `${label} por día, del ${dayLabel(s.desde, offset)} al ${dayLabel(s.desde, s.dias - 1)}`)
    )
  }
  return make('Sesiones', s.sesiones, 'sesión', 'sesiones') + make('Consultas', s.consultas, 'consulta', 'consultas')
}

/** Las tarjetas de arriba. Con una nota elegida, su ficha va encima de ellas: asi el grafo
 *  queda a la vista con la nota y sus vecinos resaltados, y el panel no cambia de alto. */
function cards(snapshot: Snapshot, ui: UiState, note?: NoteState): string {
  const html = resourceCards(snapshot.resources) + (snapshot.brain ? activityCards(snapshot.brain, ui) : '')
  const error = snapshot.resources?.error ? `<p class="warn">RAM y CPU: ${esc(snapshot.resources.error)}</p>` : ''
  const overlay = html && ui.selected && snapshot.brain ? noteOverlay(snapshot.brain, ui.selected, note) : ''
  return html ? `<div class="cards">${html}${overlay}</div>${error}` : error
}

function hasCards(snapshot: Snapshot): boolean {
  return Boolean(snapshot.resources || snapshot.brain?.series)
}

function ledger(brain: BrainSummary, ui: UiState): string {
  const c = brain.cerebro
  const touched = brain.series ? brain.series.notas.slice(-ui.range).reduce((a, b) => a + b, 0) : null
  const cells: [string, string][] = [
    ['Notas', compact(c.notas)],
    ['Enlaces', compact(c.aristas)],
    ['Cobertura', `${c.cobertura}%`]
  ]
  if (touched !== null) cells.push([`Tocadas ${ui.range}d`, compact(touched)])
  return `<div class="ledger">${cells.map(([k, v]) => `<div class="metric"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div></div>`).join('')}</div>`
}

/** Vecinos de cada nodo del grafo, por indice. */
export function neighbors(brain: BrainSummary): number[][] {
  const out: number[][] = brain.grafo.nodes.map(() => [])
  for (const [a, b] of brain.grafo.edges) {
    if (out[a] && out[b]) {
      out[a].push(b)
      out[b].push(a)
    }
  }
  return out
}

/** Chips por grupo en la ficha: con 3 entran siempre en dos filas, con su "+N"; el resto va como "+N". */
const CHIPS = 3

function chips(names: string[], total: number): string {
  const shown = names.slice(0, CHIPS)
  const more = total > shown.length ? `<span class="more">+${total - shown.length}</span>` : ''
  return shown.map((n) => `<button class="chip" data-note="${esc(n)}">${esc(n)}</button>`).join('') + more
}

/** La ficha sobre el grafo: lo que ya se sabe por el grafo y, cuando llega, el extracto. */
export function noteOverlay(brain: BrainSummary, name: string, note: NoteState | undefined): string {
  const node = brain.grafo.nodes.find((n) => n.id === name)
  const close = '<button class="x" data-close aria-label="Cerrar">×</button>'
  const head = `<div class="ncard-h"><b title="${esc(name)}">${esc(name)}</b>${close}</div>`
  const card = note?.card
  if (card && !card.encontrada) return `<div class="ncard">${head}<p class="muted">Nota privada o inexistente: sin contenido.</p></div>`
  const meta = card?.encontrada
    ? `${esc(card.vert)} · ${esc(card.type)} · ${plural(card.total_salen + card.total_entran, 'enlace', 'enlaces')}${card.updated ? ` · ${esc(card.updated)}` : ''}`
    : node
      ? `${esc(node.vert)} · ${plural(node.deg, 'enlace', 'enlaces')} en el dibujo`
      : ''
  const body = card?.encontrada
    ? `<p class="ex">${esc(card.extracto) || '<span class="muted">Sin texto.</span>'}</p>${card.salen.length ? `<div class="nl"><span>enlaza</span>${chips(card.salen, card.total_salen)}</div>` : ''}${card.entran.length ? `<div class="nl"><span>citada</span>${chips(card.entran, card.total_entran)}</div>` : ''}`
    : note?.error
      ? `<p class="warn">${esc(note.error)}</p>`
      : '<p class="muted">Cargando…</p>'
  return `<div class="ncard"${node ? '' : ' data-outside'}>${head}<div class="nm">${meta}</div>${body}</div>`
}

/** `note` se pasa solo cuando la ficha va sobre el grafo (no hay tarjetas arriba que tapar). */
export function graphSvg(brain: BrainSummary, selected: string | null = null, note?: NoteState, overlayHere = false): string {
  const { nodes, edges } = brain.grafo
  if (nodes.length === 0) return '<p class="muted">Todavía no hay notas enlazadas.</p>'
  const sel = selected ? nodes.findIndex((n) => n.id === selected) : -1
  const near = new Set(sel >= 0 ? neighbors(brain)[sel] : [])
  const slot = new Map(brain.cerebro.verticales.slice(0, COLORED_VERTICALS).map(([name], i) => [name, i]))
  const points = layout(nodes.length, edges, GRAPH_W, GRAPH_H)
  const maxDeg = Math.max(...nodes.map((n) => n.deg), 1)
  const lines = edges
    .filter(([a, b]) => points[a] && points[b])
    .map(([a, b]) => `<line data-a="${a}" data-b="${b}"${a === sel || b === sel ? ' class="on"' : ''} x1="${points[a].x.toFixed(1)}" y1="${points[a].y.toFixed(1)}" x2="${points[b].x.toFixed(1)}" y2="${points[b].y.toFixed(1)}"/>`)
    .join('')
  const dots = nodes
    .map((node, i) => {
      const r = 2.2 + 4 * Math.sqrt(node.deg / maxDeg)
      const s = slot.get(node.vert)
      const mark = i === sel ? ' sel' : near.has(i) ? ' nb' : ''
      return `<circle class="${s === undefined ? 'vo' : `v${s}`}${mark}" data-i="${i}" tabindex="0" role="button" cx="${points[i].x.toFixed(1)}" cy="${points[i].y.toFixed(1)}" r="${r.toFixed(1)}"><title>${esc(node.id)} · ${esc(node.vert)} · ${plural(node.deg, 'enlace', 'enlaces')}</title></circle>`
    })
    .join('')
  const rest = brain.cerebro.verticales.slice(COLORED_VERTICALS).reduce((a, [, n]) => a + n, 0)
  const legend =
    brain.cerebro.verticales
      .slice(0, COLORED_VERTICALS)
      .map(([name, count], i) => `<span><i class="v${i}"></i>${esc(name)} <b>${count}</b></span>`)
      .join('') + (rest > 0 ? `<span><i class="vo"></i>otras <b>${rest}</b></span>` : '')
  const overlay = selected && overlayHere ? noteOverlay(brain, selected, note) : ''
  return `<div class="graphwrap">${overlay}<svg class="graph${sel >= 0 ? ' focus' : ''}" viewBox="0 0 ${GRAPH_W} ${GRAPH_H}" role="img" aria-label="Los ${nodes.length} nodos más conectados del cerebro"><g class="edges">${lines}</g><g>${dots}</g></svg></div><div class="legend">${legend}</div>`
}

function brainSection(brain: BrainSummary, ui: UiState, note?: NoteState, overlayHere = false): string {
  const foot = brain.cerebro.privadas ? `<p class="foot">${plural(brain.cerebro.privadas, 'nota privada', 'notas privadas')} fuera del dibujo</p>` : ''
  return `<section>${heading('Grafo', `<span class="aside">${brain.grafo.nodes.length} más conectados · clic: ficha</span>`)}${ledger(brain, ui)}${graphSvg(brain, ui.selected ?? null, note, overlayHere)}${foot}</section>`
}

function usage(agents: AgentUsage[], error: string | null): string {
  let body: string
  if (error) body = `<p class="warn">No pude leer las sesiones de Orca: ${esc(error)}</p>`
  else if (agents.length === 0) body = '<p class="muted">Ningún agente en las últimas 24 h.</p>'
  else {
    body = `<ul class="rows">${agents
      .map(
        (a) =>
          `<li class="row${a.running ? ' live' : ''}"><i class="dot ${a.running ? 'working' : 'done'}"></i><div class="who"><b>${esc(a.agent)}</b><span>${plural(a.sessions, 'sesión', 'sesiones')} · ${compact(a.messages)} msj</span></div>${sparkline(a.trend)}<div class="num"><b>${compact(a.tokens)}</b><span>tokens</span></div></li>`
      )
      .join('')}</ul>`
  }
  return body
}

export function mapBody(live: Live, brain: BrainSummary | null, now: number): string {
  const runs = brain?.runs ?? []
  const legend = (['working', 'waiting', 'done'] as const).map((s) => `<span><i class="dot ${s}"></i>${STATE_LABEL[s]}</span>`).join('')
  const error = live.error ? `<p class="warn">No pude leer los agentes en vivo: ${esc(live.error)}</p>` : ''
  return `${error}<div class="mapwrap">${orchestrationMap(live, runs, now)}</div><div class="legend">${legend}<span><i class="flow read"></i>lee</span><span><i class="flow learn"></i>aprende</span></div>${liveList(live, runs, now)}`
}

function agentsSection(snapshot: Snapshot, ui: UiState): string {
  const live = snapshot.live.workspaces.reduce((a, w) => a + w.agents.filter((x) => x.state === 'working').length, 0)
  const tabs = segmented('tab', [['uso', 'Uso · 24 h'], ['mapa', `Orquestación${live ? ` · ${live}` : ''}`]], ui.tab)
  const body = ui.tab === 'mapa' ? `<div id="map">${mapBody(snapshot.live, snapshot.brain, snapshot.at)}</div>` : usage(snapshot.agents, snapshot.agentsError)
  return `<section>${heading('Agentes', tabs)}${body}</section>`
}

/** Una sola fila: cuando fue el ultimo sync, las sesiones y el boton. */
function syncSection(snapshot: Snapshot, brain: BrainSummary): string {
  const s = brain.sync
  const last = snapshot.lastSync
  const button = `<button class="btn" id="sync" ${snapshot.syncing ? 'disabled' : ''}>${snapshot.syncing ? 'Sincronizando…' : 'Sincronizar'}</button>`
  // Solo lo que el boton resuelve es "pendiente"; lo que espera la IA va aparte y sin alarma.
  const pending = s.sesiones.pendientes
    ? `<em class="badge warn" title="Sin procesar: las procesa Sincronizar">${plural(s.sesiones.pendientes, 'por sincronizar', 'por sincronizar')}</em>`
    : s.sesiones.sin_ia
      ? `<em class="badge" title="Ya sincronizadas. Esperan la destilación con IA (soou distill, o al cerrar la sesión); Sincronizar no la hace.">${s.sesiones.sin_ia} sin IA</em>`
      : ''
  const failed = last && !last.ok ? `<p class="warn">El último sync desde Orca falló: ${esc(last.summary)}</p>` : ''
  const title = `${plural(s.sesiones.total, 'sesión', 'sesiones')} · Claude Code ${s.sesiones.claude_code} · Codex ${s.sesiones.codex}${s.sesiones.sin_ia ? ` · ${s.sesiones.sin_ia} esperan la destilación con IA` : ''}`
  // Forma corta: la fila comparte el ancho con el badge y el boton.
  const when = ago(s.ultimo, snapshot.at).replace('hace un momento', 'ahora')
  const sessions = s.sesiones.pendientes || s.sesiones.sin_ia ? '' : ` · ${plural(s.sesiones.total, 'sesión', 'sesiones')}`
  return `<section class="syncrow"><div class="syncinfo"><h2>Sync</h2><span class="when" title="${esc(title)}"><b>${esc(when)}</b>${sessions}</span>${pending}</div>${button}</section>${failed}`
}

export function renderPanel(snapshot: Snapshot | null, ui: UiState = DEFAULT_UI, error: string | null = null, note?: NoteState): string {
  const hasSeries = Boolean(snapshot?.brain?.series)
  const top = header(ui, hasSeries)
  if (error && !snapshot) return `${top}<p class="warn">${esc(error)}</p>`
  if (!snapshot) return `${top}<p class="muted">Cargando…</p>`
  if (!snapshot.configured) {
    return `${top}<section><p>Configura <b>Carpeta de soou</b> en Settings → Plugins → soou: la carpeta que contiene <code>soou.py</code>.</p></section>`
  }
  const status = snapshot.status ? `<div class="status"><i class="dot ${/espera tu decisi/i.test(snapshot.status) ? 'waiting' : /destilando|orquestando/i.test(snapshot.status) ? 'working' : 'done'}"></i>${esc(snapshot.status.replace(/^soou\s*·\s*/, ''))}</div>` : ''
  const brainError = snapshot.brainError ? `<p class="warn">${esc(snapshot.brainError)}</p>` : ''
  const brain = snapshot.brain
  if (!brain) return top + status + brainError + cards(snapshot, ui, note) + agentsSection(snapshot, ui)
  return top + status + brainError + cards(snapshot, ui, note) + brainSection(brain, ui, note, !hasCards(snapshot)) + agentsSection(snapshot, ui) + syncSection(snapshot, brain)
}
