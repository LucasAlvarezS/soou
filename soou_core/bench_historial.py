"""`soou eval --historial`: como le fue a soou con TUS runs reales, sin gastar nada.

Lee lo que soou ya registra:
- runs/trazas.jsonl: cada intento de cada agente (estado, codigo de error,
  duracion, modelo, costo cuando el agente lo informa), desde que existe;
- runs/eventos/: los runs del bus (validacion, reparaciones, revision y tu
  decision de aceptar o descartar), de los ultimos EVENTOS_DIAS dias.

Separa el uso real de los benchmarks (modos eval y conformidad) y dice siempre
con cuantos datos se calcula cada cifra: con pocos runs, una tasa no prueba nada.

Capa superior: lee trazas y eventos; no lanza agentes."""

import json
import statistics
from collections import Counter, defaultdict

from soou_core import eventos, sesiones

MODOS_BENCHMARK = {"eval", "conformidad"}
MINIMO_PARA_CONCLUIR = 30     # bajo esto, las tasas se muestran pero no se interpretan


def _trazas() -> list:
    f = sesiones._runs_dir() / "trazas.jsonl"
    if not f.exists():
        return []
    out = []
    for l in f.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(l))
        except Exception:
            continue
    return out


def por_modo(trazas: list) -> dict:
    """{modo: {intentos, ok, errores (codigo->n), duracion_mediana_s, costo_usd, con_costo}}."""
    grupos = defaultdict(list)
    for r in trazas:
        if r.get("gen_ai.operation.name") != "execute_step":
            continue
        modo = r.get("soou.mode") or "?"
        if modo in MODOS_BENCHMARK:
            continue
        if r.get("soou.estado") in ("rechazado",):      # el agente no podia cumplir el modo
            continue
        grupos[modo].append(r)
    out = {}
    for modo, filas in sorted(grupos.items()):
        dur = [r["duration_ms"] / 1000 for r in filas if r.get("duration_ms")]
        costos = [r["soou.cost_usd"] for r in filas if r.get("soou.cost_usd")]
        out[modo] = {
            "intentos": len(filas),
            "ok": sum(1 for r in filas if r.get("soou.status") == "ok"),
            "errores": dict(Counter(r.get("soou.error_code") for r in filas
                                    if r.get("soou.status") != "ok" and r.get("soou.error_code"))),
            "duracion_mediana_s": round(statistics.median(dur), 1) if dur else None,
            "costo_usd": round(sum(costos), 2), "con_costo": len(costos),
            "agentes": dict(Counter(r.get("gen_ai.agent.name") for r in filas)),
        }
    return out


def por_run() -> dict:
    """Resultado de los runs de escritura del bus: validacion, reparacion, revision,
    decision y costo por run."""
    filas = []
    for rid in eventos.runs(1000):
        s = eventos.resumen(rid)
        if s.get("tipo") != "run" or not s.get("wt") and not s.get("rama"):
            continue
        costo = sum(float((i.get("uso") or {}).get("costo_usd") or 0) for i in s["intentos"])
        filas.append({"run": rid, "estado": s["estado"],
                      "veredicto": (s.get("validacion") or {}).get("veredicto"),
                      "reparaciones": len(s.get("reparaciones") or []),
                      "revision": ((s.get("revisiones") or [{}])[-1]).get("veredicto"),
                      "decision": s.get("decision") or
                      ("pendiente" if s.get("decision_pendiente") else None),
                      "costo_usd": round(costo, 3), "duracion_s": s["transcurrido_s"]})
    n = len(filas)
    decididos = [f for f in filas if f["decision"] in ("aceptado", "descartado")]
    return {
        "runs": n,
        "estados": dict(Counter(f["estado"] for f in filas)),
        "veredictos": dict(Counter(f["veredicto"] for f in filas if f["veredicto"])),
        "con_reparacion": sum(1 for f in filas if f["reparaciones"]),
        "revisados": dict(Counter(f["revision"] for f in filas if f["revision"])),
        "decisiones": dict(Counter(f["decision"] for f in filas if f["decision"])),
        "aceptados_de_decididos": (sum(1 for f in decididos if f["decision"] == "aceptado"),
                                   len(decididos)),
        "costo_total_usd": round(sum(f["costo_usd"] for f in filas), 2),
        "costo_mediano_usd": round(statistics.median([f["costo_usd"] for f in filas]), 3)
        if filas else None,
        "duracion_mediana_s": round(statistics.median([f["duracion_s"] for f in filas]))
        if filas else None,
        "filas": filas,
    }


def evaluar() -> dict:
    trazas = _trazas()
    reales = [r for r in trazas if r.get("soou.mode") not in MODOS_BENCHMARK]
    return {"desde": trazas[0].get("ts") if trazas else None,
            "hasta": trazas[-1].get("ts") if trazas else None,
            "trazas_reales": len(reales), "por_modo": por_modo(trazas), "por_run": por_run()}


def _tasa(ok, n) -> str:
    if not n:
        return "-"
    marca = "" if n >= MINIMO_PARA_CONCLUIR else " (pocos datos)"
    return f"{ok}/{n} = {100 * ok / n:.0f}%{marca}"


def imprimir(inf: dict):
    print(f"== eval historial · tus runs reales · {str(inf['desde'])[:10]} a "
          f"{str(inf['hasta'])[:10]} · {inf['trazas_reales']} intentos (sin benchmarks) ==")
    print("\nintentos de agente por modo")
    for modo, m in inf["por_modo"].items():
        costo = (f"{m['costo_usd']} USD en {m['con_costo']} con costo informado"
                 if m["con_costo"] else "sin costo informado")
        print(f"  {modo:10} exito {_tasa(m['ok'], m['intentos']):28} mediana "
              f"{m['duracion_mediana_s']}s · {costo}")
        if m["errores"]:
            print(f"  {'':10} errores: " + ", ".join(f"{k} x{v}" for k, v in m["errores"].items()))
    r = inf["por_run"]
    print(f"\nruns de escritura en el bus: {r['runs']}")
    if r["runs"]:
        a, d = r["aceptados_de_decididos"]
        print(f"  estados     {r['estados']}")
        print(f"  validacion  {r['veredictos']}  · con reparacion: {r['con_reparacion']}")
        print(f"  revision    {r['revisados'] or '-'}")
        print(f"  decision    {r['decisiones']}  · aceptados de los decididos: {_tasa(a, d)}")
        print(f"  costo       total {r['costo_total_usd']} USD · mediana por run "
              f"{r['costo_mediano_usd']} USD · duracion mediana {r['duracion_mediana_s']}s")
    if inf["trazas_reales"] < MINIMO_PARA_CONCLUIR or r["runs"] < MINIMO_PARA_CONCLUIR:
        print(f"\n[!] menos de {MINIMO_PARA_CONCLUIR} casos: las tasas describen lo que paso, "
              "no prueban como rinde soou.")


def cmd_eval_historial(args):
    inf = evaluar()
    imprimir(inf)
    if getattr(args, "json", False):
        print(json.dumps({k: v for k, v in inf.items() if k != "por_run"} |
                         {"por_run": {k: v for k, v in inf["por_run"].items() if k != "filas"}},
                         ensure_ascii=False))
