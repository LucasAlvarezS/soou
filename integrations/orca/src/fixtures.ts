// Datos de prueba compartidos por los tests (los tests no pueden importarse entre si).
import type { BrainSummary, Live } from './protocol'

export function brainFixture(): BrainSummary {
  return {
    version: 1,
    generado: '2026-12-17T10:00:00',
    cerebro: { notas: 320, aristas: 1240, conceptos: 140, cobertura: 93, privadas: 1, verticales: [['code', 150], ['docs', 80], ['ops', 40], ['web', 30], ['data', 20]] },
    grafo: {
      nodes: [
        { id: 'proyecto-demo', vert: 'docs', deg: 3 },
        { id: '<script>x</script>', vert: 'code', deg: 1 },
        { id: 'c', vert: 'code', deg: 2 }
      ],
      edges: [[0, 1], [0, 2]]
    },
    sync: {
      ultimo: '2026-12-17T10:25:00',
      ultimo_con_notas: '2026-12-17T10:04:00',
      creadas: ['sesion-claude-code-abc'],
      sesiones: { total: 120, pendientes: 2, codex: 20, claude_code: 100 }
    },
    recientes: [{ name: 'nota-reciente', type: 'event', vert: 'code', updated: '2026-12-17' }],
    consultas: { dias: 7, total: 117, por_origen: [['hook', 111], ['mcp', 6]] },
    series: {
      dias: 30,
      desde: '2026-11-18',
      sesiones: [...Array(27).fill(1), 3, 7, 10],
      consultas: [...Array(27).fill(2), 23, 2, 25],
      notas: [...Array(27).fill(0), 1, 7, 14]
    },
    runs: [{ id: 'b2c3', tipo: 'run', tarea: 'arreglar el login', estado: 'decision', fase: 'esperando tu decision', agente: 'codex', pasos: [] }]
  }
}

export function liveFixture(): Live {
  return {
    at: Date.parse('2026-12-17T10:28:00'),
    error: null,
    workspaces: [
      {
        id: 'w1',
        name: 'soou · rama-demo',
        agents: [
          {
            terminalId: 'term_1',
            title: 'plugin de orca',
            agent: 'claude',
            state: 'working',
            since: Date.parse('2026-12-17T10:20:00'),
            task: null,
            tool: { name: 'Bash', since: Date.parse('2026-12-17T10:27:48') },
            subagents: [{ id: 'c1', label: 'revisar tests', since: Date.parse('2026-12-17T10:27:00') }]
          },
          { terminalId: 'term_2', title: 'otro', agent: 'codex', state: 'waiting', since: Date.parse('2026-12-17T10:25:00'), task: null, tool: null, subagents: [] }
        ]
      }
    ]
  }
}
