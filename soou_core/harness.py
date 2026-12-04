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

from pathlib import Path
import concurrent.futures
import datetime as dt
import difflib
import json
import os
import re
import subprocess
from soou_core import (agentes, config, contexto, contrato, ejecutor, espacio, eventos,
                       indice, planner, revision, router, rutas, saneado, validacion,
                       vigencia, visor)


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


def _run_plan_execute(prompt, subs, notes, cfg, depth, wt=None, start=0, run_id=None):
    """Ejecuta el plan (fan-out multiagente): corre cada subtarea en UN worktree
    COMPARTIDO, cada una con el agente que le toca por cost-routing (clasifica la
    subtarea → nivel → orden de preferencia). NO hace auto-merge: deja el trabajo en
    la rama del worktree y sugiere aceptar/descartar. Devuelve None."""
    if wt is None:
        root = espacio._git_root(".")
        if not root:
            print("[plan] el cwd no es repo git; aborto.")
            eventos.emitir(run_id, "run_fin", estado="fallo", motivo="el cwd no es repo git")
            return
        wt_path, branch, err = espacio._make_worktree(root, run_id)
        if not wt_path:
            print(f"[plan] no se pudo crear worktree ({err}); aborto.")
            eventos.emitir(run_id, "run_fin", estado="fallo", motivo="no se pudo crear worktree")
            return
    else:
        root, wt_path, branch = wt

    if wt is None:
        steps = [{"sub": sub, "agent": None, "model": None,
                  "status": "pending"} for sub in subs]
        base = subprocess.run(["git", "-C", wt_path, "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip() or None
        state = {"prompt": prompt, "subs": subs, "done": start,
                 "branch": branch, "root": root, "wt_path": wt_path,
                 "base": base, "steps": steps}
        espacio._write_plan_state(wt_path, state)
    else:
        state = {"prompt": prompt, "subs": subs, "done": start,
                 "branch": branch, "root": root, "wt_path": wt_path}
        try:
            existing = json.loads(
                (Path(wt_path) / ".soou-plan.json").read_text(encoding="utf-8"))
            steps = existing.get("steps")
            if not isinstance(steps, list) or len(steps) != len(subs):
                steps = [{"sub": sub, "agent": None, "model": None,
                          "status": "done" if i < start else "pending"}
                         for i, sub in enumerate(subs)]
            state.update(existing)
            state.update({"prompt": prompt, "subs": subs, "done": start,
                          "branch": branch, "root": root, "wt_path": wt_path,
                          "steps": steps})
        except Exception:
            state["steps"] = [{"sub": sub, "agent": None, "model": None,
                                "status": "done" if i < start else "pending"}
                               for i, sub in enumerate(subs)]
        espacio._write_plan_state(wt_path, state)
    print(f"[plan] ejecutando {len(subs)} subtareas en worktree aparte (rama {branch})")

    run_id = state.get("run_id") or run_id or ejecutor.nuevo_run_id()
    state["run_id"] = run_id
    espacio._write_plan_state(wt_path, state)
    if wt is not None:          # reanudacion: el run sigue en el mismo bus
        eventos.emitir(run_id, "reanudado", desde=start + 1, tarea=prompt)
        if not any(e.get("tipo") == "plan" for e in eventos.leer(run_id)):
            eventos.emitir(run_id, "plan", subtareas=subs)
    eventos.emitir(run_id, "worktree", rama=branch, wt=wt_path, root=root)
    ok_all = True
    done = start
    autor, nivel_ultimo = None, "complex"     # para la reparacion: quien escribio al final
    for idx in range(start, len(subs)):
        sub = subs[idx]
        i = idx + 1
        # cost-routing por SUBTAREA: la reclasifico para elegir el agente correcto
        fused, _ = indice.rank_notes(sub, notes)
        tier, reason, strat = router.classify_task(sub, notes, fused)
        sublevel, _ = router.flow_for(tier, reason)
        lista = ejecutor.candidatos(sublevel, "escribir", cfg, sub)
        paso = f"{i}/{len(subs)}"
        eventos.emitir(run_id, "paso_inicio", paso=paso, indice=idx, sub=sub, nivel=sublevel)
        if not lista:
            print("[plan] sin agente de escritura.")
            eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx, estado="fallo")
            ok_all = False
            break
        ctx = (_brain_context(sub, run_id=run_id, paso=paso, indice=idx)
               if cfg.get("brain_context", True) else "")
        # una subtarea puede ser de lectura ("revisar X"): no se le exigen cambios,
        # pero el minimo (respuesta, sin "no pude") sigue valiendo.
        req = contrato.TaskRequest(tarea=f"Subtarea ({i}/{len(subs)}): {sub}", contexto=ctx,
                                   workspace=wt_path, modo="escribir", exige_cambios=False,
                                   run_id=run_id, paso=paso, nivel=sublevel, indice=idx)
        state["steps"][idx]["status"] = "running"

        def empezar(ad, r, idx=idx, i=i, sub=sub, sublevel=sublevel):
            modelo = config._model_for(ad.name, sublevel)
            reasoning = config._reasoning_for(ad.name, sublevel)
            state["steps"][idx]["agent"] = ad.name
            state["steps"][idx]["model"] = modelo
            espacio._write_plan_state(wt_path, state)
            print(f"[plan] {i}/{len(subs)} -> {ad.name}{_etiquetas(modelo, reasoning)}: {sub}")

        def fallar(ad, r):
            detalle = " ".join(r.respuesta.split())[:200]
            print(f"[plan]    {ad.name} no sirvio: {r.motivo} ({detalle}); pruebo el siguiente")

        res, intentos = ejecutor.ejecutar_con_fallback(req, lista, empezar, fallar)
        if res is None:
            motivo = intentos[-1].motivo if intentos else "sin intentos"
            if intentos and intentos[-1].codigo_error == contrato.E_PRESUPUESTO:
                print("[budget] limite diario alcanzado (" + config._budget_left_str()
                      + "); se detiene. Reintenta manana o sube budget_per_day.")
                if len(intentos) == 1:       # ni se intento: el paso sigue pendiente
                    state["steps"][idx]["status"] = "pending"
                    espacio._write_plan_state(wt_path, state)
                    eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx,
                                   estado="pendiente", motivo="presupuesto")
                    ok_all = False
                    break
            print(f"[plan] subtarea {i} fallo con todos los agentes ({motivo}).")
            state["steps"][idx]["status"] = "failed"
            espacio._write_plan_state(wt_path, state)
            eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx, estado="fallo",
                           motivo=motivo)
            ok_all = False
            break
        if espacio._checkpoint(wt_path, f"soou paso {i}/{len(subs)}: {sub[:60]}"):
            state["checkpoints"] = state.get("checkpoints", 0) + 1
        eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx, estado="ok",
                       agente=res.agente)
        autor, nivel_ultimo = res.agente, sublevel
        state["steps"][idx]["status"] = "done"
        done += 1
        state["done"] = done
        espacio._write_plan_state(wt_path, state)
        extract = " ".join(res.respuesta.split())[:400]
        if extract:
            print(f"[plan]    {extract}")

    # solo se repara un plan que termino sus pasos: uno cortado se reanuda primero
    if ok_all:
        resultados, veredicto, texto, vueltas = validacion._validar_y_reparar(
            wt_path, state.get("base"), prompt, nivel_ultimo, run_id, autor, cfg,
            checkpoint=True)
    else:
        resultados, veredicto, texto, vueltas = validacion._validar_y_reparar(
            wt_path, state.get("base"), prompt, nivel_ultimo, run_id, autor,
            {**cfg, "reparaciones": 0})
    state["validacion"] = {"funcional": "ok"}.get(veredicto, veredicto)
    state["reparaciones"] = vueltas
    espacio._write_plan_state(wt_path, state)
    ejecutor._traza({"gen_ai.operation.name": "validate", "soou.branch": branch,
                     "soou.run_id": run_id, "soou.status": state["validacion"],
                     "soou.reason": texto})
    if veredicto == "fallo":
        print("  [!] la validacion FALLO: revisa la rama antes de aceptar el merge.")
    elif veredicto == "sin_verificacion_funcional":
        print("  [!] " + validacion._AVISO_VEREDICTO[veredicto] + ".")

    rama = {"rama": branch, "wt": wt_path, "root": root}
    corto = eventos.corto(run_id)
    if ok_all:
        subprocess.run(["git", "-C", wt_path, "add", "-A", "--", ".", ":(exclude).soou-plan.json"],
                       capture_output=True)
        cm = subprocess.run(["git", "-C", wt_path, "commit", "-q", "-m",
                             f"soou plan: {prompt[:70]}"], capture_output=True, text=True)
        if cm.returncode == 0 or state.get("checkpoints"):
            rev = revision._revision_automatica(run_id, cfg)
            # tras una correccion, la validacion vigente es la ultima
            veredicto = (eventos.resumen(run_id)["validacion"] or {}).get("veredicto", veredicto)
            print(f"\n[plan] {len(subs)} subtareas completas en rama {branch}")
            print(f"  revisar  : soou review {corto}   (aceptar: --accept · descartar: --discard)")
            print(f"  aceptar  : git -C \"{root}\" merge {branch} && git -C \"{root}\" worktree remove \"{wt_path}\"")
            print(f"  descartar: git -C \"{root}\" worktree remove --force \"{wt_path}\" && git -C \"{root}\" branch -D {branch}")
            eventos.emitir(run_id, "run_fin", estado=_estado_final(veredicto, rev),
                           decision_pendiente=True, veredicto=veredicto,
                           revision=rev["veredicto"] if rev else None, **rama)
        else:
            print("\n[plan] las subtareas no dejaron cambios que commitear (nada que mergear).")
            print(f"  descartar: git -C \"{root}\" worktree remove --force \"{wt_path}\" && git -C \"{root}\" branch -D {branch}")
            eventos.emitir(run_id, "run_fin", estado="sin_cambios", decision_pendiente=True, **rama)
    else:
        print(f"\n[plan] {done}/{len(subs)} subtareas completadas; worktree conservado para inspección.")
        print(f"  reanudar : soou run --resume \"{wt_path}\"")
        print(f"  descartar: git -C \"{root}\" worktree remove --force \"{wt_path}\" && git -C \"{root}\" branch -D {branch}")
        eventos.emitir(run_id, "run_fin", estado="cortado", motivo=f"{done}/{len(subs)} pasos",
                       decision_pendiente=True, **rama)
    return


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


def _cmd_run(args):
    if getattr(args, "resume", None):
        wt_path = args.resume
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
        return

    if not args.task:
        print("[run] falta una tarea (o usa --resume WORKTREE).")
        return

    prompt = " ".join(args.task)
    notes = indice.load_notes()
    fused, _ = indice.rank_notes(prompt, notes)
    tier, reason, strat = router.classify_task(prompt, notes, fused)
    level, flow = router.flow_for(tier, reason)
    cfg = config.load_config()
    use_brain = (level != "trivial" and cfg.get("brain_context", True)
                 and not getattr(args, "no_brain", False))
    allow_write = getattr(args, "write", False)   # seguridad: escribir solo si se pide explícito
    modo = "escribir" if allow_write else "leer"
    caps = cfg["caps"]
    avail = ejecutor.candidatos(level, modo, cfg, prompt)
    # dual-agent: nivel ambiguo/alto-riesgo + perfil con parallel_agents + ≥2 agentes.
    # Verificación cruzada (lectura/plan); no se combina con escritura por seguridad.
    dual = (level == "ambiguous/high-risk" and caps.get("parallel_agents")
            and len(avail) >= 2 and not allow_write)

    print(f"[run] perfil: {cfg['profile']}  ·  nivel: {level}  ·  flujo: {flow}")
    pref = avail[0].name if avail else "NINGUNO"
    pref_model = config._model_for(pref, level) if avail else None
    pref_label = f" (modelo {pref_model})" if pref_model else ""
    print(f"[run] routing (eje costo): preferido -> {pref}{pref_label}  ·  fallback -> {[a.name for a in avail[1:]] or '—'}")
    run_id = getattr(args, "run_id", None) or ejecutor.nuevo_run_id()
    es_plan = getattr(args, "plan", False)
    if es_plan or not getattr(args, "dry", False):
        eventos.emitir(run_id, "run_inicio", tarea=prompt, nivel=level, tier=tier, flujo=flow,
                       origen=getattr(args, "origen", None) or "cli", escritura=allow_write,
                       plan=es_plan, perfil=cfg["profile"], preferido=pref,
                       modelo_preferido=pref_model,
                       fallback=[a.name for a in avail[1:]], cwd=os.getcwd())
    if getattr(args, "plan", False):
        # --plan EXPLÍCITO: el usuario lo pidió → descomponer siempre (el gate por nivel
        # vive en el modo AUTOMÁTICO, brain_orchestrate). Si sale 1 subtarea, era simple.
        # SOOU_DEPTH acota la recursión: los agentes hijos no re-planifican al infinito.
        depth = int(os.environ.get("SOOU_DEPTH", "0"))
        if depth >= 2:
            print("[plan] limite de profundidad; ejecuto plano sin descomponer")
        else:
            subs = _plan_task(prompt, notes, run_id)
            if len(subs) <= 1:
                print("[plan] tarea atómica; no se descompone (1 subtarea).")
            else:
                print(f"[plan] descomposicion en {len(subs)} subtareas:")
                for i, subtask in enumerate(subs, 1):
                    print(f"  {i}. {subtask}")
            if not getattr(args, "write", False):
                eventos.emitir(run_id, "run_fin", estado="ok", motivo="solo plan")
                return   # solo-descomposición
            os.environ["SOOU_DEPTH"] = str(depth + 1)   # los hijos heredan profundidad+1
            _run_plan_execute(prompt, subs, notes, cfg, depth, run_id=run_id)
            return
    if getattr(args, "dry", False):
        print(f"[dry] inyectaría contexto del cerebro: {use_brain} · escritura: {allow_write}")
        if dual:
            print(f"[dry] DUAL-AGENT: {avail[0].name} + {avail[1].name} en paralelo + verificación cruzada")
        if allow_write:
            root = espacio._git_root(".")
            print(f"[dry] escritura en git worktree aparte (rama soou/run-*) de: {root or 'NO es repo git -> se abortaría'}")
        if use_brain:
            print("[dry] contexto:\n" + (_brain_context(prompt) or "  (sin coincidencias)"))
        return
    if not avail:
        print("[error] no hay agentes disponibles que puedan " + ("escribir." if allow_write
              else "leer con una restriccion verificada (mira 'soou agents')."))
        eventos.emitir(run_id, "run_fin", estado="fallo", motivo="sin agentes disponibles")
        return

    ctx = _brain_context(prompt, run_id=run_id) if use_brain else ""
    print(f"[run] id {run_id}  ·  en vivo: soou watch {eventos.corto(run_id)}  ·  "
          f"recibo: soou receipt {eventos.corto(run_id)}")
    req = contrato.TaskRequest(tarea=prompt, contexto=ctx, modo=modo, run_id=run_id,
                               nivel=level)

    if dual:
        # 2 agentes resuelven la MISMA tarea → se contrastan (patrón dual-planner).
        print(f"[run] DUAL-AGENT ({avail[0].name} + {avail[1].name}) · verificación cruzada\n")
        pares = list(enumerate(avail[:2]))
        for _, ad in pares:
            print(f"[run] -> {ad.name}{_etiquetas(config._model_for(ad.name, level), config._reasoning_for(ad.name, level))}…")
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
            normalized = [re.sub(r"\s+", " ", r.respuesta.lower()).strip() for r in oks]
            words = [set(re.findall(r"\w+", text)) for text in normalized]
            smaller, larger = sorted(words, key=len)
            contained = bool(smaller) and len(smaller & larger) / len(smaller) > 0.6
            similar = difflib.SequenceMatcher(None, *normalized).ratio() > 0.6
            print("[juez] alto acuerdo entre agentes" if (contained or similar)
                  else "[juez] discrepan — revisa ambas")
        for r in oks:                          # captura universal (ambas respuestas)
            _capture_run(prompt, r.agente, r.respuesta, run_id=f"{run_id}-{r.agente}")
        eventos.emitir(run_id, "run_fin", estado="ok" if oks else "fallo",
                       motivo=f"dual: {len(oks)}/2 agentes respondieron")
        return

    # escritura en un git worktree aparte: el repo no se toca mid-run
    wt = None
    if allow_write:
        root = espacio._git_root(".")
        if not root:
            print("[aviso] el cwd no es repo git; sin worktree aparte -> aborto la escritura.")
            eventos.emitir(run_id, "run_fin", estado="fallo", motivo="el cwd no es repo git")
            return
        wt_path, branch, err = espacio._make_worktree(root, run_id)
        if not wt_path:
            print(f"[aviso] no se pudo crear worktree ({err}); aborto por seguridad.")
            eventos.emitir(run_id, "run_fin", estado="fallo", motivo="no se pudo crear worktree")
            return
        req.workspace, wt = wt_path, (root, wt_path, branch)
        eventos.emitir(run_id, "worktree", rama=branch, wt=wt_path, root=root)
        print(f"[run] worktree aparte: rama {branch}")

    def empezar(ad, r):
        print(f"[run] -> {ad.name}{_etiquetas(config._model_for(ad.name, level), config._reasoning_for(ad.name, level))} (write={allow_write})…")

    def fallar(ad, r):
        if r.codigo_error == contrato.E_PRESUPUESTO:
            print("[budget] limite diario alcanzado (" + config._budget_left_str()
                  + "); se detiene. Reintenta manana o sube budget_per_day.")
            return
        detalle = " ".join(r.respuesta.split())[:200] or "(sin salida)"
        print(f"[aviso] {ad.name} no sirvio: {r.motivo} ({detalle}); fallback al siguiente…")

    res, _intentos = ejecutor.ejecutar_con_fallback(req, avail, empezar, fallar)
    ok = res is not None
    if ok:
        print(res.respuesta[:2000])

    if not wt:
        # una respuesta de solo lectura no pasa por validadores: queda marcada asi
        # en el cerebro para que el destilado no la trate como hecho comprobado.
        if ok:
            _capture_run(prompt, res.agente, res.respuesta, run_id=run_id)
        else:
            print("[error] todos los agentes fallaron.")
        eventos.emitir(run_id, "run_fin", estado="ok" if ok else "fallo",
                       **({} if ok else {"motivo": "todos los agentes fallaron"}))
        return

    root, wt_path, branch = wt
    if not ok:
        subprocess.run(["git", "-C", root, "worktree", "remove", "--force", wt_path], capture_output=True)
        subprocess.run(["git", "-C", root, "branch", "-D", branch], capture_output=True)
        print("[run] worktree descartado (el agente no completó).")
        print("[error] todos los agentes fallaron.")
        eventos.emitir(run_id, "run_fin", estado="fallo", motivo="todos los agentes fallaron")
        return
    resultados, veredicto, verificado, _vueltas = validacion._validar_y_reparar(
        wt_path, None, prompt, level, run_id, res.agente, cfg)
    ejecutor._traza({"gen_ai.operation.name": "validate", "soou.branch": branch,
                     "soou.run_id": run_id, "soou.status": veredicto, "soou.reason": verificado})
    _capture_run(prompt, res.agente, res.respuesta, verificado=verificado, run_id=run_id,
                 veredicto=veredicto)
    # COMMIT en la rama del worktree: si no, la rama queda == base y el
    # `git merge` sugerido no traería NADA (el trabajo quedaría varado).
    subprocess.run(["git", "-C", wt_path, "add", "-A", "--", ".", ":(exclude).soou-plan.json"],
                   capture_output=True)
    cm = subprocess.run(["git", "-C", wt_path, "commit", "-q", "-m",
                         f"soou run: {prompt[:70]}"], capture_output=True, text=True)
    if cm.returncode != 0:
        print("\n[worktree] el agente no dejó cambios que commitear (nada que mergear).")
        subprocess.run(["git", "-C", root, "worktree", "remove", "--force", wt_path], capture_output=True)
        subprocess.run(["git", "-C", root, "branch", "-D", branch], capture_output=True)
        eventos.emitir(run_id, "run_fin", estado="sin_cambios")
        return
    rev = revision._revision_automatica(run_id, cfg)
    veredicto = (eventos.resumen(run_id)["validacion"] or {}).get("veredicto", veredicto)
    print(f"\n[worktree] commit en rama '{branch}' — {validacion._AVISO_VEREDICTO[veredicto]}.")
    print(f"  revisar  : soou review {eventos.corto(run_id)}   (aceptar: --accept · descartar: --discard)")
    print(f"  aceptar  : git -C \"{root}\" merge {branch} && git -C \"{root}\" worktree remove \"{wt_path}\"")
    print(f"  descartar: git -C \"{root}\" worktree remove --force \"{wt_path}\" && git -C \"{root}\" branch -D {branch}")
    eventos.emitir(run_id, "run_fin", estado=_estado_final(veredicto, rev),
                   decision_pendiente=True, veredicto=veredicto,
                   revision=rev["veredicto"] if rev else None,
                   rama=branch, wt=wt_path, root=root)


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
