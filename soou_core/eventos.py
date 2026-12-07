"""Bus de eventos de los runs: lo que el harness hace, en vivo y para despues.

Cada run deja runs/eventos/<run_id>.jsonl, de solo agregar: clasificacion,
contexto entregado, plan, cada agente (inicio, latido, salida, fin), fallback,
validacion, rama y decision. Lo leen la vista en vivo del CLI (`soou run`,
`soou watch`), el recibo (`soou receipt`), la revision (`soou review`), el aviso
en el CLI del agente (hook de recall) y la UI. Un solo origen de verdad: lo que
se muestra es lo que paso, no una reconstruccion.

Ademas: runs/consultas.jsonl (que notas recibio cada consulta: hook, MCP o run)
y log.md, la bitacora cronologica legible del patron LLM-Wiki.

Capa memory: importa solo rutas, config, sesiones y procesos. Escribir un evento nunca
tumba a quien lo emite."""

import datetime as dt
import json
import os
import re
import threading
import time
from pathlib import Path
from soou_core import procesos, rutas, sesiones

# fases que cierran un run; un run sin cierre y sin señales es "interrumpido"
SIN_SENALES_S = 180
MAX_EVENTOS_SALIDA = 400          # lineas de salida de un agente que se guardan por intento

_observadores: list = []
_abiertos: set = set()            # runs abiertos por ESTE proceso (para cerrarlos si algo explota)
_lock = threading.Lock()


def _ahora() -> str:
    return dt.datetime.now().isoformat(timespec="milliseconds")


def carpeta() -> Path:
    return sesiones._runs_dir() / "eventos"


def _seguro(run_id: str) -> str:
    return re.sub(r"[^\w.-]", "_", str(run_id))[:80]


def archivo(run_id: str) -> Path:
    return carpeta() / f"{_seguro(run_id)}.jsonl"


# --------------------------------------------------------------- emitir y observar

def emitir(run_id: str, tipo: str, **datos) -> dict | None:
    """Agrega un evento al run y avisa a los observadores de este proceso."""
    if not run_id:
        return None
    fila = {"ts": _ahora(), "run": run_id, "tipo": tipo, **datos}
    if tipo in ("run_inicio", "reanudado"):
        fila.setdefault("pid", os.getpid())     # quien corre el run (ver resumen)
    try:
        f = archivo(run_id)
        f.parent.mkdir(parents=True, exist_ok=True)
        linea = json.dumps(fila, ensure_ascii=False, default=str) + "\n"
        with _lock, f.open("a", encoding="utf-8") as out:      # una linea entera por write
            out.write(linea)
    except Exception:
        pass
    if tipo in ("run_inicio", "reanudado"):
        _abiertos.add(run_id)
    elif tipo == "run_fin":
        _abiertos.discard(run_id)
        _anotar_fin(run_id, fila)
    elif tipo == "decision":
        anotar("decision", f"{run_id} · {fila.get('accion', '')}"
               + (f" · {fila['rama']}" if fila.get("rama") else ""))
    for fn in list(_observadores):
        try:
            fn(fila)
        except Exception:
            pass
    return fila


def esta_abierto(run_id: str) -> bool:
    return run_id in _abiertos


def cerrar_abiertos(estado: str = "interrumpido", motivo: str = ""):
    """Cierra los runs que este proceso abrio y no cerro (excepcion, Ctrl+C)."""
    for rid in list(_abiertos):
        emitir(rid, "run_fin", estado=estado, motivo=motivo)


class observar:
    """`with eventos.observar(fn):` -> fn(evento) para cada evento de este proceso."""

    def __init__(self, fn):
        self.fn = fn

    def __enter__(self):
        _observadores.append(self.fn)
        return self

    def __exit__(self, *exc):
        try:
            _observadores.remove(self.fn)
        except ValueError:
            pass
        return False


# --------------------------------------------------------------- leer y resumir

def leer(run_id: str) -> list:
    f = archivo(run_id)
    if not f.exists():
        return []
    filas = []
    for l in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            filas.append(json.loads(l))
        except Exception:
            continue
    return filas


def runs(n: int = 20) -> list:
    """Ids de los runs con eventos, el mas reciente primero."""
    c = carpeta()
    if not c.exists():
        return []
    fs = sorted(c.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [p.stem for p in fs[:n]]


def buscar(parcial: str) -> str | None:
    """Id completo a partir de un prefijo o sufijo unico (p.ej. '3ba4')."""
    parcial = (parcial or "").strip()
    if not parcial:
        return None
    if archivo(parcial).exists():
        return parcial
    hits = [r for r in runs(500) if parcial in r]
    return hits[0] if len(hits) == 1 else None


def _seg(ts: str) -> float:
    try:
        return dt.datetime.fromisoformat(ts).timestamp()
    except Exception:
        return 0.0


def resumen(run_id: str, filas: list | None = None, ahora: float | None = None) -> dict:
    """Estado derivado de los eventos: fase, paso, agente, tiempos, contexto,
    intentos, validacion, rama y decision."""
    filas = leer(run_id) if filas is None else filas
    ahora = ahora or time.time()
    r = {"run": run_id, "tarea": "", "origen": "", "tipo": "run", "nivel": "",
         "inicio": "", "fin": "", "estado": "desconocido", "fase": "", "paso": "",
         "pasos": [], "agente": "", "modelo": "", "intentos": [], "contextos": [],
         "validacion": None, "rama": "", "wt": "", "root": "", "decision": None,
         "decision_pendiente": False, "uso": {}, "transcurrido_s": 0, "ultima_salida": "",
         "reparaciones": []}
    if not filas:
        return r
    r["inicio"] = filas[0]["ts"]
    abierto = False
    pid = None
    for e in filas:
        t = e.get("tipo")
        if t in ("run_inicio", "reanudado"):
            pid = e.get("pid") or pid
        if t in ("lanzado", "run_inicio"):
            for k in ("tarea", "origen", "nivel", "tipo_run"):
                if e.get(k):
                    r["tipo" if k == "tipo_run" else k] = e[k]
            if t == "run_inicio":
                abierto = True
                r["estado"], r["fase"] = "corriendo", "clasificado"
            else:
                r["estado"], r["fase"] = "lanzado", "esperando que arranque"
        elif t == "reanudado":
            abierto = True
            r["estado"], r["fase"] = "corriendo", "reanudado"
        elif t == "contexto":
            r["contextos"].append(e)
            r["fase"] = "contexto listo"
        elif t == "plan":
            r["pasos"] = [{"sub": s, "estado": "pendiente", "agente": ""}
                          for s in e.get("subtareas") or []]
            r["fase"] = "plan listo"
        elif t == "paso_inicio":
            r["paso"] = e.get("paso", "")
            i = e.get("indice")
            if isinstance(i, int) and i < len(r["pasos"]):
                r["pasos"][i]["estado"] = "corriendo"
        elif t == "paso_fin":
            i = e.get("indice")
            if isinstance(i, int) and i < len(r["pasos"]):
                r["pasos"][i]["estado"] = e.get("estado", "")
        elif t == "worktree":
            r["rama"], r["wt"], r["root"] = e.get("rama", ""), e.get("wt", ""), e.get("root", "")
            if e.get("base"):              # commit de partida: contra el se valida
                r["base"] = e["base"]
            if e.get("huella"):            # estado del repo del usuario al empezar
                r["huella"] = e["huella"]
        elif t == "agente_inicio":
            r["agente"], r["modelo"] = e.get("agente", ""), e.get("modelo") or ""
            r["fase"] = f"{r['agente']} trabajando"
            i = e.get("indice")
            if isinstance(i, int) and i < len(r["pasos"]):
                r["pasos"][i]["agente"] = r["agente"]
        elif t == "salida":
            r["ultima_salida"] = (e.get("lineas") or [""])[-1]
        elif t == "agente_fin":
            r["intentos"].append(e)
            for k, v in (e.get("uso") or {}).items():
                if isinstance(v, (int, float)):
                    r["uso"][k] = r["uso"].get(k, 0) + v
            r["fase"] = f"{e.get('agente', '')} termino ({e.get('estado', '')})"
        elif t == "fallback":
            r["fase"] = f"fallback: {e.get('de', '')} -> siguiente"
        elif t == "validacion":
            r["validacion"] = e
            r["fase"] = "validado" if e.get("veredicto") != "fallo" else "validación con fallos"
        elif t == "reparacion":
            r["reparaciones"].append({"intento": e.get("intento"), "fallas": e.get("fallas") or [],
                                      "agente": e.get("agente"), "ok": None})
            r["fase"] = f"reparando ({', '.join(e.get('fallas') or [])})"
        elif t == "reparacion_fin":
            if r["reparaciones"]:
                r["reparaciones"][-1]["ok"] = e.get("ok")
        elif t == "revision":
            r["revision"] = e                       # la ultima ronda manda
            r.setdefault("revisiones", []).append(e)
            r["fase"] = f"revisado: {e.get('veredicto')}"
        elif t == "correccion":
            r["fase"] = f"corrigiendo {e.get('bloqueantes')} bloqueante(s) de la revisión"
        elif t == "run_fin":
            abierto = False
            r["fin"] = e["ts"]
            r["estado"] = e.get("estado", "fin")
            r["decision_pendiente"] = bool(e.get("decision_pendiente"))
            for k in ("rama", "wt", "root"):
                if e.get(k):
                    r[k] = e[k]
            r["fase"] = "esperando tu decision" if r["decision_pendiente"] else "terminado"
            if e.get("motivo"):
                r["motivo"] = e["motivo"]
        elif t == "decision":
            r["decision"] = e.get("accion")
            r["decision_pendiente"] = False
            r["fase"] = f"decision: {r['decision']}"
    ultimo = _seg(filas[-1]["ts"])
    fin = _seg(r["fin"]) if r["fin"] else ahora
    r["transcurrido_s"] = int(max(fin - _seg(r["inicio"]), 0))
    if abierto and pid and not procesos.vivo(pid):
        # el proceso de soou que corria el run ya no existe (kill, terminal
        # cerrada): se sabe al instante, sin esperar SIN_SENALES_S. Su guardian
        # ya mato al agente (procesos.guardian).
        r["estado"] = "interrumpido"
        r["fase"] = "el proceso de soou termino sin cerrar el run"
    elif abierto and ahora - ultimo > SIN_SENALES_S:
        r["estado"] = "interrumpido"
        r["fase"] = f"sin señales hace {int((ahora - ultimo) // 60)} min (proceso cortado?)"
    return r


def activos(n: int = 30, ahora: float | None = None) -> list:
    """Runs corriendo ahora (con señales recientes) o lanzados que aun no arrancan."""
    out = []
    for rid in runs(n):
        s = resumen(rid, ahora=ahora)
        if s["estado"] in ("corriendo", "lanzado"):
            out.append(s)
    return out


def _marca_aviso(run_id: str) -> Path:
    return carpeta() / f"{_seguro(run_id)}.avisado"


def por_avisar(n: int = 30, horas: int = 24) -> list:
    """Runs terminados en las ultimas `horas` que el CLI del agente aun no anuncio."""
    limite = time.time() - horas * 3600
    out = []
    for rid in runs(n):
        if _marca_aviso(rid).exists():
            continue
        s = resumen(rid)
        if s["fin"] and _seg(s["fin"]) >= limite and s["tipo"] == "run":
            out.append(s)
    return out


def marcar_avisado(run_id: str):
    try:
        _marca_aviso(run_id).write_text(_ahora(), encoding="utf-8")
    except Exception:
        pass


# --------------------------------------------------------------- textos cortos

def dur(seg) -> str:
    seg = int(seg or 0)
    return f"{seg // 60}m{seg % 60:02d}s" if seg >= 60 else f"{seg}s"


def corto(run_id: str) -> str:
    """Sufijo legible del id (run-20261201-143536-3ba4 -> 3ba4)."""
    return str(run_id).rsplit("-", 1)[-1]


def linea_estado(s: dict) -> str:
    """Una linea para el hook y `watch`: que esta haciendo el run ahora."""
    tarea = " ".join((s.get("tarea") or "").split())[:60]
    partes = [f"run {corto(s['run'])}"]
    if tarea:
        partes.append(f"«{tarea}»")
    total = len(s.get("pasos") or [])
    if total:
        hechos = sum(1 for p in s["pasos"] if p.get("estado") == "ok")
        partes.append(f"paso {min(hechos + 1, total)}/{total}" if s["estado"] == "corriendo"
                      else f"{hechos}/{total} pasos")
    if s["estado"] == "corriendo" and s.get("agente"):
        partes.append(s["agente"] + (f"·{s['modelo']}" if s.get("modelo") else ""))
    partes.append(s.get("fase") or s.get("estado"))
    partes.append(dur(s.get("transcurrido_s")))
    return " · ".join(p for p in partes if p)


# --------------------------------------------------------------- consultas (uso del cerebro)

def consulta(origen: str, prompt: str, notas: list, usados: int = 0, presupuesto: int = 0,
             run_id: str = ""):
    """Registra que notas recibio una consulta: hook, mcp, run. Responde a
    '¿los agentes consultan a soou?' con datos, no con suposiciones."""
    try:
        f = sesiones._runs_dir() / "consultas.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        fila = {"ts": _ahora(), "origen": origen,
                "prompt": " ".join((prompt or "").split())[:160],
                "notas": list(notas)[:12], "usados": usados, "presupuesto": presupuesto}
        if run_id:
            fila["run"] = run_id
        with _lock, f.open("a", encoding="utf-8") as out:
            out.write(json.dumps(fila, ensure_ascii=False) + "\n")
    except Exception:
        pass


def leer_consultas(dias: int = 7) -> list:
    f = sesiones._runs_dir() / "consultas.jsonl"
    if not f.exists():
        return []
    limite = time.time() - dias * 86400
    out = []
    for l in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(l)
        except Exception:
            continue
        if _seg(r.get("ts", "")) >= limite:
            out.append(r)
    return out


# --------------------------------------------------------------- log.md (bitacora)

def bitacora() -> Path:
    """log.md junto a la carpeta de runs (por defecto, la raiz de datos de soou).
    Si el usuario movio runs_dir a otro disco, la bitacora se queda en la raiz."""
    try:
        from soou_core import config
        if config.load_config().get("runs_dir"):
            return rutas.ROOT / "log.md"
    except Exception:
        pass
    return sesiones._runs_dir().parent / "log.md"


def anotar(operacion: str, texto: str):
    """Una entrada en log.md con el prefijo del gist, grep-able:
    `grep "^## \\[" log.md | tail -5`. Solo agregar; nunca reescribe."""
    try:
        f = bitacora()
        nuevo = not f.exists()
        with _lock, f.open("a", encoding="utf-8") as out:
            if nuevo:
                out.write("# Bitácora de soou\n\nRegistro cronológico, de solo agregar: "
                          "runs, decisiones, destilado e ingest.\n\n")
            out.write(f"## [{dt.datetime.now():%Y-%m-%d %H:%M}] {operacion} | "
                      f"{' '.join(str(texto).split())[:300]}\n")
    except Exception:
        pass


def _anotar_fin(run_id: str, fin: dict):
    s = resumen(run_id)
    agentes_ = sorted({i.get("agente", "") for i in s["intentos"] if i.get("agente")})
    partes = [f"«{' '.join((s['tarea'] or '').split())[:90]}»" if s["tarea"] else run_id,
              fin.get("estado", "")]
    if agentes_:
        partes.append(", ".join(agentes_))
    partes.append(dur(s["transcurrido_s"]))
    if fin.get("rama"):
        partes.append("rama " + fin["rama"])
    anotar(s.get("tipo") or "run", " · ".join(p for p in partes if p) + f" · {corto(run_id)}")
