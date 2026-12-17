// Mapa de orquestacion en vivo: soou al centro, cada workspace de Orca alrededor con sus agentes,
// la herramienta que estan usando y sus subagentes; los runs de soou con sus pasos. Un agente que
// trabaja muestra particulas en su enlace con soou (azul lee del cerebro, verde aprende), como el
// canal de flujo de la app de escritorio. Puro: devuelve SVG y una lista de texto equivalente.
import type { AgentState, Live, SoouRun } from '../protocol'
import { elapsed, esc, plural } from './format'

export const MAP_W = 320
export const MAP_H = 184
const CX = MAP_W / 2
const CY = MAP_H / 2
const R_GROUP = 38
const R_AGENT = 64
const MARGIN = 12

/** Estado de un nodo del mapa: los de Orca y los de los pasos de un run de soou. */
export type NodeState = 'working' | 'waiting' | 'done' | 'idle' | 'failed'

export const STATE_LABEL: Record<NodeState, string> = {
  working: 'trabajando',
  waiting: 'espera',
  done: 'listo',
  idle: 'pendiente',
  failed: 'falló'
}

export function fromAgent(state: AgentState): NodeState {
  return state === 'working' ? 'working' : state === 'done' ? 'done' : 'waiting'
}

export function fromStep(estado: string): NodeState {
  if (estado === 'corriendo') return 'working'
  if (estado === 'ok') return 'done'
  if (estado === 'fallo') return 'failed'
  return 'idle'
}

type Leaf = { name: string; detail: string; state: NodeState; subagents: { label: string; since: number }[]; title: string; terminalId?: string }
type Group = { kind: 'workspace' | 'run'; label: string; title: string; leaves: Leaf[]; workspaceId?: string }

/** Los grupos del mapa: workspaces de Orca y runs de soou. */
export function groupsFor(live: Live, runs: readonly SoouRun[], now: number): Group[] {
  const groups: Group[] = live.workspaces.map((workspace) => ({
    kind: 'workspace',
    workspaceId: workspace.id,
    label: workspace.name,
    title: workspace.name,
    leaves: workspace.agents.map((agent) => ({
      name: agent.agent,
      terminalId: agent.terminalId,
      detail: agent.tool ? `${agent.tool.name} · ${elapsed(agent.tool.since, now)}` : `${STATE_LABEL[fromAgent(agent.state)]} · ${elapsed(agent.since, now)}`,
      state: fromAgent(agent.state),
      subagents: agent.subagents,
      title: [agent.title, agent.task].filter(Boolean).join(' — ')
    }))
  }))
  for (const run of runs) {
    const leaves: Leaf[] =
      run.pasos.length > 0
        ? run.pasos.map((step, i) => ({
            name: step.agente || run.agente || `paso ${i + 1}`,
            detail: `${i + 1}. ${step.sub}`,
            state: fromStep(step.estado),
            subagents: [],
            title: step.sub
          }))
        : [
            {
              name: run.agente || 'soou',
              detail: run.estado === 'decision' ? 'espera tu decisión' : run.fase,
              state: run.estado === 'decision' ? 'waiting' : run.estado === 'corriendo' ? 'working' : 'idle',
              subagents: [],
              title: run.tarea
            }
          ]
    groups.push({ kind: 'run', label: `run ${run.id}`, title: run.tarea, leaves })
  }
  return groups
}

type Point = { x: number; y: number }

function polar(angle: number, radius: number): Point {
  return {
    x: Math.min(MAP_W - MARGIN, Math.max(MARGIN, CX + Math.cos(angle) * radius)),
    y: Math.min(MAP_H - MARGIN, Math.max(MARGIN, CY + Math.sin(angle) * radius))
  }
}

function anchor(angle: number): { anchor: string; dx: number; dy: number } {
  const c = Math.cos(angle)
  const s = Math.sin(angle)
  if (c > 0.35) return { anchor: 'start', dx: 9, dy: 3 }
  if (c < -0.35) return { anchor: 'end', dx: -9, dy: 3 }
  return { anchor: 'middle', dx: 0, dy: s > 0 ? 17 : -10 }
}

/** Ancho aproximado de un texto del mapa (sans 8.5 px, mono 7.5 px), para no cortarlo en el borde. */
function textWidth(name: string, detail: string): number {
  return Math.max(name.length * 5, detail.length * 4.6)
}

/** Corre la x de una etiqueta para que el texto entero quede dentro del dibujo. */
function fitLabel(x: number, width: number, textAnchor: string): number {
  const left = textAnchor === 'end' ? x - width : textAnchor === 'middle' ? x - width / 2 : x
  const shift = Math.max(0, 3 - left) - Math.max(0, left + width - (MAP_W - 3))
  return x + shift
}

function short(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

const f = (n: number) => n.toFixed(1)

/** Particulas de ida y vuelta por el camino centro → grupo → agente. */
function particles(path: string): string {
  return (
    `<circle class="particle read" r="1.7"><animateMotion dur="2.2s" repeatCount="indefinite" path="${path}"/></circle>` +
    `<circle class="particle learn" r="1.7"><animateMotion dur="2.2s" begin="1.1s" repeatCount="indefinite" keyPoints="1;0" keyTimes="0;1" calcMode="linear" path="${path}"/></circle>`
  )
}

export function orchestrationMap(live: Live, runs: readonly SoouRun[], now: number): string {
  const groups = groupsFor(live, runs, now)
  const center = `<g class="hub"><circle cx="${CX}" cy="${CY}" r="17"/><text x="${CX}" y="${CY + 3.5}" text-anchor="middle">soou</text></g>`
  if (groups.length === 0) {
    return `<svg class="map" viewBox="0 0 ${MAP_W} ${MAP_H}" role="img" aria-label="Ningún agente activo">${center}<text class="empty" x="${CX}" y="${CY + 40}" text-anchor="middle">Ningún agente activo en Orca</text></svg>`
  }
  const edges: string[] = []
  const flows: string[] = []
  const nodes: string[] = []
  const labels: string[] = []
  const n = groups.length
  groups.forEach((group, g) => {
    const angle = -Math.PI / 2 + (2 * Math.PI * g) / n
    const gp = polar(angle, n === 1 ? R_GROUP * 0.8 : R_GROUP)
    const busy = group.leaves.some((leaf) => leaf.state === 'working')
    edges.push(`<line class="edge${busy ? ' busy' : ''}" x1="${CX}" y1="${CY}" x2="${f(gp.x)}" y2="${f(gp.y)}"/>`)
    const m = group.leaves.length
    const room = n === 1 ? Math.PI * 1.1 : ((2 * Math.PI) / n) * 0.78
    const step = m > 1 ? Math.min(0.5, room / (m - 1)) : 0
    group.leaves.forEach((leaf, i) => {
      const a = angle + (i - (m - 1) / 2) * step
      const p = polar(a, R_AGENT)
      edges.push(`<line class="edge ${leaf.state}" x1="${f(gp.x)}" y1="${f(gp.y)}" x2="${f(p.x)}" y2="${f(p.y)}"/>`)
      if (leaf.state === 'working') flows.push(particles(`M${CX} ${CY} L${f(gp.x)} ${f(gp.y)} L${f(p.x)} ${f(p.y)}`))
      leaf.subagents.slice(0, 4).forEach((sub, k) => {
        const sp = polar(a + (k - (Math.min(leaf.subagents.length, 4) - 1) / 2) * 0.11, R_AGENT + 22)
        edges.push(`<line class="edge sub" x1="${f(p.x)}" y1="${f(p.y)}" x2="${f(sp.x)}" y2="${f(sp.y)}"/>`)
        nodes.push(`<circle class="node subagent" cx="${f(sp.x)}" cy="${f(sp.y)}" r="2.6"><title>${esc(`subagente: ${sub.label} · ${elapsed(sub.since, now)}`)}</title></circle>`)
      })
      const pulse = leaf.state === 'working' || leaf.state === 'waiting' ? `<circle class="halo ${leaf.state}" cx="${f(p.x)}" cy="${f(p.y)}" r="6"><animate attributeName="r" values="6;12;6" dur="2.4s" repeatCount="indefinite"/><animate attributeName="opacity" values=".45;0;.45" dur="2.4s" repeatCount="indefinite"/></circle>` : ''
      // Un agente de Orca se puede enfocar con un clic; un paso de un run de soou no.
      const go = leaf.terminalId ? ` data-terminal="${esc(leaf.terminalId)}" tabindex="0" role="button"` : ''
      const hint = leaf.terminalId ? ' · clic: ir a su terminal' : ''
      nodes.push(`${pulse}<circle class="node ${leaf.state}${leaf.terminalId ? ' go' : ''}" cx="${f(p.x)}" cy="${f(p.y)}" r="5.5"${go}><title>${esc(`${leaf.name} · ${STATE_LABEL[leaf.state]}${leaf.title ? ` · ${leaf.title}` : ''}${hint}`)}</title></circle>`)
      const name = short(leaf.name, 12)
      const detail = short(leaf.detail, 22)
      const width = textWidth(name, detail)
      let t = anchor(a)
      // Si al costado no cabe, correrla la pondria encima del nodo: va centrada debajo.
      if (t.anchor !== 'middle' && fitLabel(p.x + t.dx, width, t.anchor) !== p.x + t.dx) {
        t = { anchor: 'middle', dx: 0, dy: p.y > MAP_H - 30 ? -18 : 15 }
      }
      const lx = fitLabel(p.x + t.dx, width, t.anchor)
      const ly = Math.min(MAP_H - 12, Math.max(9, p.y + t.dy))
      labels.push(`<text class="lbl" x="${f(lx)}" y="${f(ly)}" text-anchor="${t.anchor}">${esc(name)}<tspan class="det" x="${f(lx)}" dy="9">${esc(detail)}</tspan></text>`)
    })
    const shape =
      group.kind === 'run'
        ? `<rect class="group run" x="${f(gp.x - 5)}" y="${f(gp.y - 5)}" width="10" height="10" rx="2"/>`
        : `<circle class="group" cx="${f(gp.x)}" cy="${f(gp.y)}" r="5"/>`
    const open = group.workspaceId ? ` class="go" data-workspace="${esc(group.workspaceId)}" tabindex="0" role="button"` : ''
    nodes.push(`<g${open}><title>${esc(group.title)}${group.workspaceId ? ' · clic: abrir el workspace' : ''}</title>${shape}</g>`)
    const t = anchor(angle)
    const glabel = short(group.label, 16)
    const gx = fitLabel(gp.x + (t.anchor === 'middle' ? 0 : t.dx * 0.8), glabel.length * 4.6, t.anchor)
    labels.push(`<text class="glbl" x="${f(gx)}" y="${f(gp.y + (t.anchor === 'middle' ? (Math.sin(angle) > 0 ? -9 : 15) : -7))}" text-anchor="${t.anchor}">${esc(glabel)}</text>`)
  })
  const counts = groups.flatMap((group) => group.leaves).reduce<Record<string, number>>((acc, leaf) => ({ ...acc, [leaf.state]: (acc[leaf.state] ?? 0) + 1 }), {})
  const aria = `${plural(n, 'grupo', 'grupos')}; ${Object.entries(counts).map(([state, c]) => `${c} ${STATE_LABEL[state as NodeState]}`).join(', ')}`
  return `<svg class="map" viewBox="0 0 ${MAP_W} ${MAP_H}" role="img" aria-label="${esc(aria)}"><g>${edges.join('')}</g><g class="flows">${flows.join('')}</g>${center}<g>${nodes.join('')}</g><g>${labels.join('')}</g></svg>`
}

const LIST_ROWS = 4

/** La misma informacion del mapa en texto, una linea por agente (los que trabajan primero). */
export function liveList(live: Live, runs: readonly SoouRun[], now: number): string {
  const rank: Record<NodeState, number> = { working: 0, waiting: 1, failed: 1, idle: 2, done: 3 }
  const rows = groupsFor(live, runs, now)
    .flatMap((group) => group.leaves.map((leaf) => ({ group: group.label, leaf })))
    .sort((a, b) => rank[a.leaf.state] - rank[b.leaf.state])
  if (rows.length === 0) return ''
  const more = rows.length > LIST_ROWS ? `<li class="more">y ${rows.length - LIST_ROWS} más en el mapa</li>` : ''
  return `<ul class="livelist">${rows
    .slice(0, LIST_ROWS)
    .map(
      ({ group, leaf }) =>
        `<li><i class="dot ${leaf.state}"></i><b>${esc(leaf.name)}</b><span class="muted">${esc(leaf.detail)}</span><span class="gname">${esc(short(group, 18))}</span>${leaf.subagents.length ? `<span class="tag">+${leaf.subagents.length}</span>` : ''}</li>`
    )
    .join('')}${more}</ul>`
}
