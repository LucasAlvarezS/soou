// La foto en vivo del mapa de orquestacion: workspaces, sus agentes, la herramienta que cada uno
// esta usando y los subagentes que lanzo. Pura, para probarla sin Orca.
import type { AgentState, LiveAgent, LiveWorkspace } from './protocol'

/** Herramientas con las que un agente lanza un subagente (Claude Code). */
const SUBAGENT_TOOLS = new Set(['Task', 'Agent'])
/** Un subagente sin respuesta pasado este tiempo se da por perdido (el after no llego). */
const STALE_MS = 30 * 60_000
const MAX_WORKSPACES = 8
const MAX_AGENTS = 6

export type ToolEvent = { terminalId?: string; tool: string; input: unknown; callId?: string }

type Activity = { tool: { name: string; since: number } | null; subagents: Map<string, { label: string; since: number }> }

function label(input: unknown): string {
  if (input && typeof input === 'object') {
    const record = input as Record<string, unknown>
    for (const key of ['description', 'subagent_type', 'prompt']) {
      const value = record[key]
      if (typeof value === 'string' && value.trim() !== '') return value.trim().split(/\s+/).join(' ').slice(0, 40)
    }
  }
  return 'subagente'
}

export class ToolTracker {
  private readonly byTerminal = new Map<string, Activity>()

  private activity(terminalId: string): Activity {
    let found = this.byTerminal.get(terminalId)
    if (!found) {
      found = { tool: null, subagents: new Map() }
      this.byTerminal.set(terminalId, found)
    }
    return found
  }

  before(event: ToolEvent, now: number): void {
    if (!event.terminalId) return
    const activity = this.activity(event.terminalId)
    activity.tool = { name: event.tool, since: now }
    if (SUBAGENT_TOOLS.has(event.tool)) {
      activity.subagents.set(event.callId ?? `${event.tool}-${now}`, { label: label(event.input), since: now })
    }
  }

  after(event: ToolEvent): void {
    if (!event.terminalId) return
    const activity = this.byTerminal.get(event.terminalId)
    if (!activity) return
    if (activity.tool?.name === event.tool) activity.tool = null
    if (event.callId) activity.subagents.delete(event.callId)
  }

  /** Al terminar el turno no queda herramienta en curso. */
  settle(terminalId: string): void {
    const activity = this.byTerminal.get(terminalId)
    if (activity) activity.tool = null
  }

  /** Olvida terminales que ya no existen y subagentes que nunca respondieron. */
  retain(alive: ReadonlySet<string>, now: number): void {
    for (const [terminalId, activity] of this.byTerminal) {
      if (!alive.has(terminalId)) {
        this.byTerminal.delete(terminalId)
        continue
      }
      for (const [id, sub] of activity.subagents) if (now - sub.since > STALE_MS) activity.subagents.delete(id)
    }
  }

  get(terminalId: string): { tool: Activity['tool']; subagents: LiveAgent['subagents'] } {
    const activity = this.byTerminal.get(terminalId)
    if (!activity) return { tool: null, subagents: [] }
    return {
      tool: activity.tool,
      subagents: [...activity.subagents].map(([id, sub]) => ({ id, label: sub.label, since: sub.since }))
    }
  }
}

export type WorkspaceRow = { id: string; name: string; project?: string | null; kind: string; status?: { state: string; terminalCount: number } }
export type AgentRow = {
  terminalId: string | null
  title: string | null
  agent: string | null
  state: AgentState
  stateStartedAt: number
  task?: { title: string } | null
}

/** Nombre corto de un workspace, como lo muestra Orca en la barra lateral. */
export function workspaceName(row: WorkspaceRow): string {
  const base = row.kind === 'folder' ? row.name.replace(/ workspace$/i, '') : row.name
  return row.project && row.project !== base ? `${row.project} · ${base}` : base
}

/** Los workspaces con terminales que vale la pena mirar, los que trabajan primero. */
export function liveCandidates(rows: readonly WorkspaceRow[]): WorkspaceRow[] {
  const rank = (state: string | undefined) => (state === 'working' ? 0 : state === 'permission' ? 1 : 2)
  return rows
    .filter((row) => (row.status?.terminalCount ?? 0) > 0)
    .sort((a, b) => rank(a.status?.state) - rank(b.status?.state) || a.name.localeCompare(b.name))
    .slice(0, MAX_WORKSPACES)
}

const STATE_RANK: Record<AgentState, number> = { working: 0, blocked: 1, waiting: 1, done: 2 }

export function buildWorkspace(row: WorkspaceRow, agents: readonly AgentRow[], tracker: ToolTracker): LiveWorkspace | null {
  const live = agents
    .filter((agent): agent is AgentRow & { terminalId: string } => agent.terminalId !== null)
    .map((agent): LiveAgent => {
      const activity = tracker.get(agent.terminalId)
      return {
        terminalId: agent.terminalId,
        title: agent.title ?? agent.agent ?? 'agente',
        agent: agent.agent ?? 'agente',
        state: agent.state,
        since: agent.stateStartedAt,
        task: agent.task?.title ?? null,
        tool: agent.state === 'working' ? activity.tool : null,
        subagents: activity.subagents
      }
    })
    .sort((a, b) => STATE_RANK[a.state] - STATE_RANK[b.state] || b.since - a.since)
    .slice(0, MAX_AGENTS)
  return live.length > 0 ? { id: row.id, name: workspaceName(row), agents: live } : null
}
