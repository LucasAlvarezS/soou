"""Modulo harness de soou (extraido de soou.py).

soou.py lo re-exporta; dentro de soou_core se usa como `harness.nombre`."""

from pathlib import Path
import concurrent.futures
import datetime as dt
import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from soou_core import (agentes, compactar, config, contexto, contrato, ejecutor, eventos, indice,
                       registro, router, rutas, saneado, sesiones, vigencia, visor)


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


def _parse_json_list(text: str) -> list[str]:
    """Extrae el primer array JSON de strings presente en un texto."""
    match = re.search(r"\[.*?\]", text, re.DOTALL)
    if not match:
        return []
    try:
        value = json.loads(match.group(0))
    except (json.JSONDecodeError, TypeError):
        return []
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    return []


def _plan_task(task: str, notes, run_id: str | None = None) -> list[str]:
    """Descompone una tarea compleja en subtareas ordenadas sin ejecutarlas."""
    # pasa por el ejecutor como toda llamada a un agente: presupuesto, traza,
    # verificacion minima y fallback; en lectura, solo agentes con lectura segura.
    lista = ejecutor.candidatos("complex", "leer")
    if not lista:
        return [task]
    run_id = run_id or ejecutor.nuevo_run_id()
    req = contrato.TaskRequest(
        tarea=PROMPT_PLAN.format(tarea=task),
        contexto=_brain_context(task, run_id=run_id, paso="plan"), modo="leer",
        nivel="complex", run_id=run_id, paso="plan", operacion="plan", timeout=600)
    res, _ = ejecutor.ejecutar_con_fallback(req, lista)
    subs = _parse_json_list(res.respuesta) if res else []
    propuestas = subs[:5]
    subs = _solo_pasos_que_cambian(propuestas) or [task]
    descartados = [s for s in propuestas if s not in subs]
    eventos.emitir(run_id, "plan", subtareas=subs,
                   **({"descartados": descartados} if descartados else {}))
    if descartados:
        print(f"[plan] descarto {len(descartados)} paso(s) de solo leer/verificar "
              "(cada agente ya lee lo que necesita; la verificacion es de los validadores)")
    return subs


# Cada paso es una invocacion nueva del agente, que vuelve a cargar su contexto
# (en uso real, ~90-225k tokens y ~$0.13 por paso con Claude): un paso que no
# cambia nada es costo puro.
PROMPT_PLAN = (
    "Divide la tarea en el MENOR numero de pasos ordenados que la completan (de 1 a 5).\n"
    "- Si es un solo cambio coherente, devuelve UN solo paso.\n"
    "- Cada paso debe CAMBIAR algo (crear, editar, borrar archivos). No incluyas pasos de "
    "solo leer, revisar, explorar o entender: el agente de cada paso ya lee lo que necesita.\n"
    "- No incluyas pasos de ejecutar o verificar tests: soou corre los validadores al final.\n"
    "Devuelve SOLO un array JSON de strings, sin texto extra.\n\nTarea: {tarea}")

_SOLO_LEE = re.compile(
    r"^\s*(\d+[.)]\s*)?(leer|lee|revisar|revisa|analizar|analiza|entender|entiende|explorar|"
    r"explora|inspeccionar|inspecciona|investigar|investiga|verificar|verifica|validar|valida|"
    r"comprobar|comprueba|confirmar|confirma|probar|prueba|ejecutar|ejecuta|correr|corre|"
    r"read|review|inspect|explore|understand|verify|validate|check|run|test)\b", re.I)
_CAMBIA = re.compile(
    r"\b(agrega\w*|añad\w*|crea\w*|escrib\w*|edit\w*|modific\w*|implement\w*|actualiz\w*|"
    r"corr[ei]g\w*|arregl\w*|elimin\w*|borr\w*|renombr\w*|mueve|mover|refactor\w*|reemplaz\w*|"
    r"add|create|write|edit|modify|implement|update|fix|remove|delete|rename|replace)\b", re.I)


def _solo_pasos_que_cambian(subs: list) -> list:
    """Quita los pasos que solo leen o verifican, aunque el modelo los proponga.
    Un paso que empieza con 'leer' pero tambien crea algo se conserva."""
    return [s for s in subs if not (_SOLO_LEE.search(s) and not _CAMBIA.search(s))]


def _git_root(path="."):
    try:
        r = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def _make_worktree(root, run_id=None):
    """Crea un git worktree en una rama nueva. Devuelve (path, branch, error).

    La rama sale del id del run (fecha + sufijo aleatorio), no de la hora sola:
    con la hora al segundo, dos runs del mismo repo lanzados en el mismo segundo
    (CLI + MCP, o dos llamadas MCP) chocaban en `git worktree add -b`. Si aun asi
    la rama o la carpeta ya existen, se reintenta con otro sufijo."""
    import secrets
    base = sesiones._runs_dir()
    base.mkdir(parents=True, exist_ok=True)
    rid = run_id if run_id and str(run_id).startswith("run-") else ejecutor.nuevo_run_id()
    err = ""
    for intento in range(3):
        branch = "soou/" + (rid if intento == 0 else f"{rid}-{secrets.token_hex(2)}")
        wt = base / (Path(root).name + "--" + branch.replace("/", "-"))
        if wt.exists():
            err = f"ya existe {wt.name}"
            continue
        r = subprocess.run(["git", "-C", root, "worktree", "add", "-b", branch, str(wt)],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            return str(wt), branch, None
        err = r.stderr.strip()
        if "already exists" not in err:
            break
    return None, None, err


def _run_validators(cwd, base=None, detalle: dict | None = None):
    """Validadores detectables sobre el worktree. Devuelve [(nombre, ok, resumen)]
    con ok = True (aprobado), False (fallo) o None (no se pudo ejecutar). Con
    `detalle`, guarda ahi la cola completa de la salida de cada validador que
    fallo: el resumen de 4 lineas no alcanza para que un agente lo corrija.

    El bytecode va a una cache temporal propia de esta validacion: con los .pyc
    en el worktree, una reparacion que reescribia un archivo en el mismo segundo
    y con el mismo tamano dejaba valido el .pyc viejo y los tests corrian el
    codigo ANTERIOR (ademas ensuciaba el worktree con __pycache__)."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="soou-pyc-") as cache:
        env = _entorno_validador()
        env["PYTHONPYCACHEPREFIX"] = cache
        return _correr_validadores(cwd, base, detalle, env)


def _correr_validadores(cwd, base, detalle, env):
    checks = []
    try:
        # con checkpoints por paso el trabajo ya esta commiteado: se compara contra
        # la base del run (si se conoce) ademas de lo que quede sin commitear.
        rango = [base + "..HEAD"] if base else []
        d = subprocess.run(["git", "-C", cwd, "diff", "--stat", *rango],
                           capture_output=True, text=True, timeout=20)
        w = subprocess.run(["git", "-C", cwd, "diff", "--stat"],
                           capture_output=True, text=True, timeout=20) if base else None
        resumen = (d.stdout.strip() + ("\n" + w.stdout.strip() if w and w.stdout.strip() else ""))
        checks.append(("git diff", True, (resumen.strip() or "sin cambios")[:400]))
    except Exception:
        pass
    p = Path(cwd)
    if any(p.glob("*.py")) or (p / "pyproject.toml").exists() or (p / "setup.py").exists():
        try:
            c = subprocess.run([sys.executable, "-m", "compileall", "-q", "-x",
                                r"(node_modules|\.git|\.venv|venv)", "."], cwd=cwd,
                               capture_output=True, text=True, timeout=120, env=env)
            checks.append(("py compile", c.returncode == 0,
                           ((c.stdout + c.stderr).strip() or "ok")[:300]))
            if c.returncode != 0 and detalle is not None:
                detalle["py compile"] = (c.stdout + c.stderr).strip()[-SALIDA_FALLO:]
        except Exception as e:
            checks.append(("py compile", False, str(e)[:200]))
    for nombre, argv, motivo in _detectar_validadores(cwd):
        if argv is None:                       # detectado pero no ejecutable aqui
            checks.append((nombre, None, "no ejecutado: " + motivo))   # None != aprobado
            continue
        try:
            r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                               timeout=VALIDATOR_TIMEOUT, encoding="utf-8", errors="replace",
                               env=env)
            salida = (r.stdout + "\n" + r.stderr).strip().splitlines()
            checks.append((nombre, r.returncode == 0,
                           (" | ".join(l.strip() for l in salida[-4:] if l.strip()) or "ok")[:400]))
            if r.returncode != 0 and detalle is not None:
                detalle[nombre] = "\n".join(salida)[-SALIDA_FALLO:]
        except subprocess.TimeoutExpired:
            checks.append((nombre, False, f"timeout ({VALIDATOR_TIMEOUT}s)"))
        except Exception as e:
            checks.append((nombre, False, str(e)[:200]))
    return checks


VALIDATOR_TIMEOUT = 900
SALIDA_FALLO = 6000             # caracteres finales de la salida de un validador que fallo


def _entorno_validador() -> dict:
    """Entorno de los tests del proyecto: CI=1 (sin prompts ni watchers) y SIN las
    variables internas de soou, que cambian el comportamiento del codigo bajo prueba
    (BRAIN_DISTILL desactiva la captura y hacia fallar en falso a sus tests)."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("BRAIN_DISTILL", "SOOU_DEPTH", "SOOU_HOME")}
    env["CI"] = "1"
    return env


def _detectar_validadores(cwd) -> list:
    """Tests/lint REALES del proyecto: [(nombre, argv | None, motivo)].

    Orden: lo que declare el repo en .soou.json {"validators": ["cmd", ...]} manda;
    si no hay, se autodetecta (npm, pytest/unittest, cargo, go, make). Un comando
    que no se puede correr aca (sin node_modules, sin la herramienta) se reporta
    como omitido en vez de fallar: el worktree no trae dependencias instaladas."""
    p = Path(cwd)
    decl = p / ".soou.json"
    if decl.exists():
        try:
            cmds = json.loads(decl.read_text(encoding="utf-8")).get("validators") or []
            return [(c, shlex.split(c, posix=os.name != "nt"), "") for c in cmds if c.strip()]
        except Exception as e:
            return [(".soou.json", None, f"ilegible ({e})")]
    out = []
    pkg = p / "package.json"
    if pkg.exists():
        try:
            scripts = json.loads(pkg.read_text(encoding="utf-8")).get("scripts") or {}
        except Exception:
            scripts = {}
        npm = shutil.which("npm")
        for s in ("lint", "typecheck", "test"):
            cmd = scripts.get(s, "")
            if not cmd or "no test specified" in cmd:
                continue
            if not npm:
                out.append((f"npm {s}", None, "npm no esta en el PATH"))
            elif not (p / "node_modules").exists():
                out.append((f"npm {s}", None, "sin node_modules en el worktree (npm ci)"))
            else:
                out.append((f"npm {s}", [npm, "run", s, "--silent"], ""))
    tests_dir = next((d for d in ("tests", "test") if (p / d).is_dir()), None)
    py_tests = tests_dir and any((p / tests_dir).rglob("test_*.py"))
    # tests sueltos en la raiz (test_x.py / x_test.py): antes no se detectaban y
    # un run con tests reales quedaba "sin verificacion funcional"
    raiz_tests = not py_tests and (any(p.glob("test_*.py")) or any(p.glob("*_test.py")))
    if raiz_tests:
        tests_dir = "."
    if py_tests or raiz_tests or (p / "pytest.ini").exists():
        try:
            import importlib.util as _ilu
            con_pytest = _ilu.find_spec("pytest") is not None
        except Exception:
            con_pytest = False
        if con_pytest:
            out.append(("pytest", [sys.executable, "-m", "pytest", "-q", "-x"], ""))
        elif tests_dir:
            patron = "*_test.py" if raiz_tests and not any(p.glob("test_*.py")) else "test_*.py"
            out.append(("unittest", [sys.executable, "-m", "unittest", "discover",
                                     "-s", tests_dir, "-p", patron], ""))
    if (p / "Cargo.toml").exists():
        c = shutil.which("cargo")
        out.append(("cargo test", [c, "test", "--quiet"] if c else None, "cargo no esta en el PATH"))
    if (p / "go.mod").exists():
        g = shutil.which("go")
        out.append(("go test", [g, "test", "./..."] if g else None, "go no esta en el PATH"))
    mk = p / "Makefile"
    if not out and mk.exists() and re.search(r"^test:", mk.read_text(errors="ignore"), re.M):
        m = shutil.which("make")
        out.append(("make test", [m, "test"] if m else None, "make no esta en el PATH"))
    return out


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


_FUNCIONAL = re.compile(r"\b(tests?|pytest|unittest|check|spec|e2e)\b", re.I)


def _clase_validador(nombre: str) -> str:
    """basica: el diff y que compile; estatica: lint y tipos; funcional: pruebas.
    Solo una prueba funcional aprobada demuestra que la tarea funciona."""
    if nombre in ("git diff", "py compile"):
        return "basica"
    if nombre in ("npm lint", "npm typecheck"):
        return "estatica"
    return "funcional" if _FUNCIONAL.search(nombre) else "estatica"


def _verificacion_de_validadores(resultados) -> tuple:
    """(veredicto, texto). veredicto: "funcional" (al menos una prueba funcional
    aprobada y ningun fallo), "fallo" (algo fallo) o "sin_verificacion_funcional"
    (solo comprobaciones basicas/estaticas, o nada se pudo ejecutar). Cada
    comprobacion aprobada se registra como tal; lo no ejecutado, como no ejecutado."""
    aprob = [n for n, ok, _ in resultados if ok is True]
    malos = [n for n, ok, _ in resultados if ok is False]
    sin_correr = [n for n, ok, _ in resultados if ok is None]
    partes = []
    if aprob:
        partes.append("aprobadas: " + ", ".join(aprob))
    if sin_correr:
        partes.append("no ejecutadas: " + ", ".join(sin_correr))
    detalle = "; ".join(partes)
    if malos:
        return "fallo", "no (fallaron: " + ", ".join(malos) + (("; " + detalle) if detalle else "") + ")"
    if any(_clase_validador(n) == "funcional" for n in aprob):
        return "funcional", "si (" + detalle + ")"
    if not resultados:
        return "sin_verificacion_funcional", "no (no hay validadores para este repositorio)"
    return "sin_verificacion_funcional", "parcial: sin verificacion funcional (" + detalle + ")"


REPARACIONES = 2                # vueltas de reparacion por run ("reparaciones" en la config)

PROMPT_REPARACION = (
    "Los validadores del proyecto FALLARON despues del cambio hecho para esta tarea:\n"
    "{tarea}\n\nFallos (cola de la salida de cada validador):\n{fallos}\n\n"
    "Corrige el codigo para que pasen, con el cambio minimo.\n"
    "- No borres, saltes, comentes ni debilites tests para que pasen. Si un test "
    "contradice la tarea, corrigelo y explica por que.\n"
    "- Si el fallo NO tiene relacion con el cambio (ya fallaba antes, falta una "
    "dependencia del entorno), no toques nada y explicalo.\n"
    "- Puedes correr los tests para comprobar tu correccion antes de terminar.")


def _reparaciones(cfg) -> int:
    try:
        return max(0, int(cfg.get("reparaciones", REPARACIONES)))
    except (TypeError, ValueError):
        return REPARACIONES


def _validar_y_reparar(wt_path, base, tarea, nivel, run_id, autor, cfg, checkpoint=False):
    """Corre los validadores y, si FALLAN, devuelve la salida al agente que hizo
    el cambio para que lo corrija en el mismo worktree; repite hasta que pasen o
    se agoten las vueltas. Antes, un fallo solo se reportaba y el trabajo
    quedaba roto en la rama. Devuelve (resultados, veredicto, texto, vueltas).

    Cada reparacion pasa por el ejecutor (presupuesto, checkpoint del intento y
    vuelta atras si no sirve) y se le EXIGEN cambios: un agente que concluye que
    el fallo no es suyo no deja cambios y el bucle termina."""
    maximo = _reparaciones(cfg)
    vueltas = 0
    while True:
        detalle = {}
        print("\n[validación]" + (f" (tras la reparación {vueltas})" if vueltas else ""))
        resultados = list(_run_validators(wt_path, base, detalle=detalle))
        _imprimir_validadores(resultados)
        veredicto, texto = _verificacion_de_validadores(resultados)
        eventos.emitir(run_id, "validacion", veredicto=veredicto, texto=texto,
                       reparacion=vueltas,
                       checks=[[n, ok_, b[:200]] for n, ok_, b in resultados])
        if veredicto != "fallo" or vueltas >= maximo:
            return resultados, veredicto, texto, vueltas
        fallidos = [(n, detalle.get(n) or b) for n, ok_, b in resultados if ok_ is False]
        lista = ejecutor.candidatos(nivel, "escribir", cfg, tarea)
        lista.sort(key=lambda a: a.name != autor)          # primero, quien hizo el cambio
        if not lista:
            return resultados, veredicto, texto, vueltas
        vueltas += 1
        nombres = [n for n, _ in fallidos]
        print(f"[reparación {vueltas}/{maximo}] fallaron {', '.join(nombres)} -> "
              f"{lista[0].name} intenta corregirlo")
        eventos.emitir(run_id, "reparacion", intento=vueltas, maximo=maximo, fallas=nombres,
                       agente=lista[0].name)
        fallos = "\n\n".join(f"### {n}\n{salida}" for n, salida in fallidos)
        req = contrato.TaskRequest(
            tarea=PROMPT_REPARACION.format(tarea=tarea[:2000], fallos=fallos[:12000]),
            workspace=wt_path, modo="escribir", exige_cambios=True, run_id=run_id,
            paso=f"reparación {vueltas}/{maximo}", nivel=nivel, operacion="repair")
        res, _ = ejecutor.ejecutar_con_fallback(req, lista)
        eventos.emitir(run_id, "reparacion_fin", intento=vueltas, ok=res is not None,
                       agente=res.agente if res else None)
        if res is None:
            print(f"[reparación {vueltas}/{maximo}] ningún agente pudo corregirlo; "
                  "queda la validación con fallos")
            return resultados, veredicto, texto, vueltas
        print(f"[reparación {vueltas}/{maximo}]    "
              + " ".join(res.respuesta.split())[:300])
        if checkpoint:
            _checkpoint(wt_path, f"soou reparación {vueltas}: {', '.join(nombres)[:60]}")


REVISION_AUTOMATICA = ["ambiguous/high-risk"]   # niveles con revisor de otra familia al final

PROMPT_CORRECCION = (
    "Un revisor de otra familia encontro problemas BLOQUEANTES en el cambio hecho para "
    "esta tarea:\n{tarea}\n\nHallazgos bloqueantes:\n{hallazgos}\n\n"
    "Corrige SOLO estos puntos, con el cambio minimo.\n"
    "- Si un hallazgo es incorrecto, no lo cambies y explica por que.\n"
    "- No borres ni debilites tests para ocultar un problema.\n"
    "- Puedes correr los tests para comprobar tu correccion.")


def revisar_y_corregir(run_id: str, cfg: dict | None = None, corregir: bool = True):
    """Revisor con niveles sobre la rama del run. Si hay hallazgos BLOQUEANTES,
    el agente que escribio los corrige en el worktree, se vuelve a validar (con
    el bucle de reparacion) y se revisa otra vez. Una sola ronda de correccion:
    lo que siga bloqueante queda a la vista para tu decision. Devuelve la ultima
    revision ({veredicto, hallazgos, texto, agente}) o None."""
    cfg = cfg or config.load_config()
    s = eventos.resumen(run_id)
    print("\n[revisión]")
    ronda = 1 + len(s.get("revisiones") or [])
    r = visor.revisar_con_ia(run_id, ronda=ronda)
    if r is None or r["veredicto"] != "rechazar" or not corregir or not s.get("wt"):
        return r
    bloqueantes = [h for h in r["hallazgos"] if h["nivel"] == "bloqueante"]
    autores = visor._autores(s)
    nivel = s.get("nivel") or "complex"
    lista = ejecutor.candidatos(nivel, "escribir", cfg, s.get("tarea") or "")
    lista.sort(key=lambda a: a.name not in autores)       # primero, quien escribio
    if not lista:
        return r
    eventos.emitir(run_id, "correccion", bloqueantes=len(bloqueantes), agente=lista[0].name)
    req = contrato.TaskRequest(
        tarea=PROMPT_CORRECCION.format(
            tarea=s["tarea"][:2000],
            hallazgos="\n".join(f"- {h['texto']}" for h in bloqueantes)),
        workspace=s["wt"], modo="escribir", exige_cambios=True, run_id=run_id,
        paso="corrección de la revisión", nivel=nivel, operacion="repair")
    res, _ = ejecutor.ejecutar_con_fallback(req, lista)
    eventos.emitir(run_id, "correccion_fin", ok=res is not None,
                   agente=res.agente if res else None)
    if res is None:
        print("[revisión] ningún agente pudo corregir los bloqueantes; quedan para tu decisión")
        return r
    antes = subprocess.run(["git", "-C", s["wt"], "rev-parse", "HEAD"], capture_output=True,
                           text=True).stdout.strip() or None
    _checkpoint(s["wt"], f"soou revisión: corrige {len(bloqueantes)} bloqueante(s)")
    # el diff de la revalidacion muestra la correccion, no "sin cambios"
    _validar_y_reparar(s["wt"], antes, s["tarea"], nivel, run_id, res.agente, cfg,
                       checkpoint=True)
    return visor.revisar_con_ia(run_id, ronda=ronda + 1)


def _revision_automatica(run_id: str, cfg: dict):
    """Revisa al final los runs de los niveles en `revision_automatica` (por
    defecto, solo ambiguous/high-risk: los riesgosos y caros)."""
    niveles = cfg.get("revision_automatica", REVISION_AUTOMATICA)
    if not isinstance(niveles, list) or eventos.resumen(run_id).get("nivel") not in niveles:
        return None
    r = revisar_y_corregir(run_id, cfg)
    if r:
        print(visor.texto_revision(r))
    return r


def _imprimir_validadores(resultados):
    for name, vok, brief in resultados:
        marca = {True: "OK   ", False: "FALLO", None: "NO EJ"}[vok]
        print(f"  {marca} {name} [{_clase_validador(name)}]: {brief}")


_AVISO_VEREDICTO = {
    "funcional": "validación funcional OK",
    "fallo": "OJO: validación con fallos",
    "sin_verificacion_funcional": "sin verificación funcional: ninguna prueba comprobó "
                                  "que funcione, revísalo a mano",
}


def _checkpoint(wt_path, mensaje: str) -> bool:
    """Commit en la rama del run tras un paso exitoso: reanudar parte del ultimo
    verde y el diff de cada paso queda revisable. Nunca toca la rama principal."""
    try:
        subprocess.run(["git", "-C", wt_path, "add", "-A", "--", ".", ":(exclude).soou-plan.json"],
                       capture_output=True, timeout=60)
        r = subprocess.run(["git", "-C", wt_path, "commit", "-q", "-m", mensaje],
                           capture_output=True, text=True, timeout=60)
        return r.returncode == 0
    except Exception:
        return False


def _write_plan_state(wt_path, state):
    """Persiste el progreso reanudable del Planner sin interrumpir la ejecucion."""
    try:
        (Path(wt_path) / ".soou-plan.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _run_plan_execute(prompt, subs, notes, cfg, depth, wt=None, start=0, run_id=None):
    """Ejecuta el plan (fan-out multiagente): corre cada subtarea en UN worktree
    COMPARTIDO, cada una con el agente que le toca por cost-routing (clasifica la
    subtarea → nivel → orden de preferencia). NO hace auto-merge: deja el trabajo en
    la rama del worktree y sugiere aceptar/descartar. Devuelve None."""
    if wt is None:
        root = _git_root(".")
        if not root:
            print("[plan] el cwd no es repo git; aborto.")
            eventos.emitir(run_id, "run_fin", estado="fallo", motivo="el cwd no es repo git")
            return
        wt_path, branch, err = _make_worktree(root, run_id)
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
        _write_plan_state(wt_path, state)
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
        _write_plan_state(wt_path, state)
    print(f"[plan] ejecutando {len(subs)} subtareas en worktree aparte (rama {branch})")

    run_id = state.get("run_id") or run_id or ejecutor.nuevo_run_id()
    state["run_id"] = run_id
    _write_plan_state(wt_path, state)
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
            _write_plan_state(wt_path, state)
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
                    _write_plan_state(wt_path, state)
                    eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx,
                                   estado="pendiente", motivo="presupuesto")
                    ok_all = False
                    break
            print(f"[plan] subtarea {i} fallo con todos los agentes ({motivo}).")
            state["steps"][idx]["status"] = "failed"
            _write_plan_state(wt_path, state)
            eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx, estado="fallo",
                           motivo=motivo)
            ok_all = False
            break
        if _checkpoint(wt_path, f"soou paso {i}/{len(subs)}: {sub[:60]}"):
            state["checkpoints"] = state.get("checkpoints", 0) + 1
        eventos.emitir(run_id, "paso_fin", paso=paso, indice=idx, estado="ok",
                       agente=res.agente)
        autor, nivel_ultimo = res.agente, sublevel
        state["steps"][idx]["status"] = "done"
        done += 1
        state["done"] = done
        _write_plan_state(wt_path, state)
        extract = " ".join(res.respuesta.split())[:400]
        if extract:
            print(f"[plan]    {extract}")

    # solo se repara un plan que termino sus pasos: uno cortado se reanuda primero
    if ok_all:
        resultados, veredicto, texto, vueltas = _validar_y_reparar(
            wt_path, state.get("base"), prompt, nivel_ultimo, run_id, autor, cfg,
            checkpoint=True)
    else:
        resultados, veredicto, texto, vueltas = _validar_y_reparar(
            wt_path, state.get("base"), prompt, nivel_ultimo, run_id, autor,
            {**cfg, "reparaciones": 0})
    state["validacion"] = {"funcional": "ok"}.get(veredicto, veredicto)
    state["reparaciones"] = vueltas
    _write_plan_state(wt_path, state)
    ejecutor._traza({"gen_ai.operation.name": "validate", "soou.branch": branch,
                     "soou.run_id": run_id, "soou.status": state["validacion"],
                     "soou.reason": texto})
    if veredicto == "fallo":
        print("  [!] la validacion FALLO: revisa la rama antes de aceptar el merge.")
    elif veredicto == "sin_verificacion_funcional":
        print("  [!] " + _AVISO_VEREDICTO[veredicto] + ".")

    rama = {"rama": branch, "wt": wt_path, "root": root}
    corto = eventos.corto(run_id)
    if ok_all:
        subprocess.run(["git", "-C", wt_path, "add", "-A", "--", ".", ":(exclude).soou-plan.json"],
                       capture_output=True)
        cm = subprocess.run(["git", "-C", wt_path, "commit", "-q", "-m",
                             f"soou plan: {prompt[:70]}"], capture_output=True, text=True)
        if cm.returncode == 0 or state.get("checkpoints"):
            rev = _revision_automatica(run_id, cfg)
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
            root = _git_root(".")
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
        root = _git_root(".")
        if not root:
            print("[aviso] el cwd no es repo git; sin worktree aparte -> aborto la escritura.")
            eventos.emitir(run_id, "run_fin", estado="fallo", motivo="el cwd no es repo git")
            return
        wt_path, branch, err = _make_worktree(root, run_id)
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
    resultados, veredicto, verificado, _vueltas = _validar_y_reparar(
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
    rev = _revision_automatica(run_id, cfg)
    veredicto = (eventos.resumen(run_id)["validacion"] or {}).get("veredicto", veredicto)
    print(f"\n[worktree] commit en rama '{branch}' — {_AVISO_VEREDICTO[veredicto]}.")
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
