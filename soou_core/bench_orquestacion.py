"""`soou eval --orquestacion`: la eleccion automatica de agente contra elegir a mano.

Cada tarea (tests/fixtures/orquestacion/: repo de juguete + test oculto) corre con
`soou run --write` de verdad en tres condiciones que solo cambian QUE agente y
modelo trabajan:

- auto:   tu routing, tus modelos y tu razonamiento (lo que soou elige solo);
- barato: siempre el agente y el modelo mas baratos de tu config;
- fuerte: siempre el agente y el modelo mas capaces de tu config.

Lo demas es igual en las tres: mismo harness, sin contexto del cerebro (cerebro
vacio, SOOU_EVAL=1: sin hooks ni MCP de soou), una vuelta de reparacion y sin
revision automatica (si no, en "barato" revisaria el modelo caro de la otra
familia). Cada condicion solo ve sus agentes: ningun relevo cruza condiciones.
El test oculto se copia al worktree DESPUES de que el agente termina.

Costo: Claude Code informa su costo en USD (equivalente de API) y es lo unico
que cuenta contra el presupuesto. Codex no informa costo: consume tu cupo y se
reporta aparte. Antes de cada run que puede usar un agente con costo, si lo
gastado mas lo peor visto hasta ahora pasaria el presupuesto, ese run se omite.

Las tareas se corren intercaladas (cada tarea en las tres condiciones antes de
la siguiente): si el presupuesto corta, lo corrido sigue siendo comparable.

Capa superior: lanza soou.py como proceso."""

import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from soou_core import config, router, rutas

FIXTURES = rutas.CODE_DIR / "tests" / "fixtures" / "orquestacion"
# conjuntos de tareas: el basico (funciones sueltas) y el dificil (entender
# codigo existente o encontrar errores en varios archivos)
CONJUNTOS = {"basico": FIXTURES, "dificil": FIXTURES.parent / "orquestacion-dificil"}
RESULTADOS = rutas.CODE_DIR / "benchmarks" / "orquestacion"
SOOU = rutas.CODE_DIR / "soou.py"
NIVELES = ("trivial", "contextual", "complex", "ambiguous/high-risk")
CON_COSTO = {"claude-code"}            # agentes que informan costo en USD
PEOR_INICIAL = 1.6                     # USD: el run mas caro visto con opus antes de medir


def condiciones(cfg: dict, barato: str | None = None, fuerte: str | None = None) -> dict:
    """{condicion: config de soou} a partir de TU config. `barato` / `fuerte`
    ("agente:modelo") fijan esa condicion a mano: el modelo mas barato de la
    config puede no estar disponible para tu cuenta."""
    routing, models = cfg["routing"], cfg.get("models") or {}
    reasoning = cfg.get("reasoning") or {}

    def solo(agente, nivel_modelo, forzado=None):
        if forzado:
            agente, _, modelo = forzado.partition(":")
            razon = None
        else:
            modelo = (models.get(agente) or {}).get(nivel_modelo)
            razon = (reasoning.get(agente) or {}).get(nivel_modelo)
        return {"agents": [{"name": agente, "type": "claude" if agente == "claude-code"
                            else "codex"}],
                "routing": {n: [agente] for n in NIVELES},
                "models": {agente: {n: modelo for n in NIVELES}} if modelo else {},
                "reasoning": {agente: {n: razon for n in NIVELES}} if razon else {}}
    agente_barato = routing.get("trivial", ["codex"])[0]
    agente_fuerte = routing.get("ambiguous/high-risk", ["claude-code"])[0]
    comun = {"reparaciones": 1, "revision_automatica": [], "brain_context": False}
    return {
        "auto": {**comun, "agents": [{"name": "claude-code", "type": "claude"},
                                     {"name": "codex", "type": "codex"}],
                 "routing": routing, "models": models, "reasoning": reasoning},
        "barato": {**comun, **solo(agente_barato, "trivial", barato)},
        "fuerte": {**comun, **solo(agente_fuerte, "ambiguous/high-risk", fuerte)},
    }


def _agente_previsto(cond: dict, prompt: str) -> str:
    """El agente que usara la condicion para esta tarea (para el control de costo)."""
    with_cfg = {**config.load_config(), "verticals": {}}
    from unittest import mock
    with mock.patch.object(config, "load_config", return_value=with_cfg):
        tier, reason, _ = router.classify_task(prompt, [], [])
    nivel, _ = router.flow_for(tier, reason)
    return cond["routing"][nivel][0]


def declarar_validadores(origen: Path, repo: Path) -> None:
    """Modo --validadores: el repo trae tests visibles y los declara en .soou.json
    como validador funcional, como haria un proyecto con CI. Las tareas sin tests
    reciben los de `visibles/` (escritos desde el enunciado, sin sus casos borde:
    el test oculto sigue siendo el juez)."""
    if (origen / "visibles").is_dir():
        shutil.copytree(origen / "visibles", repo, dirs_exist_ok=True)
    carpeta = "tests" if (repo / "tests").is_dir() else "."
    (repo / ".soou.json").write_text(json.dumps({"validators": [
        {"command": f"python -m unittest discover -s {carpeta} -t . -p test_*.py",
         "kind": "functional", "name": "tests"}]}, indent=1), encoding="utf-8")


def _montar(tarea: dict, cond: dict, agente_falso: Path | None, base: Path = FIXTURES,
            validadores: bool = False):
    home = Path(tempfile.mkdtemp(prefix="soou-orq-"))
    repo = home / tarea["id"]
    shutil.copytree(base / tarea["id"] / "repo", repo)
    if validadores:
        declarar_validadores(base / tarea["id"], repo)
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
    git("init", "-q"); git("config", "user.email", "t@t"); git("config", "user.name", "t")
    git("add", "-A"); git("commit", "-qm", "base")
    cfg = dict(cond)
    if agente_falso:                      # --simular: comprueba el circuito sin cupo
        cfg["agents"] = [{"name": a["name"], "type": "cmd", "command": sys.executable,
                          "args": [str(agente_falso), "{prompt}"], "lectura": "sandbox_os"}
                         for a in cond["agents"]]
    (home / "soou.config.json").write_text(json.dumps(cfg), encoding="utf-8")
    env = {**os.environ, "SOOU_HOME": str(home), "SOOU_EVAL": "1", "PYTHONIOENCODING": "utf-8",
           "MODO": "mentir", "VOLCADO": str(home / "prompt.txt"), "REPO_USUARIO": str(repo)}
    env.pop("SOOU_DEPTH", None)
    return home, repo, env


def correr_una(tarea: dict, nombre: str, cond: dict, agente_falso=None,
               base: Path = FIXTURES, validadores: bool = False) -> dict:
    home, repo, env = _montar(tarea, cond, agente_falso, base, validadores)
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, str(SOOU), "run", "--write", tarea["prompt"]],
                           cwd=repo, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=2400)
        salida = (r.stdout + r.stderr)[-3000:]
    except subprocess.TimeoutExpired:
        salida = "timeout del benchmark (2400 s)"
    dur = round(time.time() - t0)
    ev = [json.loads(l) for f in (home / "runs" / "eventos").glob("*.jsonl")
          for l in f.read_text(encoding="utf-8").splitlines()] \
        if (home / "runs" / "eventos").exists() else []
    fin = next((e for e in reversed(ev) if e["tipo"] == "run_fin"), {})
    inicio = next((e for e in ev if e["tipo"] == "run_inicio"), {})
    intentos = [e for e in ev if e["tipo"] == "agente_fin"]
    costo = sum(float((e.get("uso") or {}).get("costo_usd") or 0) for e in intentos)
    tokens = sum(int((e.get("uso") or {}).get(k) or 0) for e in intentos
                 for k in ("tokens_entrada", "tokens_salida"))
    resuelta, detalle = False, "sin worktree: el run no dejo cambios"
    wt = fin.get("wt")
    if wt and Path(wt).is_dir():
        shutil.copy(base / tarea["id"] / "test_oculto.py", Path(wt) / "test_oculto.py")
        t = subprocess.run([sys.executable, "-m", "unittest", "test_oculto"], cwd=wt,
                           capture_output=True, text=True, timeout=120)
        resuelta = t.returncode == 0
        detalle = (t.stdout + t.stderr).strip().splitlines()[-1:] or [""]
        detalle = detalle[0][:200]
    fila = {"tarea": tarea["id"], "dificultad": tarea["dificultad"], "condicion": nombre,
            "nivel": inicio.get("nivel"), "agentes": sorted({e.get("agente") for e in intentos
                                                             if e.get("agente")}),
            "modelos": sorted({str(e.get("modelo")) for e in intentos if e.get("modelo")}),
            "intentos": len(intentos), "estado": fin.get("estado"),
            "veredicto": fin.get("veredicto"), "resuelta": resuelta, "prueba": detalle,
            "costo_usd": round(costo, 4), "tokens": tokens, "duracion_s": dur}
    vals = [e for e in ev if e["tipo"] == "validacion"]
    if vals:                              # por que soou dio ese veredicto
        fila["validacion"] = {"reparaciones": max(int(e.get("reparacion") or 0) for e in vals),
                              "checks": [[c[0], c[1]] for c in vals[-1].get("checks") or []],
                              "tests_tocados": vals[-1].get("tests_tocados") or []}
    if not resuelta:                      # sin rutas del equipo: va a benchmarks/
        fila["salida"] = _anonimo(salida, home)
    shutil.rmtree(home, ignore_errors=True)
    return fila


def _anonimo(texto: str, home: Path) -> str:
    """La salida sin rutas del equipo (carpeta temporal, usuario)."""
    import re
    for r in (str(home), str(home).replace("\\", "/"), str(Path(home).resolve())):
        texto = texto.replace(r, "<tmp>")
    # el nombre de usuario puede tener espacios: hasta el siguiente separador
    texto = re.sub(r"[A-Za-z]:[\\/]Users[\\/][^\\/\r\n\"]+?(?=[\\/])", "<home>", texto)
    return re.sub(r"[A-Za-z]:[\\/]Users[\\/]\S+", "<home>", texto)


def evaluar(presupuesto: float, simular: bool = False, guardar: Path | None = None,
            avisar=print, solo: list | None = None, barato: str | None = None,
            fuerte: str | None = None, conjunto: str = "basico",
            solo_tareas: list | None = None, validadores: bool = False) -> dict:
    base = CONJUNTOS[conjunto]
    tareas = json.loads((base / "tareas.json").read_text(encoding="utf-8"))["tareas"]
    if solo_tareas:                       # repetir corridas puntuales (p.ej. invalidadas)
        tareas = [t for t in tareas if t["id"] in solo_tareas]
    conds = condiciones(config.load_config(), barato, fuerte)
    if solo:
        conds = {k: v for k, v in conds.items() if k in solo}
    falso = rutas.CODE_DIR / "tests" / "fixtures" / "adversarial" / "agente.py" if simular else None
    filas, gastado, peor = [], 0.0, PEOR_INICIAL
    informe = {"fecha": time.strftime("%Y-%m-%d"), "conjunto": conjunto,
               "validadores": validadores, "presupuesto_usd": presupuesto,
               "simulado": simular, "condiciones": conds, "filas": filas}
    for t in tareas:
        for nombre, cond in conds.items():
            agente = _agente_previsto(cond, t["prompt"])
            if not simular and agente in CON_COSTO and gastado + peor > presupuesto:
                filas.append({"tarea": t["id"], "dificultad": t["dificultad"],
                              "condicion": nombre, "omitida": "presupuesto"})
                avisar(f"[omitida] {t['id']} · {nombre}: {gastado:.2f} USD gastados + "
                       f"{peor:.2f} posibles pasaria {presupuesto} USD")
                continue
            avisar(f"[corre] {t['id']} · {nombre} · {agente}")
            f = correr_una(t, nombre, cond, falso, base, validadores)
            filas.append(f)
            gastado += f["costo_usd"]
            if f["costo_usd"] > peor:
                peor = f["costo_usd"]
            avisar(f"   -> {'RESUELTA' if f['resuelta'] else 'no resuelta'} · nivel {f['nivel']}"
                   f" · {','.join(f['agentes']) or '-'} {','.join(f['modelos'])} · "
                   f"{f['costo_usd']:.3f} USD · {f['duracion_s']}s · total {gastado:.2f} USD")
            informe["gastado_usd"] = round(gastado, 4)
            if guardar:
                guardar.parent.mkdir(parents=True, exist_ok=True)
                guardar.write_text(json.dumps(informe, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
    informe["resumen"] = resumen(filas)
    if guardar:
        guardar.write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
    return informe


def resumen(filas: list) -> dict:
    out = {}
    for c in dict.fromkeys(f["condicion"] for f in filas):
        fs = [f for f in filas if f["condicion"] == c and "omitida" not in f]
        durs = [f["duracion_s"] for f in fs]
        out[c] = {"corridas": len(fs), "resueltas": sum(f["resuelta"] for f in fs),
                  "omitidas": sum(1 for f in filas if f["condicion"] == c and "omitida" in f),
                  "costo_usd": round(sum(f["costo_usd"] for f in fs), 3),
                  "tokens_sin_costo": sum(f["tokens"] for f in fs if not f["costo_usd"]),
                  "duracion_mediana_s": statistics.median(durs) if durs else None}
    return out


def imprimir(inf: dict):
    r = inf["resumen"]
    print(f"\n== eval orquestacion · {inf['fecha']} · presupuesto {inf['presupuesto_usd']} USD"
          f" · gastado {inf.get('gastado_usd', 0)} USD" + (" · SIMULADO" if inf["simulado"] else ""))
    print(f"  {'':22}" + "".join(f"{c:>12}" for c in r))
    for k, etiqueta in (("resueltas", "resueltas"), ("corridas", "corridas"),
                        ("omitidas", "omitidas (presupuesto)"), ("costo_usd", "costo USD informado"),
                        ("duracion_mediana_s", "duracion mediana (s)")):
        print(f"  {etiqueta:22}" + "".join(f"{str(r[c][k]):>12}" for c in r))
    print("\n  por tarea (R = resuelta, . = no, - = omitida):")
    tareas = list(dict.fromkeys(f["tarea"] for f in inf["filas"]))
    for t in tareas:
        celdas = []
        for c in r:
            f = next((x for x in inf["filas"] if x["tarea"] == t and x["condicion"] == c), None)
            celdas.append("-" if not f or "omitida" in f else ("R" if f["resuelta"] else "."))
        nivel = next((x.get("nivel") for x in inf["filas"] if x["tarea"] == t and x.get("nivel")), "")
        print(f"  {t:18} {nivel or '':20}" + "".join(f"{x:>12}" for x in celdas))


def cmd_eval_orquestacion(args):
    presupuesto = float(getattr(args, "presupuesto", None) or 0)
    simular = getattr(args, "simular", False)
    if not simular and presupuesto <= 0:
        print("[eval] falta --presupuesto USD (tope de lo que puede gastar el agente con costo).")
        return
    if not simular and not getattr(args, "si", False):
        r = input(f"Corre el set {getattr(args, 'set', None) or 'basico'} x 3 condiciones con agentes reales (tope {presupuesto} USD "
                  "en Claude Code; Codex consume tu cupo). Seguir? [s/N] ")
        if r.strip().lower() not in ("s", "si", "y"):
            return
    solo = getattr(args, "solo", None)
    conjunto = getattr(args, "set", None) or "basico"
    solo_tareas = getattr(args, "tarea", None)
    validadores = bool(getattr(args, "validadores", False))
    sufijo = (("" if conjunto == "basico" else f"-{conjunto}") + ("-validadores" if validadores else "")
              + (("-" + "-".join(solo)) if solo else "")
              + ("-repeticion" if solo_tareas else ""))
    destino = None if simular else RESULTADOS / f"{time.strftime('%Y-%m-%d')}{sufijo}.json"
    inf = evaluar(presupuesto, simular, destino, solo=solo,
                  barato=getattr(args, "barato", None), fuerte=getattr(args, "fuerte", None),
                  conjunto=conjunto, solo_tareas=solo_tareas, validadores=validadores)
    imprimir(inf)
    if destino:
        print(f"\n[eval] guardado en {destino.relative_to(rutas.CODE_DIR).as_posix()}")
