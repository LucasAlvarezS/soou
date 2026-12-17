import { assert, test } from 'orca/testing'
import { recordTrend, agentUsage, barFor, lastLine, parseBrain, readSettings, syncDelay, wantsSync } from './logic'

test('los ajustes invalidos o fuera de rango caen en valores seguros', () => {
  const s = readSettings({ 'soou.dir': '  ', python: 3, 'sync.minMinutes': 0, 'status.seconds': 99999 })
  assert.equal(s.dir, '')
  assert.equal(s.python, 'python')
  assert.equal(s.syncOnDone, true)
  assert.equal(s.minSyncMs, 30_000)
  assert.equal(s.statusMs, 600_000)
})

test('solo un turno terminado, con carpeta y opcion activa, pide sync', () => {
  const on = readSettings({ 'soou.dir': '/b' })
  assert.equal(wantsSync('done', on), true)
  assert.equal(wantsSync('working', on), false)
  assert.equal(wantsSync('blocked', on), false)
  assert.equal(wantsSync('done', readSettings({})), false)
  assert.equal(wantsSync('done', readSettings({ 'soou.dir': '/b', 'sync.onAgentDone': false })), false)
})

test('la espera entre syncs cuenta desde el inicio del anterior', () => {
  assert.equal(syncDelay(100, null, 50), 0)
  assert.equal(syncDelay(120, 100, 50), 30)
  assert.equal(syncDelay(200, 100, 50), 0)
})

test('lastLine toma la ultima linea con contenido', () => {
  assert.equal(lastLine('a\r\nb\n\n  \n'), 'b')
  assert.equal(lastLine(''), '')
})

test('la barra resume el estado de soou', () => {
  assert.equal(barFor('soou · sin runs en curso', null, null, true).text, 'soou')
  const decision = barFor('soou · run b2c3 espera tu decisión -> soou review b2c3', null, null, true)
  assert.equal(decision.text, 'soou: run b2c3 espera tu decisión')
  assert.equal(decision.tone, 'warning')
  assert.equal(barFor('soou · destilando 2/5 · desde 10:00', null, null, true).tone, 'accent')
  assert.equal(barFor(null, 'boom', null, true).tone, 'danger')
  assert.equal(barFor(null, null, null, false).tone, 'warning')
})

test('uso por agente: ventana de 24 h, las activas siempre cuentan, el que mas gasta primero', () => {
  const now = 10 * 86_400_000
  const usage = agentUsage(
    [
      { agent: 'codex', updatedAt: now - 1000, totalTokens: 500, messageCount: 4, running: false },
      { agent: 'claude', updatedAt: now - 2000, totalTokens: 9000, messageCount: 20, running: true },
      { agent: 'claude', updatedAt: now - 3 * 86_400_000, totalTokens: 7000, messageCount: 9, running: true },
      { agent: 'claude', updatedAt: now - 2 * 86_400_000, totalTokens: 99999, messageCount: 99, running: false },
      { agent: 'gemini', updatedAt: now - 5000, totalTokens: -3, messageCount: 1, running: false }
    ],
    now,
    86_400_000
  )
  assert.deepEqual(usage, [
    { agent: 'claude', sessions: 2, tokens: 16000, messages: 29, running: 2, trend: [] },
    { agent: 'codex', sessions: 1, tokens: 500, messages: 4, running: 0, trend: [] },
    { agent: 'gemini', sessions: 1, tokens: 0, messages: 1, running: 0, trend: [] }
  ])
})

test('parseBrain acepta la version 1 y rechaza lo demas con un mensaje legible', () => {
  const ok = { version: 1, cerebro: {}, grafo: {}, sync: {} }
  assert.equal(parseBrain(JSON.stringify(ok)).version, 1)
  assert.throws(() => parseBrain('Traceback: boom'), /no devolvió JSON/)
  assert.throws(() => parseBrain(JSON.stringify({ ...ok, version: 2 })), /versión 2/)
})

test('la tendencia de tokens junta muestras cercanas y guarda las ultimas', () => {
  const history = new Map<string, { at: number; tokens: number }[]>()
  const row = (tokens: number) => [{ agent: 'claude', sessions: 1, tokens, messages: 1, running: 1, trend: [] }]
  recordTrend(history, row(10), 0)
  recordTrend(history, row(12), 10_000)   // menos de 25 s: actualiza la ultima
  recordTrend(history, row(20), 30_000)
  assert.deepEqual(history.get('claude'), [{ at: 0, tokens: 12 }, { at: 30_000, tokens: 20 }])
  for (let i = 0; i < 100; i++) recordTrend(history, row(i), 60_000 + i * 30_000)
  assert.equal(history.get('claude')?.length, 60)
})
