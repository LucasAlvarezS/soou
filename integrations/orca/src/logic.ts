// Decisions without side effects, so they are tested without Orca, Python or a clock.
import type { AgentUsage, BrainSummary, LastSync, NoteCard, Resources } from './protocol'

export type { LastSync }

export type SoouSettings = {
  /** The folder with soou.py; '' until the person sets it, and then nothing runs. */
  dir: string
  python: string
  syncOnDone: boolean
  /** Least time between two syncs that agents asked for. */
  minSyncMs: number
  statusMs: number
}

const DEFAULTS = { python: 'python', syncOnDone: true, minMinutes: 2, statusSeconds: 30 }

function clamp(value: number, low: number, high: number): number {
  return Math.min(high, Math.max(low, value))
}

function numberOr(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function textOr(value: unknown, fallback: string): string {
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : fallback
}

export function readSettings(raw: Record<string, unknown>): SoouSettings {
  return {
    dir: textOr(raw['soou.dir'], ''),
    python: textOr(raw['python'], DEFAULTS.python),
    syncOnDone: typeof raw['sync.onAgentDone'] === 'boolean' ? raw['sync.onAgentDone'] : DEFAULTS.syncOnDone,
    minSyncMs: clamp(numberOr(raw['sync.minMinutes'], DEFAULTS.minMinutes), 0.5, 60) * 60_000,
    statusMs: clamp(numberOr(raw['status.seconds'], DEFAULTS.statusSeconds), 5, 600) * 1000
  }
}

/** Only the end of an agent's turn asks for a sync: that is when its session has something new. */
export function wantsSync(state: string, settings: SoouSettings): boolean {
  return settings.syncOnDone && settings.dir !== '' && state === 'done'
}

/** How long to wait before the next sync: none when the last one started long enough ago. */
export function syncDelay(now: number, lastStartedAt: number | null, minSyncMs: number): number {
  if (lastStartedAt === null) return 0
  return Math.max(0, lastStartedAt + minSyncMs - now)
}

/** The last line soou printed that says something, for a command result or a tooltip. */
export function lastLine(output: string): string {
  const lines = output.split(/\r?\n/).map((line) => line.trim()).filter((line) => line !== '')
  return lines.length > 0 ? lines[lines.length - 1] : ''
}

export type Tone = 'neutral' | 'accent' | 'success' | 'warning' | 'danger'
export type Bar = { text: string; tone: Tone; tooltip: string }

function clock(at: number): string {
  const time = new Date(at)
  return `${String(time.getHours()).padStart(2, '0')}:${String(time.getMinutes()).padStart(2, '0')}`
}

/** The status bar item from soou's own status line (soou_core/barra.py) and the last sync. */
export function barFor(line: string | null, error: string | null, lastSync: LastSync | null, dirSet: boolean): Bar {
  if (!dirSet) {
    return { text: 'soou: falta la carpeta', tone: 'warning', tooltip: 'Configura "Carpeta de soou" en los ajustes de este plugin.' }
  }
  const syncLine = lastSync
    ? `Último sync ${clock(lastSync.at)}: ${lastSync.ok ? lastSync.summary || 'listo' : `falló: ${lastSync.summary}`}`
    : 'Todavía no hubo sync desde Orca.'
  const tooltip = [line ?? (error ? `soou no respondió: ${error}` : 'soou'), syncLine, 'Clic: sincronizar ahora.'].join('\n')
  if (error !== null || line === null) return { text: 'soou: sin respuesta', tone: 'danger', tooltip }
  // barra.py writes "soou · <state>"; the bar has room for the state only.
  const state = line.replace(/^soou\s*·\s*/, '')
  if (lastSync && !lastSync.ok) return { text: `soou: ${state}`, tone: 'warning', tooltip }
  if (/espera tu decisi/i.test(state)) return { text: `soou: ${state.replace(/\s*->.*$/, '')}`, tone: 'warning', tooltip }
  if (/destilando|orquestando/i.test(state)) return { text: `soou: ${state}`, tone: 'accent', tooltip }
  return { text: 'soou', tone: 'neutral', tooltip }
}

/** Una sesion de Agent Session History, con los campos que usa el panel. */
export type SessionRow = { agent: string; updatedAt: number; totalTokens: number; messageCount: number; running: boolean }

/** Uso por agente de las sesiones activas dentro de la ventana, el que mas tokens gasto primero. */
export function agentUsage(sessions: readonly SessionRow[], now: number, windowMs: number): AgentUsage[] {
  const byAgent = new Map<string, AgentUsage>()
  for (const session of sessions) {
    if (!session.running && now - session.updatedAt > windowMs) continue
    const row = byAgent.get(session.agent) ?? { agent: session.agent, sessions: 0, tokens: 0, messages: 0, running: 0, trend: [] }
    row.sessions += 1
    row.tokens += Math.max(0, session.totalTokens || 0)
    row.messages += Math.max(0, session.messageCount || 0)
    if (session.running) row.running += 1
    byAgent.set(session.agent, row)
  }
  return [...byAgent.values()].sort((a, b) => b.tokens - a.tokens || a.agent.localeCompare(b.agent))
}

/** El JSON de `soou panel`, o un error legible si no es lo que el panel sabe dibujar. */
export function parseBrain(output: string): BrainSummary {
  let data: unknown
  try {
    data = JSON.parse(output)
  } catch {
    throw new Error('soou panel no devolvió JSON (¿soou es anterior a este plugin?)')
  }
  const brain = data as Partial<BrainSummary>
  if (!brain || brain.version !== 1 || !brain.cerebro || !brain.grafo || !brain.sync) {
    throw new Error(`soou panel devolvió un formato que este plugin no conoce (versión ${String(brain?.version)})`)
  }
  return brain as BrainSummary
}

const TREND_POINTS = 60
const TREND_EVERY_MS = 25_000

/** Suma una muestra de tokens por agente; a lo sumo una cada tanto y las ultimas TREND_POINTS. */
export function recordTrend(history: Map<string, { at: number; tokens: number }[]>, usage: readonly AgentUsage[], now: number): void {
  for (const row of usage) {
    const points = history.get(row.agent) ?? []
    const last = points[points.length - 1]
    if (last && now - last.at < TREND_EVERY_MS) last.tokens = row.tokens
    else points.push({ at: now, tokens: row.tokens })
    if (points.length > TREND_POINTS) points.splice(0, points.length - TREND_POINTS)
    history.set(row.agent, points)
  }
}

const CPU_POINTS = 60

type Sweep = {
  app?: { memory?: number }
  worktrees?: { memory?: number; cpu?: number; history?: number[] }[]
  host?: { memoryUsagePercent?: number; cpuCoreCount?: number }
}

/**
 * Lo que muestra el panel de `orca diagnostics memory --json`: memoria y CPU de las terminales
 * (la suma de los worktrees), la memoria de la app y el uso de la maquina. La CPU no trae
 * historial, asi que se agrega la muestra a `cpuHistory` (que se modifica).
 */
export function parseResources(output: string, cpuHistory: number[], now: number): Resources {
  const data = JSON.parse(output) as { ok?: boolean; result?: Sweep; error?: { message?: string } }
  if (data.ok === false || !data.result) throw new Error(data.error?.message ?? 'orca diagnostics no devolvió datos')
  const sweep = data.result
  const worktrees = sweep.worktrees ?? []
  const memory = worktrees.reduce((sum, w) => sum + (w.memory ?? 0), 0)
  const cpu = worktrees.reduce((sum, w) => sum + (w.cpu ?? 0), 0)
  const length = Math.max(0, ...worktrees.map((w) => w.history?.length ?? 0))
  // Las historias de cada worktree terminan en la muestra actual: se alinean por el final.
  const memoryHistory = Array.from({ length }, (_, i) =>
    worktrees.reduce((sum, w) => {
      const h = w.history ?? []
      return sum + (h[h.length - length + i] ?? 0)
    }, 0)
  )
  cpuHistory.push(cpu)
  if (cpuHistory.length > CPU_POINTS) cpuHistory.splice(0, cpuHistory.length - CPU_POINTS)
  return {
    at: now,
    memory,
    memoryHistory,
    cpu,
    cpuHistory: [...cpuHistory],
    cores: Math.max(1, sweep.host?.cpuCoreCount ?? 1),
    machinePercent: sweep.host?.memoryUsagePercent ?? 0,
    appMemory: sweep.app?.memory ?? 0,
    error: null
  }
}

/** Nombres de nota que soou genera (slug): nada que se pueda leer como opcion o ruta. */
const NOTE_NAME = /^[\p{L}\p{N}][\p{L}\p{N}._-]{0,159}$/u

export function validNoteName(name: unknown): name is string {
  return typeof name === 'string' && NOTE_NAME.test(name)
}

export function parseNote(output: string): NoteCard {
  const data = JSON.parse(output) as Partial<NoteCard> & { version?: number }
  if (data.version !== 1 || typeof data.name !== 'string' || typeof data.encontrada !== 'boolean') {
    throw new Error('soou panel --nota devolvió un formato que este plugin no conoce')
  }
  return data as NoteCard
}
