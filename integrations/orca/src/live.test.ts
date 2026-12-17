import { assert, test } from 'orca/testing'
import { buildWorkspace, liveCandidates, ToolTracker, workspaceName, type AgentRow } from './live'

test('la herramienta en curso aparece con before y se va con after', () => {
  const t = new ToolTracker()
  t.before({ terminalId: 'a', tool: 'Bash', input: {} }, 100)
  assert.deepEqual(t.get('a').tool, { name: 'Bash', since: 100 })
  t.after({ terminalId: 'a', tool: 'Bash', input: {} })
  assert.equal(t.get('a').tool, null)
  // Un evento sin terminal no hace nada.
  t.before({ tool: 'Read', input: {} }, 1)
  assert.deepEqual(t.get('x'), { tool: null, subagents: [] })
})

test('Task y Agent abren subagentes que cierran con su callId', () => {
  const t = new ToolTracker()
  t.before({ terminalId: 'a', tool: 'Task', input: { description: '  revisar   los tests  ' }, callId: 'c1' }, 10)
  t.before({ terminalId: 'a', tool: 'Agent', input: { subagent_type: 'Explore' }, callId: 'c2' }, 20)
  t.before({ terminalId: 'a', tool: 'Bash', input: {}, callId: 'c3' }, 30)
  assert.deepEqual(t.get('a').subagents.map((s) => s.label), ['revisar los tests', 'Explore'])
  t.after({ terminalId: 'a', tool: 'Task', input: {}, callId: 'c1' })
  assert.deepEqual(t.get('a').subagents.map((s) => s.id), ['c2'])
})

test('retain olvida terminales cerradas y subagentes sin respuesta tras 30 min', () => {
  const t = new ToolTracker()
  t.before({ terminalId: 'a', tool: 'Task', input: {}, callId: 'old' }, 0)
  t.before({ terminalId: 'b', tool: 'Bash', input: {} }, 0)
  t.retain(new Set(['a']), 31 * 60_000)
  assert.deepEqual(t.get('a').subagents, [])
  assert.equal(t.get('b').tool, null)
})

test('settle limpia la herramienta al terminar el turno', () => {
  const t = new ToolTracker()
  t.before({ terminalId: 'a', tool: 'Edit', input: {} }, 0)
  t.settle('a')
  assert.equal(t.get('a').tool, null)
})

test('candidatos: solo workspaces con terminales, los que trabajan primero', () => {
  const rows = [
    { id: '1', name: 'b', kind: 'worktree', status: { state: 'done', terminalCount: 1 } },
    { id: '2', name: 'a', kind: 'worktree', status: { state: 'inactive', terminalCount: 0 } },
    { id: '3', name: 'c', kind: 'worktree', status: { state: 'working', terminalCount: 2 } }
  ]
  assert.deepEqual(liveCandidates(rows).map((r) => r.id), ['3', '1'])
  assert.equal(workspaceName({ id: 'x', name: 'Desktop workspace', kind: 'folder', project: 'soou' }), 'soou · Desktop')
})

test('buildWorkspace: agentes ordenados por estado, con su herramienta solo si trabajan', () => {
  const t = new ToolTracker()
  t.before({ terminalId: 't1', tool: 'Bash', input: {} }, 5)
  t.before({ terminalId: 't2', tool: 'Read', input: {} }, 5)
  const agents: AgentRow[] = [
    { terminalId: 't2', title: null, agent: 'codex', state: 'done', stateStartedAt: 1 },
    { terminalId: 't1', title: 'x', agent: 'claude', state: 'working', stateStartedAt: 2 },
    { terminalId: null, title: 'chat', agent: 'claude', state: 'working', stateStartedAt: 3 }
  ]
  const ws = buildWorkspace({ id: 'w', name: 'soou', kind: 'worktree' }, agents, t)
  assert.deepEqual(ws?.agents.map((a) => [a.agent, a.state, a.tool?.name ?? null]), [
    ['claude', 'working', 'Bash'],
    ['codex', 'done', null]
  ])
  assert.equal(buildWorkspace({ id: 'w', name: 'vacio', kind: 'worktree' }, [], t), null)
})
