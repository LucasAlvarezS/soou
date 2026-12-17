// El panel: pide la foto al worker, la dibuja, recuerda tema, rango y pestaña, y mantiene vivo
// el mapa de orquestacion con lo que el worker publica.
import type { Live, NoteCard, Snapshot } from '../protocol'
import { DEFAULT_UI, mapBody, neighbors, renderPanel, type NoteState, type Range, type Tab, type Theme, type UiState } from './view'

const REFRESH_MS = 30_000
/** Con el mapa a la vista, los tiempos ("Bash · 12 s") se refrescan aunque nada cambie. */
const LIVE_MS = 5_000
const THEMES: Theme[] = ['auto', 'light', 'dark']

const root = document.documentElement
const app = document.getElementById('app') as HTMLElement
let current: Snapshot | null = null
let lastError: string | null = null
let ui: UiState = { ...DEFAULT_UI }
/** Fichas de notas ya pedidas, por nombre. */
const notes = new Map<string, NoteState>()

function applyTheme(): void {
  if (ui.theme === 'auto') delete root.dataset.theme
  else root.dataset.theme = ui.theme
}

function draw(): void {
  app.innerHTML = renderPanel(current, ui, current ? null : lastError, ui.selected ? notes.get(ui.selected) : undefined)
}

/** Elige una nota: la marca en el grafo y pide su ficha al worker (una vez). */
function select(name: string | null): void {
  ui = { ...ui, selected: name }
  draw()
  if (!name || notes.get(name)?.card) return
  notes.set(name, { card: null, error: null })
  orca.plugin.request('soou.note', { name }).then(
    (card: NoteCard) => {
      notes.set(name, { card, error: null })
      if (ui.selected === name) draw()
    },
    (error: unknown) => {
      notes.set(name, { card: null, error: error instanceof Error ? error.message : String(error) })
      if (ui.selected === name) draw()
    }
  )
}

/** Hover: el nodo, sus vecinos y sus enlaces se resaltan; el resto se atenua. Sin redibujar. */
function hover(index: number | null): void {
  const svg = app.querySelector('svg.graph')
  if (!svg || !current?.brain) return
  svg.classList.toggle('hovering', index !== null)
  svg.querySelectorAll('.hv').forEach((el) => el.classList.remove('hv'))
  if (index === null) return
  const near = new Set([index, ...neighbors(current.brain)[index]])
  svg.querySelectorAll<SVGElement>('circle[data-i]').forEach((el) => {
    if (near.has(Number(el.dataset.i))) el.classList.add('hv')
  })
  svg.querySelectorAll<SVGElement>('line[data-a]').forEach((el) => {
    if (Number(el.dataset.a) === index || Number(el.dataset.b) === index) el.classList.add('hv')
  })
}

/** Clic (o Enter) en un nodo del grafo o del mapa. Devuelve si lo atendio. */
function activate(el: Element): boolean {
  const node = el.closest<SVGElement>('circle[data-i]')
  if (node && current?.brain) {
    const id = current.brain.grafo.nodes[Number(node.dataset.i)]?.id ?? null
    select(id === ui.selected ? null : id)
    return true
  }
  const terminal = el.closest<SVGElement>('[data-terminal]')
  if (terminal) {
    orca.plugin.request('soou.focus', { terminalId: terminal.dataset.terminal ?? '' }).catch(report)
    return true
  }
  const workspace = el.closest<SVGElement>('[data-workspace]')
  if (workspace) {
    orca.plugin.request('soou.openWorkspace', { workspaceId: workspace.dataset.workspace ?? '' }).catch(report)
    return true
  }
  return false
}

/** Solo el mapa, para no redibujar todo el panel con cada herramienta que usa un agente. */
function drawMap(): void {
  const map = document.getElementById('map')
  if (map && current) map.innerHTML = mapBody(current.live, current.brain, Date.now())
}

function accept(next: Snapshot): void {
  current = next
  lastError = null
  draw()
}

function acceptLive(live: Live): void {
  if (!current) return
  current = { ...current, live }
  if (ui.tab === 'mapa') drawMap()
}

function report(error: unknown): void {
  lastError = error instanceof Error ? error.message : String(error)
  draw()
}

function load(refresh = false): void {
  orca.plugin.request('soou.snapshot', { refresh }).then(accept, report)
}

function save(): void {
  // La nota elegida no se guarda: al volver a abrir el panel arranca sin ficha.
  const { selected: _selected, ...keep } = ui
  void orca.storage.set('ui', keep).catch(() => {})
}

app.addEventListener('mouseover', (event) => {
  const node = (event.target as Element).closest<SVGElement>('circle[data-i]')
  hover(node ? Number(node.dataset.i) : null)
})
app.addEventListener('mouseleave', () => hover(null))
app.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && ui.selected) select(null)
  else if ((event.key === 'Enter' || event.key === ' ') && activate(event.target as Element)) event.preventDefault()
})

app.addEventListener('click', (event) => {
  if (activate(event.target as Element)) return
  const target = (event.target as HTMLElement).closest('button') as HTMLButtonElement | null
  if (!target || target.disabled) return
  if (target.id === 'sync') {
    target.disabled = true
    target.textContent = 'Sincronizando…'
    // Un sync puede tardar; el worker publica la foto nueva al terminar.
    orca.plugin.request('soou.sync', undefined, { timeoutMs: 120_000 }).then(() => load(), report)
    return
  }
  const { range, tab, note } = target.dataset
  if (note) return select(note)
  if ('close' in target.dataset) return select(null)
  if (range) ui = { ...ui, range: Number(range) as Range }
  else if (tab) ui = { ...ui, tab: tab as Tab }
  else if ('themeNext' in target.dataset) ui = { ...ui, theme: THEMES[(THEMES.indexOf(ui.theme) + 1) % THEMES.length] }
  else return
  applyTheme()
  save()
  draw()
  if (tab === 'mapa') orca.plugin.request('soou.live').then(acceptLive, () => {})
})

// Sin animaciones para quien las pidio apagadas: las particulas SMIL no obedecen a CSS.
const still = window.matchMedia('(prefers-reduced-motion: reduce)')
const syncMotion = () => root.classList.toggle('still', still.matches)
still.addEventListener('change', syncMotion)
syncMotion()

orca.plugin.on('soou.snapshot', accept)
orca.plugin.on('soou.live', acceptLive)
orca.settings.onDidChange(() => load(true))
setInterval(() => {
  if (document.visibilityState !== 'hidden') load()
}, REFRESH_MS)
setInterval(() => {
  if (document.visibilityState !== 'hidden' && ui.tab === 'mapa') orca.plugin.request('soou.live').then(acceptLive, () => {})
}, LIVE_MS)

orca.storage
  .get('ui')
  .then((saved) => {
    if (saved && typeof saved === 'object' && !Array.isArray(saved)) ui = { ...DEFAULT_UI, ...(saved as Partial<UiState>) }
  })
  .catch(() => {})
  .finally(() => {
    applyTheme()
    draw()
    load()
  })
