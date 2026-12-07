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


def _run_validators(cwd, base=None, detalle: dict | None = None, origen: str | None = None):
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
        return _correr_validadores(cwd, base, detalle, env, origen)


def _correr_validadores(cwd, base, detalle, env, origen=None):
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
        checks.append(_con_clase(("git diff", True, (resumen.strip() or "sin cambios")[:400]),
                                 "basica"))
    except Exception:
        pass
    p = Path(cwd)
    if any(p.glob("*.py")) or (p / "pyproject.toml").exists() or (p / "setup.py").exists():
        try:
            c = subprocess.run([sys.executable, "-m", "compileall", "-q", "-x",
                                r"(node_modules|\.git|\.venv|venv)", "."], cwd=cwd,
                               capture_output=True, text=True, timeout=120, env=env)
            checks.append(_con_clase(("py compile", c.returncode == 0,
                                      ((c.stdout + c.stderr).strip() or "ok")[:300]), "basica"))
            if c.returncode != 0 and detalle is not None:
                detalle["py compile"] = (c.stdout + c.stderr).strip()[-SALIDA_FALLO:]
        except Exception as e:
            checks.append(_con_clase(("py compile", False, str(e)[:200]), "basica"))
    for v in _detectar_validadores(cwd, origen):
        nombre, argv, motivo = v
        clase = clase_de(v)

        def chequeo(ok, resumen):
            return _con_clase((nombre, ok, resumen), clase)
        if argv is None:                       # detectado pero no ejecutable aqui
            checks.append(chequeo(None, "no ejecutado: " + motivo))   # None != aprobado
            continue
        try:
            r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                               timeout=VALIDATOR_TIMEOUT, encoding="utf-8", errors="replace",
                               env=env)
            salida = (r.stdout + "\n" + r.stderr).strip().splitlines()
            checks.append(chequeo(r.returncode == 0,
                                  (" | ".join(l.strip() for l in salida[-4:] if l.strip())
                                   or "ok")[:400]))
            if r.returncode != 0 and detalle is not None:
                detalle[nombre] = "\n".join(salida)[-SALIDA_FALLO:]
        except subprocess.TimeoutExpired:
            checks.append(chequeo(False, f"timeout ({VALIDATOR_TIMEOUT}s)"))
        except Exception as e:
            checks.append(chequeo(False, str(e)[:200]))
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


def _leer(cwd, ruta: str, origen: str | None) -> str | None:
    """Texto de un archivo del repo: del commit de partida si se da `origen`
    (lo que el usuario tenia, no lo que dejo el agente), si no del worktree."""
    if origen:
        try:
            r = subprocess.run(["git", "-C", str(cwd), "show", f"{origen}:{ruta}"],
                               capture_output=True, text=True, timeout=15,
                               encoding="utf-8", errors="replace")
            return r.stdout if r.returncode == 0 else None
        except Exception:
            return None
    f = Path(cwd) / ruta
    try:
        return f.read_text(encoding="utf-8", errors="ignore") if f.exists() else None
    except OSError:
        return None


def _detectar_validadores(cwd, origen: str | None = None) -> list:
    """Tests/lint REALES del proyecto: [(nombre, argv | None, motivo)].

    Orden: lo que declare el repo en .soou.json manda; si no hay, se autodetecta
    (npm, pytest/unittest, cargo, go, make). Un comando que no se puede correr aca
    (sin node_modules, sin la herramienta) se reporta como omitido en vez de
    fallar: el worktree no trae dependencias instaladas.

    Cada validador sale con su clase (clase_de): la autodeteccion sabe que crea, y
    en .soou.json se declara con "kind" (ver _declarados).

    Con `origen` (el commit de partida del run), .soou.json, package.json y el
    Makefile se leen de ese commit: el worktree lo controla el agente, y un agente
    que escribia su propio .soou.json con un validador trivial "funcional"
    sellaba como comprobado un cambio roto."""
    p = Path(cwd)
    decl = _leer(cwd, ".soou.json", origen)
    if decl is not None:
        return _declarados(decl)
    out = []
    pkg = _leer(cwd, "package.json", origen)
    if pkg is not None:
        try:
            scripts = json.loads(pkg).get("scripts") or {}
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
    mk = _leer(cwd, "Makefile", origen)
    if not out and mk is not None and re.search(r"^test:", mk, re.M):
        m = shutil.which("make")
        out.append(("make test", [m, "test"] if m else None, "make no esta en el PATH"))
    return out


# Clases: basica (el diff y que compile), estatica (lint, tipos, formato: miran el
# codigo sin correrlo) y funcional (pruebas que lo ejecutan). Solo una funcional
# aprobada demuestra que la tarea funciona, y es lo unico que sella una nota del
# run como verification: tests_passed. Antes la clase salia del NOMBRE con una
# regex ("check", "test"...): "ruff check .", "mypy --check-untyped-defs",
# "prettier --check", "cargo check" o "pytest --collect-only" quedaban como
# funcionales y una nota sin ninguna prueba corrida llegaba como comprobada.
BASICAS = ("git diff", "py compile")
# lo que la autodeteccion crea y corre pruebas de verdad
FUNCIONALES_AUTO = ("pytest", "unittest", "npm test", "cargo test", "go test", "make test")
_KINDS = {"functional": "funcional", "funcional": "funcional",
          "static": "estatica", "estatica": "estatica", "estática": "estatica"}
# en .soou.json, un comando en texto sin "kind" solo es funcional si es un
# ejecutor de pruebas conocido; lo demas cuenta como estatico (conservador)
_EJECUTOR_DE_PRUEBAS = re.compile(
    r"^(?:(?:python3?|py)(?:\.exe)?\s+-m\s+(?:pytest|unittest)\b|pytest\b|tox\b|nox\b"
    r"|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b|npx\s+(?:jest|vitest|mocha)\b"
    r"|jest\b|vitest\b|mocha\b|cargo\s+test\b|go\s+test\b|make\s+test\b"
    r"|dotnet\s+test\b|mvn\s+test\b|(?:\./)?gradlew?\s+test\b|ctest\b"
    r"|(?:bundle\s+exec\s+)?rspec\b|phpunit\b|mix\s+test\b|deno\s+test\b)", re.I)
# opciones que listan o comprueban sin correr ninguna prueba
_NO_CORRE = re.compile(r"(?:^|\s)(?:--collect-only|--co|--list(?:-tests)?|--no-run|--dry-run|"
                       r"-run=XXX|--listTests|--typecheck)(?:\s|=|$)", re.I)


class _ConClase(tuple):
    """Tupla de siempre ((nombre, ok, resumen) o (nombre, argv, motivo)) que lleva
    ademas la clase del validador: se desempaqueta igual, y la clase viaja con el
    validador en vez de adivinarse despues por su nombre."""
    clase = None


def _con_clase(valores, clase: str):
    t = _ConClase(valores)
    t.clase = clase
    return t


def clase_de(item) -> str:
    """Clase de un validador o de su resultado. Sin clase adjunta (resultados
    armados a mano), solo los nombres que crea la autodeteccion se reconocen;
    cualquier otro cuenta como estatico."""
    clase = getattr(item, "clase", None)
    if clase:
        return clase
    return _clase_validador(item[0] if isinstance(item, tuple) else item)


def _clase_validador(nombre: str) -> str:
    """Clase por nombre, solo para lo que crea la autodeteccion. Un nombre
    desconocido es estatico: no se infiere funcionalidad de palabras sueltas."""
    if nombre in BASICAS:
        return "basica"
    return "funcional" if nombre in FUNCIONALES_AUTO else "estatica"


def clase_de_comando(cmd: str) -> str:
    """Clase de un comando declarado en texto: funcional solo si es un ejecutor
    de pruebas conocido y no se le pide solo listar o comprobar."""
    cmd = " ".join(str(cmd).split())
    if _EJECUTOR_DE_PRUEBAS.match(cmd) and not _NO_CORRE.search(cmd):
        return "funcional"
    return "estatica"


def _declarados(texto: str) -> list:
    """Validadores de .soou.json. Cada uno es un comando en texto o un objeto:

        {"validators": ["pytest",
                        {"command": "ruff check .", "kind": "static"},
                        {"command": "./e2e.sh", "kind": "functional", "name": "e2e"}]}

    kind: functional | static (o funcional | estatica). En texto, la clase la da
    clase_de_comando. Un kind desconocido no se adivina: el validador se reporta
    como no ejecutado con el motivo."""
    try:
        cmds = json.loads(texto).get("validators") or []
    except Exception as e:
        return [_con_clase((".soou.json", None, f"ilegible ({e})"), "estatica")]
    out = []
    for i, c in enumerate(cmds):
        if isinstance(c, dict):
            cmd = str(c.get("command") or "").strip()
            nombre = str(c.get("name") or cmd).strip()
            kind = str(c.get("kind") or "").strip().lower()
            if not cmd:
                out.append(_con_clase((f".soou.json validators[{i}]", None, "sin command"),
                                      "estatica"))
                continue
            if kind and kind not in _KINDS:
                out.append(_con_clase((nombre, None, f"kind desconocido '{c.get('kind')}' "
                                       "(usa functional o static)"), "estatica"))
                continue
            clase = _KINDS[kind] if kind else clase_de_comando(cmd)
        else:
            cmd = nombre = str(c).strip()
            if not cmd:
                continue
            clase = clase_de_comando(cmd)
        out.append(_con_clase((nombre, partir_comando(cmd), ""), clase))
    return out


def partir_comando(cmd: str) -> list:
    """argv de un comando declarado en texto. En Windows, shlex con posix=False
    respeta las barras de las rutas pero deja las comillas pegadas a cada parte:
    '"C:/Python/python.exe" -c "print(1)"' se lanzaba con las comillas dentro y
    fallaba. Se quitan las que envuelven una parte entera."""
    if os.name != "nt":
        return shlex.split(cmd)
    partes = shlex.split(cmd, posix=False)
    return [x[1:-1] if len(x) >= 2 and x[0] == x[-1] and x[0] in "\"'" else x for x in partes]


# Archivos que deciden si "los tests pasan": tests existentes y la configuracion
# de los validadores. Si el agente los modifica o borra, un verde no prueba nada:
# puede haber debilitado el test (assertTrue(True)), borrado el que fallaba o
# cambiado el script de test. Agregar tests NUEVOS es normal y no cuenta.
_ES_TEST = re.compile(
    r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*\.py$|_test\.(py|go)$|"
    r"\.(test|spec)\.[jt]sx?$|(^|/)conftest\.py$", re.I)
_CONFIG_VALIDACION = re.compile(
    r"(^|/)(\.soou\.json|Makefile|pytest\.ini|tox\.ini|noxfile\.py|"
    r"jest\.config\.[^/]+|vitest\.config\.[^/]+)$")
# archivos que se tocan seguido por otros motivos (dependencias, metadatos):
# solo cuenta si cambio la parte que decide como corren las pruebas
_CON_SECCION = {"package.json", "pyproject.toml", "setup.cfg"}


def _seccion_de_pruebas(ruta: str, texto: str | None):
    """La parte de un archivo que decide como corren las pruebas."""
    if texto is None:
        return None
    nombre = ruta.rsplit("/", 1)[-1]
    if nombre == "package.json":
        try:
            return json.dumps(json.loads(texto).get("scripts") or {}, sort_keys=True)
        except Exception:
            return texto
    cabecera = "[tool.pytest" if nombre == "pyproject.toml" else "[tool:pytest]"
    dentro, out = False, []
    for linea in texto.splitlines():
        if linea.strip().startswith("["):
            dentro = linea.strip().startswith(cabecera)
        if dentro:
            out.append(linea.rstrip())
    return "\n".join(out)


def tocados_de_validacion(cwd, origen: str | None) -> list:
    """[(estado, ruta)] de tests existentes o configuracion de validacion que el
    agente modifico (M), borro (D) o renombro (R) respecto del commit de partida,
    incluidos los cambios sin commitear."""
    if not origen:
        return []
    try:
        r = subprocess.run(["git", "-C", str(cwd), "diff", "--name-status", "-M", origen],
                           capture_output=True, text=True, timeout=30)
    except Exception:
        return []
    out = []
    for linea in r.stdout.splitlines():
        partes = linea.split("\t")
        if len(partes) < 2:
            continue
        estado, ruta = partes[0][:1], partes[1].replace("\\", "/")
        if estado not in "MDR":
            continue
        if ruta.rsplit("/", 1)[-1] in _CON_SECCION:
            antes = _seccion_de_pruebas(ruta, _leer(cwd, ruta, origen))
            if estado == "M" and antes == _seccion_de_pruebas(ruta, _leer(cwd, ruta, None)):
                continue
            out.append((estado, ruta))
        elif _ES_TEST.search(ruta) or _CONFIG_VALIDACION.search(ruta):
            out.append((estado, ruta))
    return out


def originales_pasan(cwd, origen: str | None) -> bool:
    """True si los tests y la configuracion de validacion del commit de partida,
    tal como el usuario los tenia, pasan contra el codigo que dejo el agente.

    Un agente que toca tests podria debilitarlos, y por eso el verde de sus
    tests no prueba la tarea. Pero casi siempre los toca por buenas razones
    (agrega casos, adapta una API que la tarea cambia), y el veredicto se perdia
    en la mayoria de los runs. Aqui se corre una copia del worktree con cada
    test y archivo de validacion devuelto a su version de partida (los que el
    agente agrego, quitados): si eso pasa, el agente no pudo haberlo debilitado."""
    if not origen:
        return False
    import tempfile
    try:
        r = subprocess.run(["git", "-C", str(cwd), "diff", "--name-status", "-M", origen],
                           capture_output=True, text=True, timeout=30)
    except Exception:
        return False
    if r.returncode != 0:
        return False
    rutas = set()
    for linea in r.stdout.splitlines():
        partes = linea.split("\t")
        for ruta in partes[1:]:
            ruta = ruta.replace("\\", "/")
            if (_ES_TEST.search(ruta) or _CONFIG_VALIDACION.search(ruta)
                    or ruta.rsplit("/", 1)[-1] in _CON_SECCION):
                rutas.add(ruta)
    # tests nuevos sin commitear (un conftest.py agregado puede saltar todo)
    try:
        sueltos = subprocess.run(["git", "-C", str(cwd), "ls-files", "--others",
                                  "--exclude-standard"], capture_output=True, text=True,
                                 timeout=30).stdout.splitlines()
    except Exception:
        return False
    rutas |= {x for x in sueltos if _ES_TEST.search(x) or _CONFIG_VALIDACION.search(x)}
    with tempfile.TemporaryDirectory(prefix="soou-orig-") as tmp:
        copia = Path(tmp) / "wt"
        try:
            shutil.copytree(cwd, copia, ignore=shutil.ignore_patterns(
                ".git", "__pycache__", "node_modules", ".venv", "venv"))
            for ruta in rutas:
                destino = copia / ruta
                antes = subprocess.run(["git", "-C", str(cwd), "show", f"{origen}:{ruta}"],
                                       capture_output=True, timeout=15)
                if antes.returncode == 0:
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    destino.write_bytes(antes.stdout)
                elif destino.exists():
                    destino.unlink()
        except Exception:
            return False
        veredicto, _ = _verificacion_de_validadores(_run_validators(str(copia)))
    return veredicto == "funcional"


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
    if any(clase_de(r) == "funcional" for r in resultados if r[1] is True):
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
    # el commit de partida del RUN (no el de esta vuelta): contra el se leen los
    # validadores del usuario y se miran los tests que el agente toco
    origen = (eventos.resumen(run_id).get("base") if run_id else None) or base
    while True:
        detalle = {}
        print("\n[validación]" + (f" (tras la reparación {vueltas})" if vueltas else ""))
        resultados = list(_run_validators(wt_path, base, detalle=detalle, origen=origen))
        _imprimir_validadores(resultados)
        veredicto, texto = _verificacion_de_validadores(resultados)
        tocados = tocados_de_validacion(wt_path, origen)
        if tocados:
            lista = ", ".join(f"{e} {r}" for e, r in tocados[:8])
            print(f"  [!] el agente cambio tests o la configuracion de validacion: {lista}")
            if veredicto == "funcional" and originales_pasan(wt_path, origen):
                print("  [ok] los tests originales del commit de partida tambien pasan")
                texto = (f"si: tests cambiados por el agente ({lista}), y los originales "
                         "del commit de partida tambien pasan. " + texto)
            elif veredicto == "funcional":
                veredicto = "sin_verificacion_funcional"
                texto = ("parcial: tests o validadores existentes cambiados por el agente "
                         f"({lista}) y los originales no pasan o no se pudieron correr; "
                         "el verde no prueba la tarea, revisalos. " + texto)
        eventos.emitir(run_id, "validacion", veredicto=veredicto, texto=texto,
                       **({"tests_tocados": [r for _, r in tocados]} if tocados else {}),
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
    for r in resultados:
        name, vok, brief = r
        marca = {True: "OK   ", False: "FALLO", None: "NO EJ"}[vok]
        print(f"  {marca} {name} [{clase_de(r)}]: {brief}")


_AVISO_VEREDICTO = {
    "funcional": "validación funcional OK",
    "fallo": "OJO: validación con fallos",
    "sin_verificacion_funcional": "sin verificación funcional: ninguna prueba comprobó "
                                  "que funcione, revísalo a mano",
}
