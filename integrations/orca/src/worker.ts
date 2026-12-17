// Corre `soou sync` cuando un agente de Orca termina su turno, muestra el estado de soou en la
// barra y alimenta el panel (cerebro, uso de agentes, sincronizado). No lee transcripciones ni
// elige que capturar: eso lo decide `soou sync`, con la misma politica de captura que la tarea
// programada. Orca transpila este archivo al cargarlo.
import { execFile } from 'node:child_process'
import { existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import type { OrcaWorkerApi } from 'orca/worker'
import {
  agentUsage,
  barFor,
  lastLine,
  parseBrain,
  parseNote,
  parseResources,
  readSettings,
  recordTrend,
  syncDelay,
  wantsSync,
  type LastSync,
  type SoouSettings,
  validNoteName
} from './logic'
import { buildWorkspace, liveCandidates, ToolTracker, type AgentRow } from './live'
import type { AgentUsage, BrainSummary, Live, NoteCard, Resources, Snapshot } from './protocol'

const SYNC_TIMEOUT_MS = 10 * 60_000
const STATUS_TIMEOUT_MS = 15_000
const PANEL_TIMEOUT_MS = 25_000
/** El resumen del cerebro se recalcula a lo sumo cada tanto, aunque el panel pida seguido. */
const BRAIN_MAX_AGE_MS = 60_000
/** El uso de agentes cuenta las sesiones de las ultimas 24 h y las que siguen corriendo. */
const AGENT_WINDOW_MS = 24 * 60 * 60_000
const SESSION_LIMIT = 200
/** Los cambios en vivo se juntan y se publican a lo sumo una vez por este intervalo. */
const LIVE_PUSH_MS = 400
/** Sin pedidos del panel en este tiempo, no se publican cambios en vivo (no hay quien mire). */
const WATCH_MS = 2 * 60_000
/** Cada lectura de RAM/CPU recorre los procesos de Orca: se reusa unos segundos. */
const RESOURCES_MAX_AGE_MS = 8_000
const RESOURCES_TIMEOUT_MS = 15_000
const NOTE_MAX_AGE_MS = 60_000
const NOTE_CACHE = 50

export type Deps = {
  /** Ejecuta un programa sin shell y resuelve con su stdout; rechaza si sale con error. */
  run(file: string, args: readonly string[], options: { cwd: string; timeoutMs: number }): Promise<string>
  exists(path: string): boolean
  now(): number
  /** Programa `fn` y devuelve con que cancelarlo. */
  schedule(fn: () => void, ms: number): () => void
  /** La CLI de Orca (para RAM y CPU), o null si no se encuentra. */
  orcaCli: string | null
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

export function createActivate(deps: Deps) {
  let stop: (() => void) | null = null

  function activate(orca: OrcaWorkerApi): void {
    let settings: SoouSettings = readSettings({})
    let stopped = false
    let running: Promise<LastSync> | null = null
    /** Un agente termino mientras corria un sync: hace falta otro al acabar. */
    let pending = false
    let cancelSync: (() => void) | null = null
    let cancelStatus: (() => void) | null = null
    let lastStartedAt: number | null = null
    let lastSync: LastSync | null = null
    let status: string | null = null
    let brain: { at: number; value: BrainSummary | null; error: string | null } | null = null
    let brainJob: Promise<void> | null = null
    const tracker = new ToolTracker()
    const trend = new Map<string, { at: number; tokens: number }[]>()
    let watchedAt = 0
    let cancelLive: (() => void) | null = null
    const cpuHistory: number[] = []
    let resources: Resources | null = null
    let resourcesJob: Promise<Resources | null> | null = null
    /** La ultima foto en vivo: solo sus terminales y workspaces se pueden enfocar o abrir. */
    let lastLive: Live | null = null
    const notes = new Map<string, { at: number; card: NoteCard }>()

    async function loadSettings(): Promise<SoouSettings> {
      settings = readSettings(await orca.settings.get())
      return settings
    }

    /** soou.py dentro de la carpeta configurada, o null si no esta ahi. */
    function cli(): string | null {
      if (settings.dir === '') return null
      const path = join(settings.dir, 'soou.py')
      return deps.exists(path) ? path : null
    }

    async function refreshStatus(): Promise<void> {
      let line: string | null = null
      let error: string | null = null
      if (settings.dir !== '') {
        const bar = join(settings.dir, 'soou_core', 'barra.py')
        if (!deps.exists(bar)) {
          error = `no encuentro ${bar}`
        } else {
          try {
            line = lastLine(await deps.run(settings.python, [bar], { cwd: settings.dir, timeoutMs: STATUS_TIMEOUT_MS })) || null
          } catch (failure) {
            error = message(failure)
          }
        }
      }
      status = line
      const item = barFor(line, error, lastSync, settings.dir !== '')
      await orca.host
        .call('statusBar.update', { id: 'soou', ...item })
        .catch((failure) => orca.log(`statusBar.update: ${message(failure)}`))
    }

    function statusLoop(): void {
      cancelStatus = null
      void refreshStatus().finally(() => {
        if (!stopped) cancelStatus = deps.schedule(statusLoop, settings.statusMs)
      })
    }

    function startSync(): Promise<LastSync> {
      cancelSync?.()
      cancelSync = null
      const script = cli()
      lastStartedAt = deps.now()
      const at = lastStartedAt
      const job: Promise<LastSync> = script
        ? deps
            .run(settings.python, [script, 'sync'], { cwd: settings.dir, timeoutMs: SYNC_TIMEOUT_MS })
            .then((output) => ({ at, ok: true, summary: lastLine(output) }))
            .catch((failure) => ({ at, ok: false, summary: message(failure) }))
        : Promise.resolve({ at, ok: false, summary: `no encuentro soou.py en "${settings.dir}"` })
      running = job.then((result) => {
        lastSync = result
        orca.log(`sync ${result.ok ? 'ok' : 'fallo'}: ${result.summary}`)
        running = null
        if (!stopped) {
          void refreshStatus()
          // Lo nuevo del sync (notas, sesiones) llega al panel sin esperar su proximo pedido.
          void snapshot(true).then(publish)
          if (pending) {
            pending = false
            requestSync()
          }
        }
        return result
      })
      return running
    }

    /** Agrupa los pedidos: uno en curso deja otro pendiente; varios seguidos esperan el minimo. */
    function requestSync(): void {
      if (stopped) return
      if (running) {
        pending = true
        return
      }
      if (cancelSync) return
      const delay = syncDelay(deps.now(), lastStartedAt, settings.minSyncMs)
      if (delay === 0) void startSync()
      else cancelSync = deps.schedule(() => void startSync(), delay)
    }

    /** `soou panel`, con cache: varios pedidos seguidos comparten una corrida. */
    async function refreshBrain(force: boolean): Promise<void> {
      if (!force && brain && deps.now() - brain.at < BRAIN_MAX_AGE_MS) return
      brainJob ??= (async () => {
        const script = cli()
        const at = deps.now()
        if (!script) {
          brain = { at, value: null, error: `no encuentro soou.py en "${settings.dir}"` }
          return
        }
        try {
          const output = await deps.run(settings.python, [script, 'panel'], { cwd: settings.dir, timeoutMs: PANEL_TIMEOUT_MS })
          brain = { at, value: parseBrain(output), error: null }
        } catch (failure) {
          // Se conserva el ultimo resumen bueno: un fallo pasajero no vacia el panel.
          brain = { at, value: brain?.value ?? null, error: message(failure) }
        }
      })().finally(() => {
        brainJob = null
      })
      await brainJob
    }

    async function readAgents(): Promise<{ agents: AgentUsage[]; error: string | null }> {
      try {
        const { sessions } = await orca.host.call('agent.listSessions', { limit: SESSION_LIMIT })
        const now = deps.now()
        const agents = agentUsage(sessions, now, AGENT_WINDOW_MS)
        recordTrend(trend, agents, now)
        for (const row of agents) row.trend = (trend.get(row.agent) ?? []).map((point) => point.tokens)
        return { agents, error: null }
      } catch (failure) {
        return { agents: [], error: message(failure) }
      }
    }

    /** Workspaces con agentes, sus estados y lo que cada uno esta haciendo ahora. */
    async function readLive(): Promise<Live> {
      const at = deps.now()
      try {
        const { workspaces } = await orca.host.call('workspace.list', { includeStatus: true })
        const rows = liveCandidates(workspaces)
        const lists = await Promise.all(
          rows.map((row) =>
            orca.host
              .call('agents.list', { workspaceId: row.id })
              .then((result) => result.agents as AgentRow[])
              // Un workspace que se cerro entre las dos llamadas no rompe el resto.
              .catch(() => [] as AgentRow[])
          )
        )
        const alive = new Set(lists.flat().flatMap((agent) => (agent.terminalId ? [agent.terminalId] : [])))
        tracker.retain(alive, at)
        const live = rows.flatMap((row, i) => buildWorkspace(row, lists[i], tracker) ?? [])
        lastLive = { at, workspaces: live, error: null }
        return lastLive
      } catch (failure) {
        return { at, workspaces: [], error: message(failure) }
      }
    }

    /** RAM y CPU de las terminales, de `orca diagnostics memory`; null si no hay CLI. */
    function readResources(): Promise<Resources | null> {
      if (!deps.orcaCli) return Promise.resolve(null)
      if (resources && deps.now() - resources.at < RESOURCES_MAX_AGE_MS) return Promise.resolve(resources)
      const cli = deps.orcaCli
      resourcesJob ??= deps
        .run(cli, ['diagnostics', 'memory', '--json'], { cwd: dirname(cli), timeoutMs: RESOURCES_TIMEOUT_MS })
        .then((output) => (resources = parseResources(output, cpuHistory, deps.now())))
        .catch((failure): Resources => {
          // Se conserva la ultima lectura buena con el error a la vista.
          resources = resources
            ? { ...resources, at: deps.now(), error: message(failure) }
            : { at: deps.now(), memory: 0, memoryHistory: [], cpu: 0, cpuHistory: [], cores: 1, machinePercent: 0, appMemory: 0, error: message(failure) }
          return resources
        })
        .finally(() => {
          resourcesJob = null
        })
      return resourcesJob
    }

    /** Junta los cambios (estados, herramientas) y publica una foto en vivo si alguien mira. */
    function scheduleLive(): void {
      if (stopped || cancelLive || deps.now() - watchedAt > WATCH_MS) return
      cancelLive = deps.schedule(() => {
        cancelLive = null
        void readLive().then((live) => {
          if (!stopped) orca.panels.post('soou.live', live)
        })
      }, LIVE_PUSH_MS)
    }

    function publish(next: Snapshot): void {
      if (!stopped) orca.panels.post('soou.snapshot', next)
    }

    async function snapshot(force: boolean): Promise<Snapshot> {
      await loadSettings().catch(() => settings)
      const configured = settings.dir !== ''
      const [, usage, live, res] = await Promise.all([
        configured ? refreshBrain(force) : Promise.resolve(),
        readAgents(),
        readLive(),
        readResources()
      ])
      return {
        at: deps.now(),
        configured,
        brain: configured ? brain?.value ?? null : null,
        brainError: configured ? brain?.error ?? null : null,
        agents: usage.agents,
        agentsError: usage.error,
        live,
        resources: res,
        status: configured ? status : null,
        lastSync,
        syncing: running !== null
      }
    }

    orca.panels.handle('soou.snapshot', (input) => {
      watchedAt = deps.now()
      return snapshot(Boolean(input?.refresh))
    })
    /** La ficha de una nota, de `soou panel --nota`, con cache corta. */
    async function readNote(name: unknown): Promise<NoteCard> {
      if (!validNoteName(name)) throw Object.assign(new Error('nombre de nota inválido'), { code: 'invalid_params' })
      const cached = notes.get(name)
      if (cached && deps.now() - cached.at < NOTE_MAX_AGE_MS) return cached.card
      await loadSettings().catch(() => settings)
      const script = cli()
      if (!script) throw new Error(`no encuentro soou.py en "${settings.dir}"`)
      const card = parseNote(await deps.run(settings.python, [script, 'panel', '--nota', name], { cwd: settings.dir, timeoutMs: PANEL_TIMEOUT_MS }))
      notes.set(name, { at: deps.now(), card })
      if (notes.size > NOTE_CACHE) notes.delete(notes.keys().next().value as string)
      return card
    }

    orca.panels.handle('soou.note', (input) => readNote(input?.name))
    orca.panels.handle('soou.focus', async (input) => {
      const id = input?.terminalId
      const known = lastLive?.workspaces.some((w) => w.agents.some((a) => a.terminalId === id))
      if (!known) throw Object.assign(new Error('No es una terminal del mapa'), { code: 'invalid_params' })
      return orca.host.call('terminal.focus', { terminalId: id })
    })
    orca.panels.handle('soou.openWorkspace', async (input) => {
      const id = input?.workspaceId
      if (!lastLive?.workspaces.some((w) => w.id === id)) throw Object.assign(new Error('No es un workspace del mapa'), { code: 'invalid_params' })
      await orca.host.call('workspace.open', { workspaceId: id })
      return { opened: true }
    })
    orca.panels.handle('soou.resources', () => {
      watchedAt = deps.now()
      return readResources()
    })
    orca.panels.handle('soou.live', () => {
      watchedAt = deps.now()
      return readLive()
    })
    orca.panels.handle('soou.sync', async () => {
      await loadSettings()
      if (settings.dir === '') throw new Error('Configura "Carpeta de soou" en los ajustes del plugin.')
      return running ?? startSync()
    })

    orca.commands.register('soou.sync', async () => {
      await loadSettings()
      if (settings.dir === '') return 'Configura "Carpeta de soou" en los ajustes del plugin.'
      // Si ya corre uno, se espera ese en vez de lanzar otro encima.
      const result = await (running ?? startSync())
      return result.ok ? `soou sync: ${result.summary || 'listo'}` : `soou sync falló: ${result.summary}`
    })

    orca.events.on('agent.status.changed', (event) => {
      if (event.terminalId && event.state === 'done') tracker.settle(event.terminalId)
      if (wantsSync(event.state, settings)) requestSync()
      scheduleLive()
    })

    // Solo observan: devuelven al instante sin tocar la llamada, asi el agente no espera.
    orca.hooks.on('agent.tool.before', (event) => {
      tracker.before(event, deps.now())
      scheduleLive()
    })
    orca.hooks.on('agent.tool.after', (event) => {
      tracker.after(event)
      scheduleLive()
    })

    orca.settings.onDidChange(() => {
      brain = null
      void loadSettings()
        .then(() => refreshStatus())
        .then(() => snapshot(true))
        .then(publish)
    })

    stop = () => {
      stopped = true
      cancelSync?.()
      cancelStatus?.()
      cancelLive?.()
    }
    void loadSettings()
      .catch((failure) => orca.log(`settings: ${message(failure)}`))
      .finally(() => {
        if (!stopped) statusLoop()
      })
  }

  function deactivate(): void {
    stop?.()
    stop = null
  }

  return { activate, deactivate }
}

/** La CLI que Orca trae junto a su ejecutable (resources/bin), como la busca Mimamori: un nombre
 *  suelto no sirve, porque en Windows encontraria Orca.exe. */
function packagedOrcaCli(): string | null {
  if (process.env.ORCA_CLI_COMMAND) return process.env.ORCA_CLI_COMMAND
  const bundle = /^(.*?\.app)\//.exec(process.execPath)?.[1]
  const bin = join(dirname(process.execPath), 'resources', 'bin')
  const candidates =
    process.platform === 'win32'
      ? [join(bin, 'orca.exe')]
      : [...(bundle ? [join(bundle, 'Contents', 'Resources', 'bin', 'orca')] : []), join(bin, 'orca-ide'), join(bin, 'orca')]
  return candidates.find((path) => existsSync(path)) ?? null
}

const node: Deps = {
  run(file, args, { cwd, timeoutMs }) {
    return new Promise((resolve, reject) => {
      execFile(
        file,
        args,
        {
          cwd,
          timeout: timeoutMs,
          maxBuffer: 8 * 1024 * 1024,
          windowsHide: true,
          // soou escribe tildes; sin esto Python en Windows usa cp1252 al escribir a un pipe.
          env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }
        },
        (error, stdout, stderr) => {
          if (!error) return resolve(stdout)
          if (error.code === 'ENOENT') return reject(new Error(`${file} no está instalado o no está en el PATH`))
          reject(new Error(lastLine(stderr) || lastLine(stdout) || error.message))
        }
      )
    })
  },
  exists: existsSync,
  now: () => Date.now(),
  orcaCli: packagedOrcaCli(),
  schedule(fn, ms) {
    const timer = setTimeout(fn, ms)
    return () => clearTimeout(timer)
  }
}

const plugin = createActivate(node)

export default plugin.activate
export const deactivate = plugin.deactivate
