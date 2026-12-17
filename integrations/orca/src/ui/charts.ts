// Graficos chicos en SVG: un area con tooltip y cruz al pasar el mouse, y una linea minima para
// las filas. Una sola serie cada uno, asi que no llevan leyenda: el titulo de la tarjeta la nombra.
import { esc } from './format'

const MONTHS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic']

/** "17 dic" para el dia `offset` contado desde `desde` (AAAA-MM-DD). */
export function dayLabel(desde: string, offset: number): string {
  const [y, m, d] = desde.split('-').map(Number)
  const date = new Date(Date.UTC(y, m - 1, d + offset))
  return `${date.getUTCDate()} ${MONTHS[date.getUTCMonth()]}`
}

/**
 * Area de una serie. Cada punto tiene una franja invisible mas ancha que la marca: al pasar el
 * mouse muestra la cruz y el tooltip que da `tip(i, valor)`. `floor` fija el minimo del eje
 * (0 para cuentas; la RAM se ve mejor con su propio minimo).
 */
export function areaChart(values: readonly number[], tip: (i: number, v: number) => string, aria: string, floor: 'zero' | 'auto' = 'zero'): string {
  const w = 160
  const h = 34
  const top = 3
  const n = values.length
  if (n === 0) return `<svg class="area" viewBox="0 0 ${w} ${h}" aria-hidden="true"><line class="flat" x1="0" y1="${h - 1}" x2="${w}" y2="${h - 1}"/></svg>`
  const max = Math.max(...values)
  const min = floor === 'zero' ? 0 : Math.min(...values)
  const span = Math.max(floor === 'zero' ? 1 : max * 0.02, max - min)
  const x = (i: number) => (n === 1 ? w / 2 : (i / (n - 1)) * w)
  const y = (v: number) => top + (h - top - 1) * (1 - (v - min) / span)
  const line = values.map((v, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join(' ')
  const area = `${line} L${x(n - 1).toFixed(1)} ${h} L${x(0).toFixed(1)} ${h} Z`
  const band = w / Math.max(1, n - 1)
  const hits = values
    .map((v, i) => {
      const cx = x(i)
      return `<g class="hit"><rect x="${(cx - band / 2).toFixed(1)}" y="0" width="${band.toFixed(1)}" height="${h}"/><line x1="${cx.toFixed(1)}" y1="0" x2="${cx.toFixed(1)}" y2="${h}"/><circle cx="${cx.toFixed(1)}" cy="${y(v).toFixed(1)}" r="2.4"/><title>${esc(tip(i, v))}</title></g>`
    })
    .join('')
  const last = values[n - 1]
  return `<svg class="area" viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(aria)}"><path class="fill" d="${area}"/><path class="stroke" d="${line}"/><circle class="now" cx="${x(n - 1).toFixed(1)}" cy="${y(last).toFixed(1)}" r="2"/>${hits}</svg>`
}

/** Linea minima para una fila; sin ejes ni hover propio (la fila ya dice el numero). */
export function sparkline(values: readonly number[]): string {
  const w = 56
  const h = 18
  if (values.length < 2) return `<svg class="spark" viewBox="0 0 ${w} ${h}" aria-hidden="true"><line class="flat" x1="0" y1="${h - 2}" x2="${w}" y2="${h - 2}"/></svg>`
  const min = Math.min(...values)
  const span = Math.max(1, Math.max(...values) - min)
  const points = values
    .map((v, i) => `${((i / (values.length - 1)) * w).toFixed(1)},${(h - 2 - ((v - min) / span) * (h - 4)).toFixed(1)}`)
    .join(' ')
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${points}"/></svg>`
}
