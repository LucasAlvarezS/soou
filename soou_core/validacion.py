"""Validacion de un run: detectar los validadores del repo (tests, lint, tipos),
correrlos sobre el worktree, clasificarlos (funcional o estatico), dar el
veredicto y, si fallan, el bucle de reparacion que devuelve el fallo al agente
que escribio el cambio. Capa top, debajo de harness y revision."""

from pathlib import Path
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from soou_core import contrato, ejecutor, espacio, eventos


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
            espacio._checkpoint(wt_path, f"soou reparación {vueltas}: {', '.join(nombres)[:60]}")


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
