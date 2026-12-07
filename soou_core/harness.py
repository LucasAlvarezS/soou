"""Orquestador de soou: el ciclo de vida de un run (`soou run`).

Clasifica la tarea, arma el contexto del cerebro, elige agentes y coordina a
los modulos que hacen cada parte:

- espacio.py    el worktree aparte, la rama y los puntos de control;
- planner.py    la descomposicion en pasos;
- validacion.py validadores, veredicto y bucle de reparacion;
- revision.py   revision con niveles y correccion de bloqueantes.

Aqui queda solo la coordinacion: inicio y cierre del run en el bus, corte con
Ctrl+C, modo dual, plan multipaso y captura al cerebro. soou.py lo re-exporta;
dentro de soou_core se usa como `harness.nombre`."""

from dataclasses import dataclass
from pathlib import Path
import concurrent.futures
import datetime as dt
import difflib
import json
import os
import re
import subprocess
from soou_core import (agentes, config, contexto, contrato, ejecutor, espacio, eventos,
                       indice, planner, registro, revision, router, rutas, saneado,
                       validacion, vigencia, visor)


def _brain_context(prompt: str, cwd=None, run_id: str = "", paso: str = "",
                   indice=None) -> str:
    """Contexto del cerebro para el prompt de un agente: el paquete unico de
    soou_core/contexto.py (resumen del proyecto, notas pertinentes, sin
    privadas ni reemplazadas, dentro del presupuesto). Con run_id, deja en el
    bus que notas se entregaron y cuantas quedaron fuera (el recibo)."""
    paq = contexto.armar_paquete(prompt, cwd=cwd or os.getcwd(),
                                 presupuesto=contexto.presupuesto())
    if run_id:
        nombres = [p.nombre for p in paq.piezas]
        # las excluidas por privacidad no se cuentan ni se nombran
        fuera = sum(1 for _, motivo in paq.excluidas
                    if "presupuesto" in motivo or "tope" in motivo)
        ajenas = sum(1 for _, motivo in paq.excluidas
                     if "proyecto" in motivo or "poco relacionada" in motivo)
        extra = {"indice": indice} if indice is not None else {}
        eventos.emitir(run_id, "contexto", paso=paso, notas=nombres, usados=paq.usados,
                       presupuesto=paq.presupuesto, fuera=fuera, ajenas=ajenas,
                       estricto=paq.estricto, proyecto=paq.proyecto, **extra)
        eventos.consulta("run", prompt, nombres, paq.usados, paq.presupuesto, run_id=run_id)
    return contexto.como_prompt(paq)


def _capture_run(task: str, agent: str, output: str, verificado: str | None = None,
                 run_id: str = "", veredicto: str | None = None):
    """CAPTURA UNIVERSAL desde el Runner: guarda el resultado de una tarea orquestada
    (por CUALQUIER IA) como CANDIDATO a memoria, para que Nivel A/B lo destilen.

    Solo llega aqui un resultado que cumplio el minimo; los intentos fallidos se
    quedan en el diario de ejecucion (runs/trazas.jsonl). La procedencia (run y
    agente) y la verificacion real viajan en la cabecera: "el agente dijo que
    termino" y "los validadores lo comprobaron" no significan lo mismo."""
    if os.environ.get("BRAIN_DISTILL"):
        return
    out = (output or "").strip()
    if len(out) < 200:                 # nada sustancioso que destilar
        return
    if run_id and rutas.SESSIONS.exists() and \
            next(rutas.SESSIONS.rglob(f"session-{run_id}.md"), None) is not None:
        return                         # ya capturado (p.ej. un plan reanudado)
    now = dt.datetime.now()
    dest_dir = rutas.SESSIONS / now.strftime("%Y/%m/%d")
    dest_dir.mkdir(parents=True, exist_ok=True)
    nombre = run_id or f"run-{now.strftime('%Y%m%d-%H%M%S')}"
    dest = dest_dir / f"session-{nombre}.md"
    # sin validar = respuesta del agente que nadie comprobo (p.ej. una pregunta de
    # lectura): en uso real una respuesta asi resulto inventada.
    validado = verificado or "NO (respuesta del agente sin comprobar; tratar como no verificada)"
    header = (f"<!-- distilled: no -->\n# Sesion run {now.strftime('%Y-%m-%d %H:%M')}\n"
              f"Fuente: soou run ({agent})\n"
              + (f"Run: {run_id}\n" if run_id else "")
              + f"Verificado: {validado}\n"
              # legible por el destilado (vigencia.de_cabecera): solo una prueba
              # funcional aprobada es tests_passed
              + f"Verificacion: {vigencia.de_veredicto(veredicto)}\n\n")
    body = f"**user:** {saneado._limpiar_texto(task)[:2000]}\n\n**assistant:** {saneado._limpiar_texto(out)[:4000]}"
    dest.write_text(header + body, encoding="utf-8")
    print(f"[run] capturado al cerebro: {dest.relative_to(rutas.ROOT).as_posix()}")


def _plan_task(task: str, notes, run_id: str | None = None) -> list[str]:
    """El planner con el contexto del cerebro de este run (ver planner._plan_task)."""
    return planner._plan_task(task, notes, run_id, contexto_de=lambda t, rid: _brain_context(
        t, run_id=rid, paso="plan"))


@dataclass
class _Plan:
    """Un plan en ejecucion: su worktree, su estado reanudable y quien escribio."""
    prompt: str
    subs: list
    notes: list
    cfg: dict
    run_id: str
    root: str
    wt_path: str
    branch: str
    state: dict
    done: int = 0
    autor: str | None = None          # para la reparacion: quien escribio al final
    nivel_ultimo: str = "complex"

    def guardar(self):
        espacio._write_plan_state(self.wt_path, self.state)

    @property
    def rama(self) -> dict:
        return {"rama": self.branch, "wt": self.wt_path, "root": self.root}


def _run_plan_execute(prompt, subs, notes, cfg, depth, wt=None, start=0, run_id=None):
    """Ejecuta el plan (fan-out multiagente): corre cada subtarea en UN worktree
    COMPARTIDO, cada una con el agente que le toca por cost-routing (clasifica la
    subtarea → nivel → orden de preferencia). NO hace auto-merge: deja el trabajo en
    la rama del worktree y sugiere aceptar/descartar. Devuelve None."""
    plan = _preparar_plan(prompt, subs, notes, cfg, wt, start, run_id)
    if plan is None:
        return
    ok_all = True
    for idx in range(start, len(subs)):
        if not _correr_paso(plan, idx):
            ok_all = False
            break
    veredicto = _validar_plan(plan, ok_all)
    _cerrar_plan(plan, ok_all, veredicto)


def _pasos_iniciales(subs, start: int) -> list:
    """Estado de cada paso: los anteriores a `start` ya hechos, el resto pendiente."""
    return [{"sub": sub, "agent": None, "model": None,
             "status": "done" if i < start else "pending"} for i, sub in enumerate(subs)]


def _preparar_plan(prompt, subs, notes, cfg, wt, start, run_id):
    """Worktree (nuevo, o el del plan que se reanuda), estado reanudable y bus.
    Devuelve el _Plan, o None si no se pudo (el run queda cerrado)."""
    if wt is None:
        root = espacio._git_root(".")
        if not root:
            print("[plan] el cwd no es repo git; aborto.")
            eventos.emitir(run_id, "run_fin", estado="fallo", motivo="el cwd no es repo git")
            return None
        wt_path, branch, err = espacio._make_worktree(root, run_id)
        if not wt_path:
            print(f"[plan] no se pudo crear worktree ({err}); aborto.")
            eventos.emitir(run_id, "run_fin", estado="fallo", motivo="no se pudo crear worktree")
            return None
        base = subprocess.run(["git", "-C", wt_path, "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip() or None
        state = {"prompt": prompt, "subs": subs, "done": start,
                 "branch": branch, "root": root, "wt_path": wt_path,
                 "base": base, "steps": _pasos_iniciales(subs, 0)}
    else:
        root, wt_path, branch = wt
        state = _estado_reanudado(prompt, subs, start, root, wt_path, branch)
    espacio._write_plan_state(wt_path, state)
    print(f"[plan] ejecutando {len(subs)} subtareas en worktree aparte (rama {branch})")

    run_id = state.get("run_id") or run_id or ejecutor.nuevo_run_id()
    state["run_id"] = run_id
    plan = _Plan(prompt=prompt, subs=subs, notes=notes, cfg=cfg, run_id=run_id, root=root,
                 wt_path=wt_path, branch=branch, state=state, done=start)
    plan.guardar()
    if wt is not None:          # reanudacion: el run sigue en el mismo bus
        eventos.emitir(run_id, "reanudado", desde=start + 1, tarea=prompt)
        if not any(e.get("tipo") == "plan" for e in eventos.leer(run_id)):
            eventos.emitir(run_id, "plan", subtareas=subs)
    eventos.emitir(run_id, "worktree", rama=branch, wt=wt_path, root=root,
                   base=state.get("base"), huella=espacio.huella_repo(root))
    return plan


def _estado_reanudado(prompt, subs, start, root, wt_path, branch) -> dict:
    """El estado guardado del plan, con los pasos reconstruidos si no cuadran."""
    state = {"prompt": prompt, "subs": subs, "done": start,
             "branch": branch, "root": root, "wt_path": wt_path}
    try:
        existing = json.loads((Path(wt_path) / ".soou-plan.json").read_text(encoding="utf-8"))
        steps = existing.get("steps")
        if not isinstance(steps, list) or len(steps) != len(subs):
            steps = _pasos_iniciales(subs, start)
        state.update(existing)
        state.update({"prompt": prompt, "subs": subs, "done": start,
                      "branch": branch, "root": root, "wt_path": wt_path,
                      "steps": steps})
    except Exception:
        state["steps"] = _pasos_iniciales(subs, start)
    return state


def _correr_paso(plan: _Plan, idx: int) -> bool:
    """Una subtarea con el agente que le toca por cost-routing, con fallback y un
    punto de control al terminar. Devuelve False si el plan debe detenerse."""
    sub, i, total = plan.subs[idx], idx + 1, len(plan.subs)
    state, run_id = plan.state, plan.run_id
    # cost-routing por SUBTAREA: la reclasifico para elegir el agente correcto
    fused, _ = indice.rank_notes(sub, plan.notes)
    tier, reason, _strat = router.classify_task(sub, plan.notes, fused)
    sublevel, _ = router.flow_for(tier, reason)
    lista = ejecutor.candidatos(sublevel, "escribir", plan.cfg, sub)
    paso = f"{i}/{total}"
    eventos.emitir(run_id, "paso_inicio", paso=paso, indice=idx, sub=sub, nivel=sublevel)
    if not lista:
        print("[plan] sin agente de escritura.")
        eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx, estado="fallo")
        return False
    ctx = (_brain_context(sub, run_id=run_id, paso=paso, indice=idx)
           if plan.cfg.get("brain_context", True) else "")
    # una subtarea puede ser de lectura ("revisar X"): no se le exigen cambios,
    # pero el minimo (respuesta, sin "no pude") sigue valiendo.
    req = contrato.TaskRequest(tarea=f"Subtarea ({i}/{total}): {sub}", contexto=ctx,
                               workspace=plan.wt_path, modo="escribir", exige_cambios=False,
                               run_id=run_id, paso=paso, nivel=sublevel, indice=idx)
    state["steps"][idx]["status"] = "running"

    def empezar(ad, r):
        modelo = config._model_for(ad.name, sublevel)
        reasoning = config._reasoning_for(ad.name, sublevel)
        state["steps"][idx]["agent"] = ad.name
        state["steps"][idx]["model"] = modelo
        plan.guardar()
        print(f"[plan] {i}/{total} -> {ad.name}{_etiquetas(modelo, reasoning)}: {sub}")

    def fallar(ad, r):
        detalle = " ".join(r.respuesta.split())[:200]
        print(f"[plan]    {ad.name} no sirvio: {r.motivo} ({detalle}); pruebo el siguiente")

    res, intentos = ejecutor.ejecutar_con_fallback(req, lista, empezar, fallar)
    if res is None:
        return _paso_fallido(plan, idx, paso, intentos)
    if espacio._checkpoint(plan.wt_path, f"soou paso {i}/{total}: {sub[:60]}"):
        state["checkpoints"] = state.get("checkpoints", 0) + 1
    eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx, estado="ok", agente=res.agente)
    plan.autor, plan.nivel_ultimo = res.agente, sublevel
    state["steps"][idx]["status"] = "done"
    plan.done += 1
    state["done"] = plan.done
    plan.guardar()
    extract = " ".join(res.respuesta.split())[:400]
    if extract:
        print(f"[plan]    {extract}")
    return True


def _paso_fallido(plan: _Plan, idx: int, paso: str, intentos) -> bool:
    """Ningun agente pudo con el paso. Sin presupuesto y sin haberlo intentado, el
    paso sigue pendiente (se reanuda); si no, queda fallido. Siempre detiene."""
    state, run_id = plan.state, plan.run_id
    motivo = intentos[-1].motivo if intentos else "sin intentos"
    if intentos and intentos[-1].codigo_error == contrato.E_PRESUPUESTO:
        print("[budget] limite diario alcanzado (" + config._budget_left_str()
              + "); se detiene. Reintenta manana o sube budget_per_day.")
        if len(intentos) == 1:       # ni se intento: el paso sigue pendiente
            state["steps"][idx]["status"] = "pending"
            plan.guardar()
            eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx,
                           estado="pendiente", motivo="presupuesto")
            return False
    print(f"[plan] subtarea {idx + 1} fallo con todos los agentes ({motivo}).")
    state["steps"][idx]["status"] = "failed"
    plan.guardar()
    eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx, estado="fallo", motivo=motivo)
    return False


def _validar_plan(plan: _Plan, ok_all: bool) -> str:
    """Valida la rama del plan. Solo se repara un plan que termino sus pasos: uno
    cortado se reanuda primero. Devuelve el veredicto."""
    cfg = plan.cfg if ok_all else {**plan.cfg, "reparaciones": 0}
    _resultados, veredicto, texto, vueltas = validacion._validar_y_reparar(
        plan.wt_path, plan.state.get("base"), plan.prompt, plan.nivel_ultimo, plan.run_id,
        plan.autor, cfg, **({"checkpoint": True} if ok_all else {}))
    plan.state["validacion"] = {"funcional": "ok"}.get(veredicto, veredicto)
    plan.state["reparaciones"] = vueltas
    plan.guardar()
    ejecutor._traza({"gen_ai.operation.name": "validate", "soou.branch": plan.branch,
                     "soou.run_id": plan.run_id, "soou.status": plan.state["validacion"],
                     "soou.reason": texto})
    if veredicto == "fallo":
        print("  [!] la validacion FALLO: revisa la rama antes de aceptar el merge.")
    elif veredicto == "sin_verificacion_funcional":
        print("  [!] " + validacion._AVISO_VEREDICTO[veredicto] + ".")
    return veredicto


def _cerrar_plan(plan: _Plan, ok_all: bool, veredicto: str):
    """Commit final, revision si el nivel la pide y la decision para el usuario;
    un plan cortado queda conservado para reanudar."""
    run_id, root, wt_path, branch = plan.run_id, plan.root, plan.wt_path, plan.branch
    total = len(plan.subs)
    descartar = (f"  descartar: git -C \"{root}\" worktree remove --force \"{wt_path}\" && "
                 f"git -C \"{root}\" branch -D {branch}")
    if not ok_all:
        print(f"\n[plan] {plan.done}/{total} subtareas completadas; worktree conservado "
              "para inspección.")
        print(f"  reanudar : soou run --resume \"{wt_path}\"")
        print(descartar)
        eventos.emitir(run_id, "run_fin", estado="cortado", motivo=f"{plan.done}/{total} pasos",
                       decision_pendiente=True, **plan.rama)
        return
    if not (espacio._checkpoint(wt_path, f"soou plan: {plan.prompt[:70]}")
            or plan.state.get("checkpoints")):
        print("\n[plan] las subtareas no dejaron cambios que commitear (nada que mergear).")
        print(descartar)
        eventos.emitir(run_id, "run_fin", estado="sin_cambios", decision_pendiente=True,
                       **plan.rama)
        return
    rev = revision._revision_automatica(run_id, plan.cfg)
    # tras una correccion, la validacion vigente es la ultima
    veredicto = (eventos.resumen(run_id)["validacion"] or {}).get("veredicto", veredicto)
    print(f"\n[plan] {total} subtareas completas en rama {branch}")
    _sugerir_decision(run_id, root, wt_path, branch)
    eventos.emitir(run_id, "run_fin", estado=_estado_final(veredicto, rev),
                   decision_pendiente=True, veredicto=veredicto,
                   revision=rev["veredicto"] if rev else None, **plan.rama,
                   **_repo_tocado(run_id, root))


def _etiquetas(modelo, reasoning) -> str:
    return ((f" (modelo {modelo})" if modelo else "")
            + (f" (effort {reasoning})" if reasoning is not None else ""))


def cmd_run(args):
    """Vista en vivo + cierre garantizado: si algo explota o el usuario corta,
    el run queda cerrado en el bus (cancelado/fallo), no colgado como 'corriendo'."""
    with eventos.observar(visor.VistaEnVivo()):
        try:
            return _cmd_run(args)
        except KeyboardInterrupt:
            n = agentes.matar_todos()
            _avisar_a_medias()
            eventos.cerrar_abiertos("cancelado", "cortado por el usuario (Ctrl+C)"
                                    + (f"; se detuvo {n} agente(s)" if n else ""))
            raise
        except Exception as e:
            agentes.matar_todos()
            _avisar_a_medias()
            eventos.cerrar_abiertos("fallo", f"error interno: {e}"[:200])
            raise
        finally:
            agentes.matar_todos()
            eventos.cerrar_abiertos("interrumpido", "el proceso terminó sin cerrar el run")


def _estado_final(veredicto, rev) -> str:
    """'con_fallos' si la validacion fallo o la revision rechazo; si no, 'ok'.
    Antes era siempre 'ok': la consola avisaba, pero el bus, la barra y la UI
    daban por listo un run que rompia los tests."""
    if veredicto == "fallo" or (rev and rev.get("veredicto") == "rechazar"):
        return "con_fallos"
    return "ok"


def _avisar_a_medias():
    """Un corte deja el worktree del run con lo que el agente alcanzo a escribir.
    No se borra solo (puede servir), pero se dice donde esta y como descartarlo."""
    for rid in list(eventos._abiertos):
        wt = eventos.resumen(rid).get("wt")
        if not wt or not Path(wt).is_dir():
            continue
        try:
            sucio = subprocess.run(["git", "-C", wt, "status", "--porcelain"], capture_output=True,
                                   text=True, timeout=15).stdout.strip()
        except Exception:
            sucio = ""
        if sucio:
            corto = eventos.corto(rid)
            print(f"[!] run {corto}: el worktree quedo con cambios a medias ({wt}). "
                  f"Revisalos con: soou review {corto} --diff  ·  descartalos con: "
                  f"soou review {corto} --discard")


@dataclass
class _Run:
    """Lo que se decide al empezar un run y comparten sus fases."""
    args: object
    prompt: str
    notes: list
    cfg: dict
    tier: str
    reason: str
    level: str
    flow: str
    run_id: str
    allow_write: bool
    use_brain: bool
    avail: list
    dual: bool

    @property
    def modo(self) -> str:
        return "escribir" if self.allow_write else "leer"

    @property
    def es_plan(self) -> bool:
        return bool(getattr(self.args, "plan", False))

    @property
    def dry(self) -> bool:
        return bool(getattr(self.args, "dry", False))

    def etiquetas(self, ad) -> str:
        return _etiquetas(config._model_for(ad.name, self.level),
                          config._reasoning_for(ad.name, self.level))


def _cmd_run(args):
    """Un run, por fases: clasificar, anunciar, (plan | simulacion | dual), worktree,
    ejecutar con fallback y cerrar. Cada fase es una funcion de abajo."""
    if getattr(args, "resume", None):
        return _reanudar(args.resume)
    if not args.task:
        print("[run] falta una tarea (o usa --resume WORKTREE).")
        return
    run = _clasificar(args)
    _anunciar(run)
    if run.es_plan and _modo_plan(run):
        return
    if run.dry:
        return _simular(run)
    if not run.avail:
        print("[error] no hay agentes disponibles que puedan " + ("escribir." if run.allow_write
              else "leer con una restriccion verificada (mira 'soou agents')."))
        for origen, errores in registro.errores_de_config():
            print(f"  [x] {origen}: no se cargo: {'; '.join(errores)}")
        eventos.emitir(run.run_id, "run_fin", estado="fallo", motivo="sin agentes disponibles")
        return

    ctx = _brain_context(run.prompt, run_id=run.run_id) if run.use_brain else ""
    print(f"[run] id {run.run_id}  ·  en vivo: soou watch {eventos.corto(run.run_id)}  ·  "
          f"recibo: soou receipt {eventos.corto(run.run_id)}")
    req = contrato.TaskRequest(tarea=run.prompt, contexto=ctx, modo=run.modo,
                               run_id=run.run_id, nivel=run.level)
    if run.dual:
        return _correr_dual(run, req)
    wt = None
    if run.allow_write:
        wt = _abrir_worktree(run, req)
        if wt is None:
            return
    res = _ejecutar(run, req)
    if wt is None:
        return _cerrar_lectura(run, res)
    _cerrar_escritura(run, res, wt)


def _reanudar(wt_path):
    """--resume: sigue un plan cortado desde su estado en el worktree."""
    state_path = Path(wt_path) / ".soou-plan.json"
    if not state_path.exists():
        print("[resume] no hay estado de plan en " + wt_path)
        return
    state = json.loads(state_path.read_text(encoding="utf-8"))
    pending = state["subs"][state["done"]:]
    if not pending:
        print("[resume] plan ya completo (" + str(state["done"]) + "/"
              + str(len(state["subs"])) + ").")
        return
    print("[resume] reanudando " + str(len(pending))
          + " subtareas pendientes (de " + str(len(state["subs"]))
          + ") en rama " + state["branch"])
    _run_plan_execute(
        state["prompt"], state["subs"], indice.load_notes(), config.load_config(),
        int(os.environ.get("SOOU_DEPTH", "0")),
        wt=(state["root"], state["wt_path"], state["branch"]),
        start=state["done"])


def _clasificar(args) -> _Run:
    """Nivel de la tarea, si lleva contexto, modo y agentes candidatos en orden."""
    prompt = " ".join(args.task)
    notes = indice.load_notes()
    fused, _ = indice.rank_notes(prompt, notes)
    tier, reason, _strat = router.classify_task(prompt, notes, fused)
    level, flow = router.flow_for(tier, reason)
    cfg = config.load_config()
    use_brain = (level != "trivial" and cfg.get("brain_context", True)
                 and not getattr(args, "no_brain", False))
    allow_write = getattr(args, "write", False)   # seguridad: escribir solo si se pide explícito
    avail = ejecutor.candidatos(level, "escribir" if allow_write else "leer", cfg, prompt)
    # dual-agent: nivel ambiguo/alto-riesgo + perfil con parallel_agents + ≥2 agentes.
    # Verificación cruzada (lectura/plan); no se combina con escritura por seguridad.
    dual = bool(level == "ambiguous/high-risk" and cfg["caps"].get("parallel_agents")
                and len(avail) >= 2 and not allow_write)
    return _Run(args=args, prompt=prompt, notes=notes, cfg=cfg, tier=tier, reason=reason,
                level=level, flow=flow,
                run_id=getattr(args, "run_id", None) or ejecutor.nuevo_run_id(),
                allow_write=allow_write, use_brain=use_brain, avail=avail, dual=dual)


def _anunciar(run: _Run):
    """Nivel y routing en consola; inicio del run en el bus (salvo --dry sin --plan)."""
    print(f"[run] perfil: {run.cfg['profile']}  ·  nivel: {run.level}  ·  flujo: {run.flow}")
    pref = run.avail[0].name if run.avail else "NINGUNO"
    pref_model = config._model_for(pref, run.level) if run.avail else None
    pref_label = f" (modelo {pref_model})" if pref_model else ""
    fallback = [a.name for a in run.avail[1:]]
    print(f"[run] routing (eje costo): preferido -> {pref}{pref_label}  ·  "
          f"fallback -> {fallback or '—'}")
    if run.es_plan or not run.dry:
        eventos.emitir(run.run_id, "run_inicio", tarea=run.prompt, nivel=run.level,
                       tier=run.tier, flujo=run.flow,
                       origen=getattr(run.args, "origen", None) or "cli",
                       escritura=run.allow_write, plan=run.es_plan, perfil=run.cfg["profile"],
                       preferido=pref, modelo_preferido=pref_model, fallback=fallback,
                       cwd=os.getcwd())


def _modo_plan(run: _Run) -> bool:
    """--plan EXPLÍCITO: el usuario lo pidió → descomponer siempre (el gate por nivel
    vive en el modo AUTOMÁTICO, brain_orchestrate). Si sale 1 subtarea, era simple.
    SOOU_DEPTH acota la recursión: los agentes hijos no re-planifican al infinito.
    Devuelve True si el run quedo resuelto aqui."""
    depth = int(os.environ.get("SOOU_DEPTH", "0"))
    if depth >= 2:
        print("[plan] limite de profundidad; ejecuto plano sin descomponer")
        return False
    subs = _plan_task(run.prompt, run.notes, run.run_id)
    if len(subs) <= 1:
        print("[plan] tarea atómica; no se descompone (1 subtarea).")
    else:
        print(f"[plan] descomposicion en {len(subs)} subtareas:")
        for i, subtask in enumerate(subs, 1):
            print(f"  {i}. {subtask}")
    if not run.allow_write:
        eventos.emitir(run.run_id, "run_fin", estado="ok", motivo="solo plan")
        return True   # solo-descomposición
    os.environ["SOOU_DEPTH"] = str(depth + 1)   # los hijos heredan profundidad+1
    _run_plan_execute(run.prompt, subs, run.notes, run.cfg, depth, run_id=run.run_id)
    return True


def _simular(run: _Run):
    """--dry: dice que haria, sin lanzar agentes ni tocar nada."""
    print(f"[dry] inyectaría contexto del cerebro: {run.use_brain} · escritura: {run.allow_write}")
    if run.dual:
        print(f"[dry] DUAL-AGENT: {run.avail[0].name} + {run.avail[1].name} en paralelo "
              "+ verificación cruzada")
    if run.allow_write:
        root = espacio._git_root(".")
        print(f"[dry] escritura en git worktree aparte (rama soou/run-*) de: "
              f"{root or 'NO es repo git -> se abortaría'}")
    if run.use_brain:
        print("[dry] contexto:\n" + (_brain_context(run.prompt) or "  (sin coincidencias)"))


def _correr_dual(run: _Run, req):
    """2 agentes resuelven la MISMA tarea en paralelo y se contrastan (patrón
    dual-planner). Solo lectura: nunca escriben a la vez."""
    print(f"[run] DUAL-AGENT ({run.avail[0].name} + {run.avail[1].name}) · verificación cruzada\n")
    pares = list(enumerate(run.avail[:2]))
    for _, ad in pares:
        print(f"[run] -> {ad.name}{run.etiquetas(ad)}…")
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda p: ejecutor.intentar(p[1], req, intento=p[0]), pares))
    for r in results:
        print(f"\n----- {r.agente} ({'ok' if r.cumple('minimo') else 'falló: ' + r.motivo}) -----")
        print(r.respuesta[:1800])
    oks = [r for r in results if r.cumple("minimo")]
    print("\n[verificación] " + (
        f"{len(oks)}/2 agentes respondieron ({', '.join(r.agente for r in oks)}); "
        "contrasta ambas respuestas antes de decidir." if oks
        else "ningún agente completó."))
    if len(oks) == 2:
        print("[juez] alto acuerdo entre agentes" if _coinciden(oks[0].respuesta, oks[1].respuesta)
              else "[juez] discrepan — revisa ambas")
    for r in oks:                          # captura universal (ambas respuestas)
        _capture_run(run.prompt, r.agente, r.respuesta, run_id=f"{run.run_id}-{r.agente}")
    eventos.emitir(run.run_id, "run_fin", estado="ok" if oks else "fallo",
                   motivo=f"dual: {len(oks)}/2 agentes respondieron")


def _coinciden(a: str, b: str) -> bool:
    """Alto acuerdo entre dos respuestas: una contiene casi todo el vocabulario
    de la otra, o el texto es parecido."""
    normalized = [re.sub(r"\s+", " ", t.lower()).strip() for t in (a, b)]
    words = [set(re.findall(r"\w+", text)) for text in normalized]
    smaller, larger = sorted(words, key=len)
    contained = bool(smaller) and len(smaller & larger) / len(smaller) > 0.6
    return contained or difflib.SequenceMatcher(None, *normalized).ratio() > 0.6


def _abrir_worktree(run: _Run, req):
    """Escritura en un git worktree aparte: el repo no se toca mid-run.
    Devuelve (root, wt_path, branch) o None si no se pudo (el run queda cerrado)."""
    root = espacio._git_root(".")
    if not root:
        print("[aviso] el cwd no es repo git; sin worktree aparte -> aborto la escritura.")
        eventos.emitir(run.run_id, "run_fin", estado="fallo", motivo="el cwd no es repo git")
        return None
    wt_path, branch, err = espacio._make_worktree(root, run.run_id)
    if not wt_path:
        print(f"[aviso] no se pudo crear worktree ({err}); aborto por seguridad.")
        eventos.emitir(run.run_id, "run_fin", estado="fallo", motivo="no se pudo crear worktree")
        return None
    req.workspace = wt_path
    eventos.emitir(run.run_id, "worktree", rama=branch, wt=wt_path, root=root,
                   base=espacio.base_de(wt_path), huella=espacio.huella_repo(root))
    print(f"[run] worktree aparte: rama {branch}")
    return root, wt_path, branch


def _ejecutar(run: _Run, req):
    """Un agente con fallback ordenado; devuelve el resultado util o None."""
    def empezar(ad, r):
        print(f"[run] -> {ad.name}{run.etiquetas(ad)} (write={run.allow_write})…")

    def fallar(ad, r):
        if r.codigo_error == contrato.E_PRESUPUESTO:
            print("[budget] limite diario alcanzado (" + config._budget_left_str()
                  + "); se detiene. Reintenta manana o sube budget_per_day.")
            return
        detalle = " ".join(r.respuesta.split())[:200] or "(sin salida)"
        print(f"[aviso] {ad.name} no sirvio: {r.motivo} ({detalle}); fallback al siguiente…")

    res, _intentos = ejecutor.ejecutar_con_fallback(req, run.avail, empezar, fallar)
    if res is not None:
        print(res.respuesta[:2000])
    return res


def _cerrar_lectura(run: _Run, res):
    """Una respuesta de solo lectura no pasa por validadores: queda marcada asi
    en el cerebro para que el destilado no la trate como hecho comprobado."""
    if res is not None:
        _capture_run(run.prompt, res.agente, res.respuesta, run_id=run.run_id)
    else:
        print("[error] todos los agentes fallaron.")
    eventos.emitir(run.run_id, "run_fin", estado="ok" if res is not None else "fallo",
                   **({} if res is not None else {"motivo": "todos los agentes fallaron"}))


def _cerrar_escritura(run: _Run, res, wt):
    """Validar (con reparacion), capturar, commitear en la rama del run, revisar
    si el nivel lo pide y dejar la decision al usuario."""
    root, wt_path, branch = wt
    if res is None:
        espacio.descartar(root, wt_path, branch)
        print("[run] worktree descartado (el agente no completó).")
        print("[error] todos los agentes fallaron.")
        eventos.emitir(run.run_id, "run_fin", estado="fallo", motivo="todos los agentes fallaron")
        return
    _resultados, veredicto, verificado, _vueltas = validacion._validar_y_reparar(
        wt_path, eventos.resumen(run.run_id).get("base"), run.prompt, run.level, run.run_id,
        res.agente, run.cfg)
    ejecutor._traza({"gen_ai.operation.name": "validate", "soou.branch": branch,
                     "soou.run_id": run.run_id, "soou.status": veredicto,
                     "soou.reason": verificado})
    _capture_run(run.prompt, res.agente, res.respuesta, verificado=verificado,
                 run_id=run.run_id, veredicto=veredicto)
    # COMMIT en la rama del worktree: si no, la rama queda == base y el
    # `git merge` sugerido no traería NADA (el trabajo quedaría varado).
    if not espacio._checkpoint(wt_path, f"soou run: {run.prompt[:70]}"):
        print("\n[worktree] el agente no dejó cambios que commitear (nada que mergear).")
        espacio.descartar(root, wt_path, branch)
        eventos.emitir(run.run_id, "run_fin", estado="sin_cambios")
        return
    rev = revision._revision_automatica(run.run_id, run.cfg)
    veredicto = (eventos.resumen(run.run_id)["validacion"] or {}).get("veredicto", veredicto)
    print(f"\n[worktree] commit en rama '{branch}' — {validacion._AVISO_VEREDICTO[veredicto]}.")
    _sugerir_decision(run.run_id, root, wt_path, branch)
    eventos.emitir(run.run_id, "run_fin", estado=_estado_final(veredicto, rev),
                   decision_pendiente=True, veredicto=veredicto,
                   revision=rev["veredicto"] if rev else None,
                   rama=branch, wt=wt_path, root=root, **_repo_tocado(run.run_id, root))


def _repo_tocado(run_id, root) -> dict:
    """Si tu repo cambio mientras el run trabajaba (fuera de su worktree), lo
    dice. soou no sabe QUIEN lo cambio: pudiste ser tu; un agente con acceso a
    rutas absolutas tambien puede. Devuelve {"repo_cambiado": [...]} o {}."""
    cambios = espacio.cambios_en_repo(root, eventos.resumen(run_id).get("huella"))
    if not cambios:
        return {}
    print(f"  [!] tu repo cambio durante el run, fuera del worktree ({len(cambios)}): "
          + ", ".join(cambios[:6]) + (" ..." if len(cambios) > 6 else ""))
    print("      si no fuiste tu, lo escribio el agente: revisalo antes de aceptar.")
    return {"repo_cambiado": cambios[:50]}


def _sugerir_decision(run_id, root, wt_path, branch):
    """Como revisar, aceptar o descartar la rama del run (soou review o git a mano)."""
    print(f"  revisar  : soou review {eventos.corto(run_id)}   "
          "(aceptar: --accept · descartar: --discard)")
    print(f"  aceptar  : git -C \"{root}\" merge {branch} && "
          f"git -C \"{root}\" worktree remove \"{wt_path}\"")
    print(f"  descartar: git -C \"{root}\" worktree remove --force \"{wt_path}\" && "
          f"git -C \"{root}\" branch -D {branch}")


def _launch_plan_detached(task, origen: str = "mcp"):
    """Lanza un plan con escritura como proceso independiente en segundo plano.
    Devuelve el run_id (para seguirlo con `soou watch`) o None si no se pudo:
    el run existe en el bus desde ANTES de que el proceso hijo arranque."""
    run_id = ejecutor.nuevo_run_id()
    eventos.emitir(run_id, "lanzado", tarea=task, origen=origen)   # antes que el hijo
    if not ejecutor.lanzar_desacoplado(["run", "--plan", "--write", "--run-id", run_id,
                                        "--origen", origen, task]):
        eventos.emitir(run_id, "run_fin", estado="fallo", motivo="no se pudo lanzar el proceso")
        return None
    return run_id
