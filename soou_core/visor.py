"""Lo que el usuario VE del harness: vista en vivo, watch, recibo y revision.

Todo sale del bus de eventos (soou_core/eventos.py): lo que se muestra es lo
que paso. Capa alta: usa ejecutor para el revisor opcional de otra familia."""

import json
import re
import subprocess
import sys
import threading
import time
from soou_core import contrato, ejecutor, eventos

_print_lock = threading.Lock()


def _p(texto: str = "", fin: str = "\n"):
    """print que no revienta con una consola que no codifica emoji (cp1252)."""
    out = sys.stdout
    if out is None:                       # pythonw (tarea programada): sin consola
        return
    enc = getattr(out, "encoding", None) or "utf-8"
    try:
        texto.encode(enc)
    except (UnicodeEncodeError, LookupError):
        texto = texto.encode(enc, errors="replace").decode(enc, errors="replace")
    try:
        out.write(texto + fin)
        out.flush()
    except Exception:
        pass


def _tty() -> bool:
    try:
        return bool(sys.stdout and sys.stdout.isatty())
    except Exception:
        return False


def _k(n) -> str:
    n = int(n or 0)
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def texto_uso(uso: dict) -> str:
    if not uso:
        return ""
    partes = []
    if "tokens_entrada" in uso or "tokens_salida" in uso:
        ent = uso.get("tokens_entrada", 0) + uso.get("tokens_cache_leidos", 0) \
            + uso.get("tokens_cache_creados", 0)
        partes.append(f"{_k(ent)} in / {_k(uso.get('tokens_salida', 0))} out tokens")
    if "costo_usd" in uso:
        partes.append(f"${uso['costo_usd']:.4f}")
    if "turnos" in uso:
        partes.append(f"{uso['turnos']} turnos")
    return " · ".join(partes)


def texto_contexto(e: dict) -> str:
    notas = e.get("notas") or []
    t = (f"{len(notas)} nota(s) · {_k(e.get('usados'))}/{_k(e.get('presupuesto'))} car")
    if e.get("fuera"):
        t += f" · {e['fuera']} fuera por presupuesto/tope"
    if e.get("ajenas"):
        t += f" · {e['ajenas']} de otros proyectos fuera"
    if e.get("estricto"):
        t += " · repo no registrado: solo notas generales"
    if notas:
        t += " — " + ", ".join(notas[:5]) + (" …" if len(notas) > 5 else "")
    return t


def texto_orquestando(e: dict) -> str:
    """Primera linea de un run: que se orquesta, a que nivel y con quien."""
    que = " ".join((e.get("tarea") or "").split())
    agente = (e.get("preferido") or "") + (f"·{e['modelo_preferido']}"
                                           if e.get("modelo_preferido") else "")
    partes = [f"soou > orquestando «{que[:70]}{'…' if len(que) > 70 else ''}»",
              f"nivel {e.get('nivel', '?')}"]
    if e.get("plan"):
        partes.append("con plan")
    if agente:
        partes.append(agente + (f" -> fallback {', '.join(e['fallback'])}"
                                if e.get("fallback") else ""))
    partes.append("escribe en worktree aparte" if e.get("escritura") else "solo lectura")
    partes.append(f"run {eventos.corto(e.get('run', ''))}")
    return " · ".join(partes)


# --------------------------------------------------------------- vista en vivo

class VistaEnVivo:
    """Observador del bus que imprime el progreso de un run mientras ocurre.
    En una terminal, el latido reescribe una sola linea de estado; fuera de una
    terminal (log, pipe) solo deja lineas completas y un latido por minuto."""

    def __init__(self, mostrar_inicio: bool = False, repetir: bool = False):
        self.mostrar_inicio = mostrar_inicio
        self.repetir = repetir             # watch: reproduce la historia sin latidos
        self.tty = _tty() and not repetir
        self._estado = False
        self._ult_latido = 0.0
        self._ult_salida = ""

    def _limpiar(self):
        if self._estado:
            _p("\r\x1b[2K", fin="")
            self._estado = False

    def _linea(self, texto):
        with _print_lock:
            self._limpiar()
            _p(texto)

    def __call__(self, e: dict):
        t = e.get("tipo")
        rid = eventos.corto(e.get("run", ""))
        if t == "lanzado":
            self._linea(f"soou > run {rid} lanzado en segundo plano ({e.get('origen', '')})")
        elif t == "run_inicio" and not self.repetir and (e.get("tipo_run") or "run") == "run":
            self._linea(texto_orquestando(e))
        elif t == "run_inicio" and (self.mostrar_inicio or self.repetir):
            que = e.get("tarea", "")
            self._linea(f"soou > {e.get('tipo_run') or 'run'} «{' '.join(que.split())[:70]}» · "
                        f"nivel {e.get('nivel', '')} · run {rid}"
                        + ("" if self.repetir else f" (soou watch {rid})"))
        elif t == "reanudado":
            self._linea(f"soou > run {rid} reanudado desde el paso {e.get('desde', '?')}")
        elif t == "contexto":
            paso = f" paso {e['paso']}" if e.get("paso") else ""
            self._linea(f"soou > contexto{paso}: {texto_contexto(e)}")
        elif t == "plan" and self.repetir:
            for i, s in enumerate(e.get("subtareas") or [], 1):
                self._linea(f"   {i}. {s}")
        elif t == "agente_inicio" and (self.repetir or self.mostrar_inicio):
            self._linea(f"soou > {e.get('paso') + ' · ' if e.get('paso') else ''}"
                        f"{e.get('agente')}" + (f"·{e['modelo']}" if e.get("modelo") else "")
                        + f" empieza (intento {e.get('intento', 0) + 1})")
        elif t == "salida":
            for l in e.get("lineas") or []:
                if l and l != self._ult_salida:
                    self._linea(f"   | {l[:160]}")
                    self._ult_salida = l
        elif t == "latido":
            if self.repetir:
                return
            texto = (f"   ... {e.get('agente')} trabajando {eventos.dur(e.get('seg'))}"
                     + (f" · {e['paso']}" if e.get("paso") else ""))
            if self.tty:
                with _print_lock:
                    _p("\r\x1b[2K" + texto[:150], fin="")
                    self._estado = True
            elif time.time() - self._ult_latido >= 60:
                self._ult_latido = time.time()
                self._linea(texto)
        elif t == "agente_fin":
            marca = "[ok]" if e.get("ok") else "[x]"
            partes = [f"   {marca} {e.get('agente')}", eventos.dur((e.get("duracion_ms") or 0) / 1000)]
            u = texto_uso(e.get("uso") or {})
            if u:
                partes.append(u)
            ent, men = e.get("notas_entregadas") or [], e.get("notas_mencionadas") or []
            if ent:
                partes.append(f"mencionó {len(men)}/{len(ent)} notas del contexto")
            if not e.get("ok") and e.get("motivo"):
                partes.append(e["motivo"][:120])
            self._linea(" · ".join(partes))
        elif t == "fallback" and self.repetir:
            self._linea(f"   -> fallback {e.get('de')} -> {e.get('a')}: {e.get('motivo', '')[:120]}")
        elif t == "validacion" and self.repetir:
            self._linea(f"soou > validación: {e.get('veredicto')} — {e.get('texto', '')[:160]}")
        elif t == "reparacion":
            self._linea(f"soou > reparación {e.get('intento')}/{e.get('maximo')}: fallaron "
                        f"{', '.join(e.get('fallas') or [])} -> {e.get('agente')} corrige")
        elif t == "validacion" and not self.repetir and e.get("reparacion"):
            self._linea(f"soou > validación tras la reparación {e.get('reparacion')}: "
                        f"{e.get('veredicto')}")
        elif t == "revision":
            c = e.get("cuenta") or {}
            detalle = " · ".join(f"{c[n]} {n}" for n in NIVELES_REVISION if c.get(n))
            self._linea(f"soou > revisión {e.get('ronda', 1)} ({e.get('agente')}): "
                        f"{e.get('veredicto')}" + (f" · {detalle}" if detalle else ""))
        elif t == "correccion":
            self._linea(f"soou > {e.get('agente')} corrige {e.get('bloqueantes')} "
                        "hallazgo(s) bloqueante(s) de la revisión")
        elif t == "run_fin":
            extra = ""
            if e.get("decision_pendiente"):
                extra = f" · espera tu decisión: soou review {rid}"
            self._linea(f"soou > run {rid} terminado: {e.get('estado')}"
                        + (f" ({e['motivo']})" if e.get("motivo") else "")
                        + f"{extra} · recibo: soou receipt {rid}")
        elif t == "decision":
            self._linea(f"soou > decisión: {e.get('accion')}")


# --------------------------------------------------------------- watch

def _resolver(args_id: str | None, preferir_activo: bool = True) -> str | None:
    rid = eventos.buscar(args_id) if args_id else None
    if args_id and not rid:
        _p(f"No encuentro un run único que coincida con '{args_id}'. Mira: soou watch --list")
        return None
    if rid:
        return rid
    if preferir_activo:
        act = eventos.activos()
        if act:
            return act[0]["run"]
    todos = eventos.runs(1)
    return todos[0] if todos else None


def cmd_watch(args):
    """Sigue un run en vivo (tambien los lanzados en segundo plano). Sin id: el
    activo mas reciente, o el ultimo run."""
    if getattr(args, "list", False):
        _listar()
        return
    rid = _resolver(getattr(args, "run_id", None))
    if not rid:
        if not getattr(args, "run_id", None):
            _p("Todavía no hay runs con eventos.")
        return
    vista = VistaEnVivo(repetir=True)
    filas = eventos.leer(rid)
    _p(f"== soou watch · {rid} ==")
    for e in filas:
        vista(e)
    s = eventos.resumen(rid, filas)
    if s["estado"] not in ("corriendo", "lanzado") or getattr(args, "once", False):
        _p(f"\nestado: {eventos.linea_estado(s)}")
        return
    vivo = VistaEnVivo()
    vistos = len(filas)
    try:
        while True:
            time.sleep(0.5)
            filas = eventos.leer(rid)
            for e in filas[vistos:]:
                vivo(e)
            vistos = len(filas)
            s = eventos.resumen(rid, filas)
            if s["estado"] not in ("corriendo", "lanzado"):
                if s["estado"] == "interrumpido":
                    _p(f"\nsoou > {s['fase']}")
                break
    except KeyboardInterrupt:
        _p("\n(dejaste de mirar; el run sigue)")


def _listar(n: int = 15):
    ids = eventos.runs(n)
    if not ids:
        _p("Todavía no hay runs con eventos.")
        return
    for rid in ids:
        _p(eventos.linea_estado(eventos.resumen(rid)))


# --------------------------------------------------------------- recibo

def recibo(rid: str) -> dict:
    """Todo lo que paso en un run, listo para imprimir o para la UI."""
    filas = eventos.leer(rid)
    s = eventos.resumen(rid, filas)
    s["eventos"] = len(filas)
    s["fallbacks"] = [e for e in filas if e.get("tipo") == "fallback"]
    s["consultas"] = [c for c in eventos.leer_consultas(30) if c.get("run") == rid]
    return s


def cmd_receipt(args):
    """Recibo de un run: contexto entregado, notas mencionadas, agentes, tokens,
    costo, fallbacks, validacion y estado de la decision."""
    rid = _resolver(getattr(args, "run_id", None), preferir_activo=False)
    if not rid:
        if not getattr(args, "run_id", None):
            _p("Todavía no hay runs con eventos.")
        return
    s = recibo(rid)
    if getattr(args, "json", False):
        _p(json.dumps(s, ensure_ascii=False, indent=2, default=str))
        return
    _p(f"== recibo · {rid} ==")
    _p(f"tarea      : {' '.join((s['tarea'] or '').split())[:200]}")
    _p(f"origen     : {s['origen'] or '?'} · {s['tipo']} · nivel {s['nivel'] or '?'} · "
       f"{s['estado']} · {eventos.dur(s['transcurrido_s'])}")
    for c in s["contextos"]:
        paso = f" ({c['paso']})" if c.get("paso") else ""
        _p(f"contexto{paso:<3}: {texto_contexto(c)}")
    if not s["contextos"]:
        _p("contexto   : (no se envió contexto del cerebro)")
    if s["pasos"]:
        _p("plan       :")
        for i, p in enumerate(s["pasos"], 1):
            _p(f"   {i}. [{p['estado']}] {p['sub'][:110]}" + (f" ({p['agente']})" if p["agente"] else ""))
    _p("intentos   :")
    if not s["intentos"]:
        _p("   (ninguno)")
    for e in s["intentos"]:
        paso = f"{e['paso']} · " if e.get("paso") else ""
        partes = [f"   {'[ok]' if e.get('ok') else '[x]'} {paso}{e.get('agente')}"
                  + (f" ({e['modelo']})" if e.get("modelo") else ""),
                  e.get("estado", ""), eventos.dur((e.get("duracion_ms") or 0) / 1000)]
        u = texto_uso(e.get("uso") or {})
        partes.append(u or "uso no informado por el agente")
        _p(" · ".join(p for p in partes if p))
        ent, men = e.get("notas_entregadas") or [], e.get("notas_mencionadas") or []
        if ent:
            _p(f"       notas mencionadas en la respuesta: {len(men)}/{len(ent)}"
               + (f" — {', '.join(men[:6])}" if men else ""))
        if not e.get("ok") and e.get("motivo"):
            _p(f"       motivo: {e['motivo'][:200]}")
    for f in s["fallbacks"]:
        _p(f"   -> fallback {f.get('de')} -> {f.get('a')}: {f.get('motivo', '')[:150]}")
    if s["uso"]:
        _p(f"uso total  : {texto_uso(s['uso'])}  (solo lo que los agentes informan)")
    for rep in s["reparaciones"]:
        estado = {True: "corrigió", False: "no pudo"}.get(rep["ok"], "en curso")
        _p(f"reparación : {rep['intento']} · fallaron {', '.join(rep['fallas'])} · "
           f"{rep['agente']} {estado}")
    if s["validacion"]:
        extra = (f" (tras {s['validacion']['reparacion']} reparación(es))"
                 if s["validacion"].get("reparacion") else "")
        _p(f"validación : {s['validacion'].get('veredicto')}{extra} — "
           f"{s['validacion'].get('texto', '')[:200]}")
    for rev in s.get("revisiones") or []:
        _p(f"revisión {rev.get('ronda', 1)} : {rev.get('agente')} -> {rev.get('veredicto')}")
        for h in rev.get("hallazgos") or []:
            _p(f"       [{h['nivel']}] {h['texto'][:180]}")
    if s["rama"]:
        estado = (f"esperando tu decisión -> soou review {eventos.corto(rid)}"
                  if s["decision_pendiente"] else (s["decision"] or "—"))
        _p(f"rama       : {s['rama']} · {estado}")


# --------------------------------------------------------------- review

def _git(root, *a, timeout=60):
    return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def diff_del_run(s: dict, completo: bool = False) -> str:
    """Diff de la rama del run contra su base (merge-base con el HEAD del repo)."""
    if not (s.get("root") and s.get("rama")):
        return ""
    args = ["diff", "--stat"] if not completo else ["diff"]
    r = _git(s["root"], *args, f"HEAD...{s['rama']}")
    return (r.stdout or r.stderr or "").strip()


def aceptar(rid: str) -> tuple:
    """Merge de la rama del run en su repo, quita el worktree y borra la rama.
    Si el merge choca, lo aborta y deja todo como estaba."""
    s = eventos.resumen(rid)
    if not (s["root"] and s["rama"]):
        return False, "este run no dejó una rama que aceptar"
    if s["decision"]:
        return False, f"ya se decidió: {s['decision']}"
    m = _git(s["root"], "merge", "--no-edit", s["rama"])
    if m.returncode != 0:
        _git(s["root"], "merge", "--abort")
        return False, "el merge chocó y se abortó: " + ((m.stderr or m.stdout).strip())[:400]
    if s["wt"]:
        _git(s["root"], "worktree", "remove", "--force", s["wt"])
    _git(s["root"], "branch", "-d", s["rama"])
    eventos.emitir(rid, "decision", accion="aceptado", rama=s["rama"])
    return True, (m.stdout.strip() or "merge ok")[:400]


def descartar(rid: str) -> tuple:
    s = eventos.resumen(rid)
    if not (s["root"] and s["rama"]):
        return False, "este run no dejó una rama que descartar"
    if s["decision"]:
        return False, f"ya se decidió: {s['decision']}"
    if s["wt"]:
        _git(s["root"], "worktree", "remove", "--force", s["wt"])
    _git(s["root"], "branch", "-D", s["rama"])
    eventos.emitir(rid, "decision", accion="descartado", rama=s["rama"])
    return True, "rama y worktree eliminados"


PROMPT_REVISION = (
    "Eres revisor de código. Otro agente hizo este cambio para la tarea indicada. "
    "Revisa SOLO el diff: errores, riesgos y lo que no cumple la tarea. No reescribas el código.\n"
    "Escribe UNA línea por hallazgo, empezando con su nivel entre corchetes:\n"
    "[bloqueante] rompe la tarea, introduce un bug, pierde datos o es inseguro: no se puede "
    "aceptar así.\n"
    "[menor] mejora, estilo o caso borde poco probable: se puede aceptar y corregir después.\n"
    "[preexistente] el problema ya estaba antes de este cambio.\n"
    "Formato: [nivel] archivo:línea - qué pasa y por qué. Como mucho 8 hallazgos. "
    "Si no hay ninguno, escribe exactamente: SIN HALLAZGOS.\n\n"
    "Tarea: {tarea}\n\nDiff:\n{diff}")

NIVELES_REVISION = ("bloqueante", "menor", "preexistente")
_HALLAZGO = re.compile(r"^\s*(?:[-*•]|\d+[.)])?\s*\[(bloqueante|menor|preexistente)\]\s*(.+)$",
                       re.I | re.M)


def hallazgos_de(texto: str) -> list:
    """[{nivel, texto}] de la respuesta del revisor. Lo que no trae un nivel
    reconocible no cuenta: el veredicto no depende de cómo lo redacte."""
    return [{"nivel": m.group(1).lower(), "texto": " ".join(m.group(2).split())[:400]}
            for m in _HALLAZGO.finditer(texto or "")]


def veredicto_de(hallazgos: list, texto: str = "") -> str:
    """Lo calcula soou, no el modelo: un bloqueante rechaza; solo menores o
    preexistentes aprueban con observaciones; ninguno, aprueba. Una respuesta
    sin hallazgos y sin 'SIN HALLAZGOS' no se da por aprobada."""
    niveles = {h["nivel"] for h in hallazgos}
    if "bloqueante" in niveles:
        return "rechazar"
    if niveles:
        return "aprobar_con_observaciones"
    return "aprobar" if "SIN HALLAZGOS" in (texto or "").upper() else "sin_veredicto"


def _autores(s: dict) -> set:
    """Agentes que ESCRIBIERON el cambio: ni el planner ni un revisor anterior
    (antes contaban, y en una segunda ronda el revisor quedaba excluido)."""
    return {e.get("agente") for e in s["intentos"]
            if e.get("ok") and not str(e.get("paso") or "").startswith(("plan", "revisión"))}


def revisar_con_ia(rid: str, ronda: int = 1):
    """Revisor de otra familia (patron MemexOS): un agente de lectura segura que
    NO escribio el cambio revisa el diff y clasifica cada hallazgo por nivel.
    Devuelve {veredicto, hallazgos, texto, agente} o None si no hay diff."""
    s = eventos.resumen(rid)
    diff = diff_del_run(s, completo=True)
    if not diff:
        return None
    autores = _autores(s)
    lista = [a for a in ejecutor.candidatos("complex", "leer") if a.name not in autores]
    if not lista:
        return {"veredicto": "sin_revisor", "hallazgos": [], "agente": None,
                "texto": "no hay un agente de lectura segura distinto del que escribió"}
    req = contrato.TaskRequest(tarea=PROMPT_REVISION.format(tarea=s["tarea"][:1000],
                                                            diff=diff[:20000]),
                               modo="leer", nivel="complex", run_id=rid,
                               paso=f"revisión {ronda}", operacion="review", timeout=900)
    res, _ = ejecutor.ejecutar_con_fallback(req, lista)
    if res is None:
        return {"veredicto": "sin_revisor", "hallazgos": [], "agente": None,
                "texto": "el revisor no completó"}
    hallazgos = hallazgos_de(res.respuesta)
    veredicto = veredicto_de(hallazgos, res.respuesta)
    cuenta = {n: sum(1 for h in hallazgos if h["nivel"] == n) for n in NIVELES_REVISION}
    eventos.emitir(rid, "revision", agente=res.agente, veredicto=veredicto, ronda=ronda,
                   hallazgos=hallazgos, cuenta=cuenta, texto=res.respuesta[:3000])
    return {"veredicto": veredicto, "hallazgos": hallazgos, "texto": res.respuesta,
            "agente": res.agente}


def texto_revision(r: dict | None) -> str:
    """Una revision legible: veredicto y hallazgos agrupados por nivel."""
    if not r:
        return "(nada que revisar)"
    lineas = [f"veredicto: {r['veredicto']}" + (f" ({r['agente']})" if r.get("agente") else "")]
    for nivel in NIVELES_REVISION:
        for h in r.get("hallazgos") or []:
            if h["nivel"] == nivel:
                lineas.append(f"  [{nivel}] {h['texto']}")
    if not r.get("hallazgos") and r["veredicto"] != "aprobar":
        lineas.append("  " + " ".join((r.get("texto") or "").split())[:300])
    return "\n".join(lineas)


def cmd_review(args):
    """Revisa un run antes de decidir: recibo, diff y, si quieres, un revisor de
    otra familia. --accept hace el merge; --discard lo descarta."""
    rid = getattr(args, "run_id", None)
    rid = eventos.buscar(rid) if rid else next(
        (r for r in eventos.runs(50) if eventos.resumen(r)["decision_pendiente"]), None)
    if not rid:
        _p("No hay runs esperando decisión." if not getattr(args, "run_id", None)
           else f"No encuentro un run único que coincida con '{args.run_id}'.")
        return
    if getattr(args, "accept", False) or getattr(args, "discard", False):
        ok, msg = aceptar(rid) if args.accept else descartar(rid)
        _p(("[ok] " if ok else "[x] ") + msg)
        return
    cmd_receipt(type("A", (), {"run_id": rid, "json": False})())
    s = eventos.resumen(rid)
    d = diff_del_run(s, completo=getattr(args, "diff", False))
    _p("\n== cambios ==")
    _p(d or "(sin rama o sin cambios)")
    if getattr(args, "ai", False) or getattr(args, "fix", False):
        _p("\n== revisión de otro agente ==")
        from soou_core import harness        # capa alta hermana: solo para corregir
        with eventos.observar(VistaEnVivo()):
            if getattr(args, "fix", False):
                r = harness.revisar_y_corregir(rid)
            else:
                r = revisar_con_ia(rid, ronda=_ronda_siguiente(rid))
        _p(texto_revision(r))
        if r and r["veredicto"] == "rechazar" and not getattr(args, "fix", False):
            _p(f"\nHay hallazgos bloqueantes: soou review {eventos.corto(rid)} --fix "
               "los manda a corregir al agente que escribió, y vuelve a validar y revisar.")
    s = eventos.resumen(rid)
    if s["decision_pendiente"]:
        c = eventos.corto(rid)
        _p(f"\nDecide:  soou review {c} --accept   ·   soou review {c} --discard"
           + ("" if getattr(args, "ai", False) or getattr(args, "fix", False)
              else f"   ·   revisor IA: soou review {c} --ai"))


def _ronda_siguiente(rid: str) -> int:
    return 1 + sum(1 for e in eventos.leer(rid) if e.get("tipo") == "revision")


# --------------------------------------------------------------- consultas

def cmd_consultas(args):
    """Que consultaron los agentes al cerebro y que notas recibieron."""
    dias = getattr(args, "dias", 7) or 7
    filas = eventos.leer_consultas(dias)
    if not filas:
        _p(f"Sin consultas registradas en los últimos {dias} días.")
        return
    por_origen, por_nota = {}, {}
    for f in filas:
        por_origen[f.get("origen", "?")] = por_origen.get(f.get("origen", "?"), 0) + 1
        for n in f.get("notas") or []:
            por_nota[n] = por_nota.get(n, 0) + 1
    _p(f"== consultas al cerebro · últimos {dias} días: {len(filas)} ==")
    _p("por origen : " + " · ".join(f"{k} {v}" for k, v in sorted(por_origen.items())))
    top = sorted(por_nota.items(), key=lambda x: -x[1])[:10]
    if top:
        _p("más usadas : " + ", ".join(f"{n} ({c})" for n, c in top))
    _p("\núltimas:")
    for f in filas[-(getattr(args, "n", 10) or 10):]:
        _p(f"  {f['ts'][:16]}  {f.get('origen', '?'):<4} {len(f.get('notas') or [])} nota(s)  "
           f"«{f.get('prompt', '')[:70]}»")


# --------------------------------------------------------------- barra de estado

def linea_barra() -> str:
    """Una linea para la statusLine de Claude Code: lo que soou hace AHORA.
    Corriendo > esperando tu decision > nada."""
    activos = eventos.activos(15)
    if activos:
        s = activos[0]
        verbo = "destilando" if s["tipo"] == "destilado" else "orquestando"
        # Claude Code solo vuelve a pedir la barra cuando cambia la conversacion: un
        # contador ("37s") quedaba congelado y parecia trabado. La hora de inicio y
        # la de esta lectura siguen siendo ciertas aunque la linea quede vieja.
        estado = eventos.linea_estado(s).rsplit(" · ", 1)[0]
        texto = (f"soou · {verbo} {estado} · desde {s['inicio'][11:16]}"
                 f" (visto {time.strftime('%H:%M')})")
        if len(activos) > 1:
            texto += f" · +{len(activos) - 1} más"
        return texto
    for rid in eventos.runs(15):
        s = eventos.resumen(rid)
        if s["decision_pendiente"]:
            c = eventos.corto(rid)
            return f"soou · run {c} espera tu decisión -> soou review {c}"
    return "soou · sin runs en curso"


def cmd_statusline(args):
    """statusLine de Claude Code. Nunca falla: una barra rota molesta mas que
    una vacia."""
    try:
        texto = linea_barra()
    except Exception:
        texto = "soou"
    try:                       # Claude Code lee UTF-8; la consola de Windows seria cp1252
        sys.stdout.buffer.write((texto + "\n").encode("utf-8"))
        sys.stdout.flush()
    except Exception:
        _p(texto)


# --------------------------------------------------------------- aviso en el CLI del agente

def lineas_aviso() -> list:
    """Lineas para el systemMessage del hook: runs corriendo y runs que
    terminaron desde el ultimo aviso (cada uno se anuncia una sola vez)."""
    out = []
    for s in eventos.activos()[:3]:
        verbo = "destilando" if s["tipo"] == "destilado" else "orquestando"
        out.append(f"soou · {verbo} {eventos.linea_estado(s)} "
                   f"(soou watch {eventos.corto(s['run'])})")
    for s in eventos.por_avisar()[:3]:
        c = eventos.corto(s["run"])
        if s["decision_pendiente"]:
            out.append(f"soou · [listo] run {c}: espera tu decisión -> soou review {c}")
        elif s["estado"] in ("ok",):
            out.append(f"soou · [ok] run {c} terminó -> soou receipt {c}")
        else:
            out.append(f"soou · [!] run {c} terminó: {s['estado']} -> soou receipt {c}")
        eventos.marcar_avisado(s["run"])
    return out
