// El contrato entre el worker y el panel.

export type RunStep = { sub: string; agente: string; estado: string }
export type SoouRun = { id: string; tipo: string; tarea: string; estado: string; fase: string; agente: string; pasos: RunStep[] }

/** Lo que imprime `soou panel` (soou_core/panel.py, version 1). */
export type BrainSummary = {
  version: number
  generado: string
  cerebro: {
    notas: number
    aristas: number
    conceptos: number
    cobertura: number
    privadas: number
    verticales: [string, number][]
  }
  grafo: { nodes: { id: string; vert: string; deg: number }[]; edges: [number, number][] }
  sync: {
    ultimo: string | null
    ultimo_con_notas: string | null
    creadas: string[]
    /** `pendientes`: sin procesar por `soou sync` (las que resuelve el boton). `sin_ia`: ya
     *  sincronizadas, esperando la destilacion con IA (Nivel B); un soou anterior no lo trae. */
    sesiones: { total: number; pendientes: number; sin_ia?: number; codex: number; claude_code: number }
  }
  recientes: { name: string; type: string; vert: string; updated: string }[]
  consultas: { dias: number; total: number; por_origen: [string, number][] }
  /** Cuentas por dia, el mas viejo primero; un soou anterior puede no traerlas. */
  series?: { dias: number; desde: string; sesiones: number[]; consultas: number[]; notas: number[] }
  runs?: SoouRun[]
}

/** Uso de un agente en Orca en la ventana reciente, desde Agent Session History. */
export type AgentUsage = {
  agent: string
  sessions: number
  tokens: number
  messages: number
  running: number
  /** Tokens totales en cada muestra que tomo el worker, la mas vieja primero. */
  trend: number[]
}

export type AgentState = 'working' | 'blocked' | 'waiting' | 'done'

/** Un agente vivo en una terminal de Orca, con la herramienta que esta usando. */
export type LiveAgent = {
  terminalId: string
  title: string
  agent: string
  state: AgentState
  since: number
  task: string | null
  tool: { name: string; since: number } | null
  subagents: { id: string; label: string; since: number }[]
}

export type LiveWorkspace = { id: string; name: string; agents: LiveAgent[] }

export type Live = { at: number; workspaces: LiveWorkspace[]; error: string | null }

export type LastSync = { at: number; ok: boolean; summary: string }

/** La ficha de una nota (`soou panel --nota`): una privada o inexistente llega sin contenido. */
export type NoteCard =
  | { name: string; encontrada: false }
  | {
      name: string
      encontrada: true
      type: string
      vert: string
      updated: string
      extracto: string
      salen: string[]
      entran: string[]
      total_salen: number
      total_entran: number
    }

/** RAM y CPU de las terminales de Orca, de `orca diagnostics memory` (como Mimamori). */
export type Resources = {
  at: number
  /** Memoria de las terminales (suma de los worktrees), en bytes, y sus muestras recientes. */
  memory: number
  memoryHistory: number[]
  /** CPU de las terminales en % de un nucleo (100 = un nucleo entero), y las muestras del worker. */
  cpu: number
  cpuHistory: number[]
  cores: number
  machinePercent: number
  appMemory: number
  error: string | null
}

export type Snapshot = {
  at: number
  /** Falta la carpeta de soou: el panel lo pide en vez de mostrar errores. */
  configured: boolean
  brain: BrainSummary | null
  brainError: string | null
  agents: AgentUsage[]
  agentsError: string | null
  live: Live
  resources: Resources | null
  /** La linea de soou_core/barra.py, la misma de la barra de estado. */
  status: string | null
  lastSync: LastSync | null
  syncing: boolean
}

declare module 'orca' {
  interface PluginRequests {
    'soou.snapshot': { input: { refresh?: boolean }; output: Snapshot }
    'soou.live': { output: Live }
    'soou.resources': { output: Resources | null }
    'soou.sync': { output: LastSync }
    'soou.note': { input: { name: string }; output: NoteCard }
    'soou.focus': { input: { terminalId: string }; output: { focused: boolean } }
    'soou.openWorkspace': { input: { workspaceId: string }; output: { opened: boolean } }
  }
  interface PluginPanelEvents {
    'soou.snapshot': Snapshot
    'soou.live': Live
  }
}
