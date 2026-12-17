// El worker sobre un host simulado, con Python, archivos y reloj falsos: nada se ejecuta de verdad.
import { assert, mockHost, mountWorker, test } from 'orca/testing'
import { brainFixture } from './fixtures'
import { createActivate, type Deps } from './worker'

const DIR = '/brain'

type Call = { file: string; args: readonly string[] }

function fakeDeps(options: { files?: string[]; fail?: boolean; panelOutput?: string | Error; noOrca?: boolean } = {}) {
  const files = new Set(options.files ?? [`${DIR}/soou.py`, `${DIR}/soou_core/barra.py`])
  const calls: Call[] = []
  let clock = 1_000_000
  let timers: { at: number; fn: () => void; live: boolean }[] = []
  /** Cada sync queda abierto hasta que el test lo termina. */
  const syncs: { resolve: (out: string) => void; reject: (error: Error) => void }[] = []
  const deps: Deps = {
    run(file, args) {
      calls.push({ file, args })
      if (args[args.length - 1] === 'sync') {
        return new Promise((resolve, reject) => syncs.push({ resolve, reject }))
      }
      if (args[1] === 'panel' && args[2] === '--nota') {
        return Promise.resolve(JSON.stringify(args[3] === 'secreta' ? { version: 1, name: 'secreta', encontrada: false } : { version: 1, name: args[3], encontrada: true, type: 'concept', vert: 'code', updated: '', extracto: 'texto', salen: [], entran: [], total_salen: 0, total_entran: 0 }))
      }
      if (args[0] === 'diagnostics') {
        return Promise.resolve(JSON.stringify({ ok: true, result: { app: { memory: 1e9 }, host: { memoryUsagePercent: 60, cpuCoreCount: 12 }, worktrees: [{ memory: 300, cpu: 6, history: [100, 300] }, { memory: 200, cpu: 0, history: [200] }] } }))
      }
      if (args[args.length - 1] === 'panel') {
        return options.panelOutput instanceof Error ? Promise.reject(options.panelOutput) : Promise.resolve(options.panelOutput ?? JSON.stringify(brainFixture()))
      }
      return options.fail ? Promise.reject(new Error('boom')) : Promise.resolve('soou · sin runs en curso\n')
    },
    exists: (path) => files.has(path.replace(/\\/g, '/')),
    orcaCli: options.noOrca ? null : '/orca/bin/orca',
    now: () => clock,
    schedule(fn, ms) {
      const timer = { at: clock + ms, fn, live: true }
      timers.push(timer)
      return () => {
        timer.live = false
      }
    }
  }
  return {
    deps,
    calls,
    syncs,
    syncCalls: () => calls.filter((call) => call.args[call.args.length - 1] === 'sync'),
    panelCalls: () => calls.filter((call) => call.args[call.args.length - 1] === 'panel'),
    orcaCalls: () => calls.filter((call) => call.args[0] === 'diagnostics'),
    noteCalls: () => calls.filter((call) => call.args[2] === '--nota'),
    /** Avanza el reloj y dispara los temporizadores vencidos. */
    advance(ms: number) {
      clock += ms
      const due = timers.filter((timer) => timer.live && timer.at <= clock)
      timers = timers.filter((timer) => !due.includes(timer))
      for (const timer of due) timer.fn()
    }
  }
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0))

async function mount(fake: ReturnType<typeof fakeDeps>, settings: Record<string, unknown> = { 'soou.dir': DIR }) {
  const host = mockHost({
    settings: settings as Record<string, never>,
    results: {
      'agent.listSessions': {
        sessions: [
          { sessionId: 's1', agent: 'claude', title: 't', workspaceId: null, hostId: 'local', branch: null, createdAt: null, updatedAt: 1_000_000, messageCount: 5, totalTokens: 1200, running: true }
        ],
        truncated: false
      },
      'workspace.list': {
        workspaces: [{ id: 'w1', kind: 'worktree', name: 'rama-demo', project: 'soou', projectId: 'p', path: '/w', branch: 'b', hostId: 'local', status: { state: 'working', unread: false, terminalCount: 1, lastActivityAt: null } }],
        truncated: false
      },
      'terminal.focus': { focused: true },
      'workspace.open': { opened: true },
      'agents.list': {
        agents: [{ terminalId: 'term_1', title: 'tarea', agent: 'claude', state: 'working', stateStartedAt: 1 }]
      }
    }
  })
  const plugin = createActivate(fake.deps)
  const worker = await mountWorker({ default: plugin.activate, deactivate: plugin.deactivate }, { host })
  await settle()
  return { host, worker }
}

const done = (state: 'done' | 'working' | 'waiting' = 'done') => ({
  workspaceId: 'w1',
  paneKey: 'p1',
  state,
  receivedAt: 1
})

test('sin carpeta configurada no ejecuta nada y la barra lo pide', async () => {
  const fake = fakeDeps()
  const { host, worker } = await mount(fake, {})
  await worker.emit('agent.status.changed', done())
  await settle()
  assert.deepEqual(fake.calls, [])
  const bar = host.callsOf('statusBar.update').at(-1) as { text: string; tone: string }
  assert.equal(bar.tone, 'warning')
  assert.match(bar.text, /falta la carpeta/)
  assert.match(String(await worker.command('soou.sync')), /Configura/)
  assert.deepEqual(fake.calls, [])
  assert.deepEqual(worker.refusals, [])
  await worker.deactivate()
})

test('un agente que termina dispara soou sync; trabajar o esperar no', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  await worker.emit('agent.status.changed', done('working'))
  await worker.emit('agent.status.changed', done('waiting'))
  assert.equal(fake.syncCalls().length, 0)
  await worker.emit('agent.status.changed', done())
  assert.equal(fake.syncCalls().length, 1)
  const call = fake.syncCalls()[0]
  assert.equal(call.file, 'python')
  assert.equal(call.args[0].replace(/\\/g, '/'), `${DIR}/soou.py`)
  assert.equal(call.args[1], 'sync')
  fake.syncs[0].resolve('[distill-lite] sin sesiones nuevas.\n')
  await settle()
  await worker.deactivate()
})

test('varios agentes seguidos comparten un sync y respetan el minimo entre syncs', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake, { 'soou.dir': DIR, 'sync.minMinutes': 2 })
  await worker.emit('agent.status.changed', done())
  // Mientras corre, otros dos terminan: queda UN sync pendiente, no dos.
  await worker.emit('agent.status.changed', done())
  await worker.emit('agent.status.changed', done())
  assert.equal(fake.syncCalls().length, 1)
  fake.syncs[0].resolve('ok\n')
  await settle()
  // El pendiente espera los 2 minutos desde que empezo el anterior.
  assert.equal(fake.syncCalls().length, 1)
  fake.advance(60_000)
  assert.equal(fake.syncCalls().length, 1)
  fake.advance(60_000)
  assert.equal(fake.syncCalls().length, 2)
  fake.syncs[1].resolve('ok\n')
  await settle()
  await worker.deactivate()
})

test('apagar la opcion deja de sincronizar al terminar agentes', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake, { 'soou.dir': DIR, 'sync.onAgentDone': false })
  await worker.emit('agent.status.changed', done())
  assert.equal(fake.syncCalls().length, 0)
  await worker.deactivate()
})

test('el comando sincroniza ya y, si hay uno en curso, espera ese en vez de lanzar otro', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  await worker.emit('agent.status.changed', done())
  const result = worker.command('soou.sync')
  await settle()
  assert.equal(fake.syncCalls().length, 1)
  fake.syncs[0].resolve('[distill-lite] 2 nota(s) de sesion (sin IA): a, b\n')
  assert.equal(await result, 'soou sync: [distill-lite] 2 nota(s) de sesion (sin IA): a, b')
  await worker.deactivate()
})

test('un sync que falla se informa en el comando y en la barra', async () => {
  const fake = fakeDeps()
  const { host, worker } = await mount(fake)
  const result = worker.command('soou.sync')
  await settle()
  fake.syncs[0].reject(new Error('python no está instalado'))
  assert.match(String(await result), /falló: python no está instalado/)
  await settle()
  const bar = host.callsOf('statusBar.update').at(-1) as { tone: string; tooltip: string }
  assert.equal(bar.tone, 'warning')
  assert.match(bar.tooltip, /falló/)
  await worker.deactivate()
})

test('si soou.py no esta en la carpeta no se ejecuta Python para sincronizar', async () => {
  const fake = fakeDeps({ files: [] })
  const { host, worker } = await mount(fake)
  assert.match(String(await worker.command('soou.sync')), /no encuentro soou\.py/)
  assert.equal(fake.syncCalls().length, 0)
  const bar = host.callsOf('statusBar.update').at(-1) as { tone: string }
  assert.equal(bar.tone, 'danger')
  await worker.deactivate()
})

test('despues de desactivarse no programa ni ejecuta nada mas', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  await worker.emit('agent.status.changed', done())
  fake.syncs[0].resolve('ok\n')
  await settle()
  await worker.emit('agent.status.changed', done()) // queda programado para dentro de 2 min
  await worker.deactivate()
  const before = fake.calls.length
  fake.advance(10 * 60_000)
  await settle()
  assert.equal(fake.calls.length, before)
})

test('la foto junta el cerebro de soou panel y el uso de agentes de Orca', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  const shot = (await worker.request('soou.snapshot', {})) as Record<string, unknown> & { brain: { cerebro: { notas: number } } }
  assert.equal(shot.configured, true)
  assert.equal(shot.brain.cerebro.notas, 320)
  assert.deepEqual(shot.agents, [{ agent: 'claude', sessions: 1, tokens: 1200, messages: 5, running: 1, trend: [1200] }])
  const live = shot.live as { workspaces: { name: string; agents: { agent: string; state: string }[] }[] }
  assert.deepEqual(live.workspaces.map((w) => [w.name, w.agents.map((a) => a.state)]), [['soou · rama-demo', ['working']]])
  assert.equal(shot.status, 'soou · sin runs en curso')
  assert.deepEqual(worker.refusals, [])
  await worker.deactivate()
})

test('pedidos seguidos reusan el resumen; refresh lo recalcula', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  await worker.request('soou.snapshot', {})
  await worker.request('soou.snapshot', {})
  assert.equal(fake.panelCalls().length, 1)
  await worker.request('soou.snapshot', { refresh: true })
  assert.equal(fake.panelCalls().length, 2)
  fake.advance(61_000)
  await worker.request('soou.snapshot', {})
  assert.equal(fake.panelCalls().length, 3)
  await worker.deactivate()
})

test('sin carpeta la foto no ejecuta soou y pide configurarla', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake, {})
  const shot = (await worker.request('soou.snapshot', { refresh: true })) as { configured: boolean; brain: unknown }
  assert.equal(shot.configured, false)
  assert.equal(shot.brain, null)
  assert.deepEqual(fake.calls.filter((call) => call.file === 'python'), [])
  await assert.rejects(worker.request('soou.sync'), /Configura/)
  await worker.deactivate()
})

test('un soou panel que falla se informa y conserva el ultimo resumen bueno', async () => {
  const options: { panelOutput?: string | Error } = {}
  const fake = fakeDeps(options)
  const { worker } = await mount(fake)
  await worker.request('soou.snapshot', {})
  options.panelOutput = new Error('Traceback: boom')
  const shot = (await worker.request('soou.snapshot', { refresh: true })) as { brain: { cerebro: { notas: number } }; brainError: string }
  assert.equal(shot.brain.cerebro.notas, 320)
  assert.match(shot.brainError, /boom/)
  await worker.deactivate()
})

test('al terminar un sync el panel recibe la foto nueva', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  const pending = worker.request('soou.sync')
  await settle()
  fake.syncs[0].resolve('[distill-lite] 1 nota(s)\n')
  assert.equal(((await pending) as { ok: boolean }).ok, true)
  await settle()
  await settle()
  const posted = worker.posts.filter((post) => post.event === 'soou.snapshot')
  assert.equal(posted.length, 1)
  assert.equal((posted[0].payload as { lastSync: { summary: string } }).lastSync.summary, '[distill-lite] 1 nota(s)')
  await worker.deactivate()
})

test('los hooks de herramientas llegan al mapa en vivo y nunca frenan al agente', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  await worker.request('soou.live') // el panel mira
  const decision = await worker.hooks.fire('agent.tool.before', { agent: 'claude', workspaceId: 'w1', terminalId: 'term_1', tool: 'Task', input: { description: 'revisar' }, callId: 'c1' })
  assert.equal(decision.kind, 'continue')
  fake.advance(400)
  await settle()
  await settle()
  const posts = worker.posts.filter((post) => post.event === 'soou.live')
  assert.equal(posts.length, 1)
  const agent = (posts[0].payload as { workspaces: { agents: { tool: { name: string }; subagents: { label: string }[] }[] }[] }).workspaces[0].agents[0]
  assert.equal(agent.tool.name, 'Task')
  assert.deepEqual(agent.subagents.map((s) => s.label), ['revisar'])
  await worker.deactivate()
})

test('sin un panel mirando no se publica nada en vivo', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  await worker.hooks.fire('agent.tool.before', { agent: 'claude', workspaceId: 'w1', terminalId: 'term_1', tool: 'Bash', input: {} })
  fake.advance(1000)
  await settle()
  assert.equal(worker.posts.filter((post) => post.event === 'soou.live').length, 0)
  await worker.deactivate()
})

test('RAM y CPU salen de orca diagnostics, con cache y sin CLI no se piden', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  const r = (await worker.request('soou.resources')) as { memory: number; memoryHistory: number[]; cpu: number; cores: number; machinePercent: number }
  assert.equal(r.memory, 500)
  assert.deepEqual(r.memoryHistory, [100, 500]) // las historias se alinean por el final
  assert.equal(r.cpu, 6)
  assert.equal(r.cores, 12)
  await worker.request('soou.resources')
  assert.equal(fake.orcaCalls().length, 1)
  fake.advance(9_000)
  await worker.request('soou.resources')
  assert.equal(fake.orcaCalls().length, 2)
  await worker.deactivate()
  const none = fakeDeps({ noOrca: true })
  const { worker: other } = await mount(none)
  assert.equal(await other.request('soou.resources'), null)
  assert.equal(none.orcaCalls().length, 0)
  await other.deactivate()
})

test('la ficha de una nota: nombre validado, una sola corrida por nota y privadas sin contenido', async () => {
  const fake = fakeDeps()
  const { worker } = await mount(fake)
  const card = (await worker.request('soou.note', { name: 'proyecto-demo' })) as { encontrada: boolean; extracto: string }
  assert.equal(card.extracto, 'texto')
  await worker.request('soou.note', { name: 'proyecto-demo' })
  assert.equal(fake.noteCalls().length, 1)
  assert.deepEqual(await worker.request('soou.note', { name: 'secreta' }), { version: 1, name: 'secreta', encontrada: false })
  for (const bad of ['--help', '../wiki', 'a b', '', 'x'.repeat(200)]) {
    await assert.rejects(worker.request('soou.note', { name: bad }), /inválido/)
  }
  assert.equal(fake.noteCalls().length, 2)
  await worker.deactivate()
})

test('el mapa solo enfoca terminales y abre workspaces que mostro', async () => {
  const fake = fakeDeps()
  const { host, worker } = await mount(fake)
  await assert.rejects(worker.request('soou.focus', { terminalId: 'term_1' }), /No es una terminal/) // aun no hay foto
  await worker.request('soou.live')
  assert.deepEqual(await worker.request('soou.focus', { terminalId: 'term_1' }), { focused: true })
  await assert.rejects(worker.request('soou.focus', { terminalId: 'term_ajena' }), /No es una terminal/)
  assert.deepEqual(await worker.request('soou.openWorkspace', { workspaceId: 'w1' }), { opened: true })
  await assert.rejects(worker.request('soou.openWorkspace', { workspaceId: 'otro' }), /No es un workspace/)
  assert.deepEqual(host.callsOf('terminal.focus'), [{ terminalId: 'term_1' }])
  assert.deepEqual(host.callsOf('workspace.open'), [{ workspaceId: 'w1' }])
  assert.deepEqual(worker.refusals, [])
  await worker.deactivate()
})
