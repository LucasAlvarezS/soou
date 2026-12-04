"""Adaptadores de agentes CLI (Claude Code, Codex, recetas para otros 13 y
binarios genericos). Lanzan el proceso y normalizan la salida; la seleccion
y el routing viven en soou.py.

Extraido de soou.py (que lo re-exporta: `soou.<nombre>` sigue valiendo)."""

from pathlib import Path
import contextvars
import json
import os
import threading
import re
import shutil
import subprocess
import sys
import time

from soou_core import procesos, rutas


class AgentAdapter:
    """Interfaz común. Lanza un agente headless y devuelve {ok, output}."""
    name = "base"
    probe_args = ["--version"]   # invocación barata para el preflight
    can_write = True             # False = solo lectura/plan (no aplica cambios en disco)
    # Qué restricción APLICA el agente cuando soou le pide solo lectura (no qué modo
    # se pidió): "sandbox_os" (el SO lo impide), "aprobacion_cli" (el propio agente
    # niega las herramientas de escritura), "texto" (solo devuelve texto: API),
    # "cliente_acp" (soou concede o niega cada herramienta por ACP),
    # "no_verificada" o None (sin modo lectura). Solo las de RESTRICCIONES_LECTURA
    # cuentan como lectura segura; con las demás, la lectura se rechaza.
    restriccion_lectura = None

    def _bin(self) -> str:
        """Nombre/ruta del ejecutable a resolver (override por adaptador)."""
        return self.name

    def available(self) -> bool:
        return False

    def resolve(self):
        """Ruta real del ejecutable, o None. Ruta absoluta/con separador → tal cual."""
        b = self._bin()
        if os.path.isabs(b) or ("/" in b) or ("\\" in b):
            return b if Path(b).exists() else None
        return shutil.which(b)

    def probe(self, timeout: int = 25):
        """PREFLIGHT: lanza el agente DE VERDAD (--version) para confirmar que se puede
        ejecutar. Combate el falso positivo de 'existe en PATH' pero 'no se puede lanzar'
        (el caso de codex.CMD → WinError 2). Devuelve (ok, detalle)."""
        try:
            r = _launch([self._bin(), *self.probe_args], timeout=timeout)
            out = " ".join(((r.stdout or "") + " " + (r.stderr or "")).split())[:90]
            return (r.returncode == 0, out or "(sin salida)")
        except Exception as e:
            return (False, str(e)[:150])

    def run(self, prompt: str, allow_write: bool = False, timeout: int = 1200,
            model=None, reasoning=None) -> dict:
        raise NotImplementedError


# "cliente_acp": el agente pide cada herramienta por ACP y soou decide (soou_core/acp.py).
RESTRICCIONES_LECTURA = ("sandbox_os", "aprobacion_cli", "cliente_acp", "texto")


class LanzamientoRechazado(Exception):
    """soou se niega a lanzar: el comando no se puede construir de forma segura."""


# Lista BLANCA (no negra) de lo que puede ir sin riesgo en una linea de cmd.exe.
_ARG_SEGURO_CMD = re.compile(r"[A-Za-z0-9 _\-.=:/\\,+@~]*\Z")


def _script_de_shim(exe):
    """[node, script.js] de un shim .cmd de npm, o None si no tiene esa forma.
    Lanzar node directo evita que cmd.exe reinterprete los argumentos."""
    try:
        txt = Path(exe).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    m = re.search(r'"%dp0%\\([^"%]+?\.[cm]?js)"', txt)
    if not m:
        return None
    # el shim usa "\\" como separador: partirlo vale tambien fuera de Windows
    script = Path(exe).parent.joinpath(*m.group(1).split("\\"))
    local = Path(exe).parent / "node.exe"
    node = str(local) if local.exists() else shutil.which("node")
    return [node, str(script)] if (node and script.exists()) else None


def rechazo(nombre, motivo) -> dict:
    """Resultado uniforme cuando el agente no puede cumplir lo pedido: no se lanza."""
    return {"ok": False, "estado": "rechazado", "codigo_error": "E_PERMISO",
            "output": f"{nombre}: rechazado: {motivo}"}


def lectura_segura(adaptador) -> bool:
    # sin restriccion declarada no es lectura segura (y no debe tumbar el run)
    return getattr(adaptador, "restriccion_lectura", None) in RESTRICCIONES_LECTURA


def _comando(argv):
    """argv listo para Popen, con el blindaje de Windows: shim de npm -> node
    directo; otro .cmd/.bat -> cmd /c solo con argumentos de la lista blanca;
    .ps1 -> powershell -File. Lanza LanzamientoRechazado si no es seguro."""
    raw = argv[0]
    exe = raw if (os.path.isabs(raw) or "/" in raw or "\\" in raw) else (shutil.which(raw) or raw)
    rest = list(argv[1:])
    low = exe.lower()
    if os.name == "nt" and low.endswith((".cmd", ".bat")):
        directo = _script_de_shim(exe)
        if directo:                      # npm: node <script.js>, sin pasar por cmd
            cmdarg = [*directo, *rest]
        else:
            # cmd reinterpreta comillas, %VAR%, &, |, saltos de linea... dentro de la
            # linea: solo se admiten argumentos de una lista blanca estricta. El texto
            # libre (el prompt) tiene que ir por stdin o por archivo.
            malos = [a for a in rest if not _ARG_SEGURO_CMD.match(str(a))]
            if malos:
                raise LanzamientoRechazado(
                    f"{Path(exe).name} es un script de cmd y {len(malos)} argumento(s) "
                    "no son seguros en su linea de comandos; pasa el prompt por stdin "
                    "o instala el agente como ejecutable")
            cmdarg = 'cmd /c "' + subprocess.list2cmdline([exe, *rest]) + '"'
    elif os.name == "nt" and low.endswith(".ps1"):
        cmdarg = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe, *rest]
    else:
        cmdarg = [exe, *rest]
    return cmdarg


def _launch(argv, *, stdin_text=None, timeout=1200, cwd=None):
    """Lanza argv con el guard BRAIN_DISTILL=1 (corta los hooks de soou), robusto a cómo
    esté instalado el agente:
    - ruta absoluta / con separador → se usa tal cual (agente fuera de PATH);
    - si no, se resuelve por PATH con `which` (respeta PATHEXT: .exe/.cmd/…);
    - shim .cmd/.bat (npm) → `cmd /c "..."` con comillas exteriores (subprocess no ejecuta
      .cmd directo → WinError 2; y las rutas con espacios rompen cmd sin las comillas);
    - script .ps1 → `powershell -File`.
    Para WSL/docker/`python -m`, el command del GenericAdapter YA es el launcher (wsl/docker/
    python) y esto lo lanza directo."""
    cmdarg = _comando(argv)
    env = dict(os.environ, BRAIN_DISTILL="1")
    # CREATE_NO_WINDOW: sin esto, cada agente lanzado abre una consola (cmd) que
    # aparece/desaparece en Windows — molesto al orquestar varias subtareas.
    noconsole = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(cmdarg, stdin=subprocess.PIPE if stdin_text is not None else
                            subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", env=env, cwd=cwd,
                            creationflags=noconsole, start_new_session=(os.name != "nt"))
    guardian = procesos.vigilar(proc.pid)
    with _lock_vivos:
        _VIVOS.add(proc)
    try:
        out, err = _comunicar_en_vivo(proc, stdin_text, timeout, SALIDA_VIVA.get())
    finally:
        with _lock_vivos:
            _VIVOS.discard(proc)
        procesos.soltar(guardian)
    return subprocess.CompletedProcess(cmdarg, proc.returncode, out, err)


# Agentes vivos de este proceso. Un Ctrl+C llega solo al hilo principal: los
# agentes del modo dual esperan en otros hilos y seguian corriendo (y el
# interprete esperaba a esos hilos para salir). matar_todos() los corta a todos.
_VIVOS: set = set()
_lock_vivos = threading.Lock()


def matar_todos() -> int:
    """Mata el arbol de cada agente que este proceso tenga corriendo. Devuelve cuantos."""
    with _lock_vivos:
        vivos = list(_VIVOS)
    for proc in vivos:
        _matar_arbol(proc)
    return len(vivos)


# Salida en vivo: quien quiera ver lo que el agente imprime MIENTRAS trabaja (el
# ejecutor, para la vista en vivo) fija aqui un callback fn(linea, canal). Es un
# ContextVar: no cambia la firma de ningun adaptador y cada hilo (modo dual) ve
# el suyo. Sin callback, _launch se comporta exactamente como antes.
SALIDA_VIVA = contextvars.ContextVar("soou_salida_viva", default=None)


ESPERA_S = 0.5      # cada cuanto se despierta la espera (atiende Ctrl+C a tiempo)


def _comunicar_en_vivo(proc, stdin_text, timeout, fn):
    """Como communicate(), pero entregando cada linea a fn mientras llega (si
    hay fn). La espera va en tramos cortos: un wait largo no se deja
    interrumpir en Windows y el Ctrl+C llegaba recien cuando el agente
    terminaba. Ante CUALQUIER salida anticipada (tiempo agotado, Ctrl+C, error)
    se mata el arbol del agente: matar solo el proceso no alcanza, deja hijos
    (node, shells, tests) escribiendo en el worktree."""
    partes = {"stdout": [], "stderr": []}

    def leer(stream, canal):
        try:
            for linea in iter(stream.readline, ""):
                partes[canal].append(linea)
                if fn is not None:
                    try:
                        fn(linea.rstrip("\r\n"), canal)
                    except Exception:
                        pass
        except Exception:
            pass

    hilos = [threading.Thread(target=leer, args=(proc.stdout, "stdout"), daemon=True),
             threading.Thread(target=leer, args=(proc.stderr, "stderr"), daemon=True)]
    for h in hilos:
        h.start()
    if stdin_text is not None:
        try:
            proc.stdin.write(stdin_text)
            proc.stdin.close()
        except Exception:
            pass
    def cerrar():
        for s in (proc.stdout, proc.stderr):
            try:
                s.close()
            except Exception:
                pass

    limite = time.monotonic() + timeout if timeout else None
    try:
        while True:
            try:
                proc.wait(timeout=ESPERA_S)
                break
            except subprocess.TimeoutExpired:
                if limite is not None and time.monotonic() >= limite:
                    raise subprocess.TimeoutExpired(proc.args, timeout) from None
    except BaseException:
        _matar_arbol(proc)
        for h in hilos:
            h.join(timeout=10)
        cerrar()
        raise
    for h in hilos:
        h.join(timeout=30)
    cerrar()
    return "".join(partes["stdout"]), "".join(partes["stderr"])


def resumir_linea(linea: str) -> str:
    """Linea de salida de un agente, legible. El stream-json de Claude se traduce
    a lo que hace (herramienta + objetivo, o el texto); el resto pasa tal cual."""
    s = (linea or "").strip()
    if not s.startswith("{"):
        return s[:200]
    try:
        d = json.loads(s)
    except Exception:
        return s[:200]
    if d.get("type") == "assistant":
        trozos = []
        for c in (d.get("message") or {}).get("content") or []:
            if c.get("type") == "tool_use":
                ent = c.get("input") or {}
                obj = (ent.get("file_path") or ent.get("path") or ent.get("pattern")
                       or ent.get("command") or ent.get("description") or "")
                trozos.append(f"[{c.get('name', '')}] {str(obj)[:120]}".rstrip())
            elif c.get("type") == "text" and (c.get("text") or "").strip():
                trozos.append(" ".join(c["text"].split())[:200])
        return " · ".join(trozos)
    return ""                     # system/user/result: ruido para la vista en vivo


def _matar_arbol(proc):
    """Termina un proceso y todos sus descendientes."""
    procesos.matar_arbol(proc.pid)
    try:
        proc.kill()
    except Exception:
        pass


def fallo_lanzamiento(nombre, e) -> dict:
    """Resultado uniforme cuando el lanzamiento no llego a buen termino."""
    if isinstance(e, LanzamientoRechazado):
        return rechazo(nombre, str(e))
    if isinstance(e, subprocess.TimeoutExpired):
        return {"ok": False, "estado": "timeout", "codigo_error": "E_TIMEOUT",
                "output": f"{nombre}: tiempo agotado ({e.timeout}s); se detuvo el agente y sus procesos"}
    return {"ok": False, "estado": "fallo", "codigo_error": "E_LANZAMIENTO",
            "output": f"error lanzando {nombre}: {e}"}


# En escritura (siempre dentro del worktree aislado del run) el agente puede
# correr los tests para comprobar su cambio antes de entregarlo; antes escribia
# a ciegas porque en modo -p cada `python` pedia una aprobacion que nadie daba.
# Solo comandos de test: nada de instalar, borrar ni tocar git.
COMANDOS_DE_TEST = [
    "Bash(python -m unittest:*)", "Bash(python -m pytest:*)", "Bash(pytest:*)",
    "Bash(py -m unittest:*)", "Bash(python3 -m unittest:*)", "Bash(python3 -m pytest:*)",
    "Bash(npm test:*)", "Bash(npm run test:*)", "Bash(cargo test:*)", "Bash(go test:*)",
]


class ClaudeAdapter(AgentAdapter):
    name = "claude-code"
    restriccion_lectura = "aprobacion_cli"

    def _bin(self) -> str:
        return "claude"

    def available(self) -> bool:
        return self.resolve() is not None

    def run(self, prompt, allow_write=False, timeout=1200, cwd=None, model=None,
            reasoning=None) -> dict:
        tools = ["Read", "Grep", "Glob"] + (["Write", "Edit", *COMANDOS_DE_TEST]
                                            if allow_write else [])
        argv = ["claude", "-p"]                    # el prompt va por stdin
        if model:
            argv += ["--model", model]
        argv += ["--allowedTools", *tools]
        if allow_write:
            argv += ["--permission-mode", "acceptEdits"]
        else:
            # acceptEdits aprobaria ediciones aunque no esten en allowedTools: en
            # lectura se usa el modo por defecto (headless niega lo no permitido) y
            # ademas se niegan explicitamente las herramientas que escriben.
            argv += ["--permission-mode", "default",
                     "--disallowedTools", "Write", "Edit", "NotebookEdit", "Bash"]
        # stream-json (exige --verbose con -p): una linea JSON por evento, asi la
        # vista en vivo ve cada herramienta que usa; la ultima linea trae el
        # resultado, los tokens y el costo.
        argv += ["--output-format", "stream-json", "--verbose"]
        if rutas.en_evaluacion():
            # eval: sin servidores MCP (ni el de soou), sin hooks (los de soou
            # inyectan el cerebro real) y sin guardar la sesion. Igual con y sin
            # memoria: solo cambia el contexto que va en el prompt.
            argv += ["--strict-mcp-config", "--settings", '{"disableAllHooks":true}',
                     "--no-session-persistence"]
        try:
            r = _launch(argv, stdin_text=prompt, timeout=timeout, cwd=cwd)
        except Exception as e:
            return fallo_lanzamiento(self.name, e)
        d = _resultado_claude(r.stdout or "")
        if d is None:
            return {"ok": r.returncode == 0, "output": (r.stdout or r.stderr or "")}
        out = {"ok": (not d.get("is_error")) and r.returncode == 0,
               "output": d.get("result", "")}
        uso = uso_claude(d)
        if uso:
            out["uso"] = uso
        return out


def _resultado_claude(stdout: str) -> dict | None:
    """El objeto resultado de Claude: un JSON entero (json) o la ultima linea
    type=result del stream (stream-json)."""
    try:
        d = json.loads(stdout)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    for linea in reversed(stdout.splitlines()):
        linea = linea.strip()
        if not linea.startswith("{"):
            continue
        try:
            d = json.loads(linea)
        except Exception:
            continue
        if isinstance(d, dict) and d.get("type") == "result":
            return d
    return None


def uso_claude(d: dict) -> dict:
    """Tokens y costo tal como Claude los informa; lo que no informa no se inventa."""
    u = d.get("usage") or {}
    uso = {}
    for k_in, k_out in (("input_tokens", "tokens_entrada"), ("output_tokens", "tokens_salida"),
                        ("cache_read_input_tokens", "tokens_cache_leidos"),
                        ("cache_creation_input_tokens", "tokens_cache_creados")):
        if isinstance(u.get(k_in), (int, float)):
            uso[k_out] = u[k_in]
    if isinstance(d.get("total_cost_usd"), (int, float)):
        uso["costo_usd"] = round(d["total_cost_usd"], 6)
    if isinstance(d.get("num_turns"), int):
        uso["turnos"] = d["num_turns"]
    return uso


class CodexAdapter(AgentAdapter):
    name = "codex"
    restriccion_lectura = "sandbox_os"          # -s read-only

    def _bin(self) -> str:
        return "codex"

    def available(self) -> bool:
        return self.resolve() is not None

    def run(self, prompt, allow_write=False, timeout=1200, cwd=None, model=None,
            reasoning=None) -> dict:
        # allow_write: `--approve-for-me` = escritura autónoma auto-aprobada en el
        # workspace (implica sandbox workspace-write; por eso NO admite -s a la vez).
        # Sin escritura: -s read-only (planificar/verificar sin tocar archivos).
        # -C fija la raíz de trabajo (el worktree aislado); sin él, codex exec en un
        # dir nuevo solo DESCRIBÍA el cambio en vez de aplicarlo.
        flags = ["--approve-for-me"] if allow_write else ["-s", "read-only"]
        # el worktree aislado NO está en los [projects] trusted de Codex → sin esto falla
        # con "Not inside a trusted directory"; lo salteamos (ya estamos sandboxeados por el worktree).
        flags += ["--skip-git-repo-check"]
        if cwd:
            flags += ["-C", str(cwd)]
        if model:
            flags += ["-m", model]
        if reasoning:
            flags += ["-c", "model_reasoning_effort=" + reasoning]
        if rutas.en_evaluacion():
            # eval: sin el MCP de soou (no consulta el cerebro real) y sin guardar la
            # sesion. Codex no tiene hooks de soou; el resto de su configuracion
            # es la misma con y sin memoria.
            flags += ["-c", "mcp_servers.soou.enabled=false", "--ephemeral"]
        # el prompt va por STDIN (`-`) para no pelear con el quoting de cmd/.CMD
        try:
            r = _launch(["codex", "exec", *flags, "-"], stdin_text=prompt,
                        timeout=timeout, cwd=cwd)
        except Exception as e:
            return fallo_lanzamiento(self.name, e)
        return {"ok": r.returncode == 0, "output": (r.stdout or r.stderr or "")}


class GenericAdapter(AgentAdapter):
    """Conecta CUALQUIER IA/CLI por config (Eje 6, agnóstico de proveedor).
    En soou.config.json:  {"name":"deepseek","type":"cmd",
                           "command":"deepseek","args":["run","{prompt}"]}
    {prompt} se sustituye por la tarea; si ningún arg lo trae, se añade al final."""
    def __init__(self, name, command, cmd_args=None, probe_args=None, lectura=None):
        self.name = name
        self._command = command
        self._args = cmd_args or ["{prompt}"]
        # un comando arbitrario no garantiza nada: la lectura solo se admite si el
        # usuario declara la restriccion que aplica ("lectura" en soou.config.json)
        self.restriccion_lectura = lectura
        if probe_args is not None:
            self.probe_args = probe_args

    def _bin(self) -> str:
        return self._command

    def available(self) -> bool:
        return self.resolve() is not None

    def run(self, prompt, allow_write=False, timeout=1200, cwd=None, model=None,
            reasoning=None) -> dict:
        if not allow_write and not lectura_segura(self):
            return rechazo(self.name, "comando generico sin restriccion de lectura declarada")
        argv = [self._command]
        used = False
        for a in self._args:
            if "{prompt}" in a:
                argv.append(a.replace("{prompt}", prompt)); used = True
            else:
                argv.append(a)
        if not used:
            argv.append(prompt)
        try:
            r = _launch(argv, timeout=timeout, cwd=cwd)   # maneja shims .cmd (gemini, etc.)
        except Exception as e:
            return fallo_lanzamiento(self.name, e)
        return {"ok": r.returncode == 0, "output": (r.stdout or r.stderr or "")}


RECIPE_REGISTRY = {
    "aider":        {"bins": ["aider"],
                     "model_flag": "--model",
                     "write": ["--yes-always", "--no-pretty", "--no-stream", "--message", "{prompt}"],
                     "read":  ["--dry-run", "--no-pretty", "--no-stream", "--message", "{prompt}"],
                     "lectura": "aprobacion_cli"},
    "gemini":       {"bins": ["gemini"],
                     "model_flag": "-m",
                     "write": ["--approval-mode", "yolo", "-p", "{prompt}"],
                     "read":  ["--approval-mode", "plan", "-p", "{prompt}"],
                     "lectura": "aprobacion_cli"},
    "qwen":         {"bins": ["qwen"],
                     "model_flag": "-m",
                     "write": ["--approval-mode", "yolo", "-p", "{prompt}"],
                     "read":  ["--approval-mode", "plan", "-p", "{prompt}"],
                     "lectura": "aprobacion_cli"},
    "cursor-agent": {"bins": ["cursor-agent"],
                     "write": ["-p", "--force", "--output-format", "text", "{prompt}"],
                     "read":  ["-p", "--output-format", "text", "{prompt}"],
                     "lectura": "no_verificada"},
    "opencode":     {"bins": ["opencode"],
                     "model_flag": "-m",
                     "write": ["run", "{prompt}", "--auto"], "read": ["run", "{prompt}"],
                     "lectura": "no_verificada"},
    "goose":        {"bins": ["goose"],
                     "write": ["run", "--no-session", "-t", "{prompt}"],
                     "read":  None},          # mismo comando que write: no hay solo lectura
    "amp":          {"bins": ["amp"],
                     "write": ["-x", "{prompt}"], "read": None},
    "crush":        {"bins": ["crush"],
                     "write": ["run", "--yolo", "{prompt}"], "read": ["run", "{prompt}"],
                     "lectura": "no_verificada"},
    "copilot":      {"bins": ["copilot"],
                     "write": ["-p", "{prompt}", "--allow-all-tools"],
                     "read":  ["-p", "{prompt}"],
                     "lectura": "aprobacion_cli"},   # sin --allow-all-tools niega herramientas
    "openhands":    {"bins": ["openhands"],
                     "write": ["--headless", "-t", "{prompt}"],
                     "read":  None},
    "droid":        {"bins": ["droid"],
                     "model_flag": "-m",
                     "write": ["exec", "--auto", "medium", "{prompt}"],
                     "read":  ["exec", "{prompt}"],
                     "lectura": "aprobacion_cli"},   # droid exec es read-only por defecto
    "amazon-q":     {"bins": ["q"],
                     "write": ["chat", "--no-interactive", "--trust-all-tools", "{prompt}"],
                     "read":  ["chat", "--no-interactive", "{prompt}"],
                     "lectura": "no_verificada"},
    "continue":     {"bins": ["cn"],
                     "write": ["-p", "{prompt}", "--allow", "*"],
                     "read":  ["-p", "{prompt}"],
                     "lectura": "no_verificada"},
}


class RecipeAdapter(AgentAdapter):
    """Agente genérico guiado por una receta del RECIPE_REGISTRY (o pasada en config).
    Cubre las CLIs 'prompt → aplica → imprime' (aider/gemini/qwen/cursor-agent/opencode/
    goose/amp/crush). El éxito = returncode 0 (sin parseo especial de salida)."""
    def __init__(self, name, recipe):
        self.name = name
        self.r = recipe
        self.probe_args = recipe.get("probe", ["--version"])
        self.restriccion_lectura = recipe.get("lectura") if recipe.get("read") else None

    def _bin(self) -> str:
        for b in self.r["bins"]:
            if shutil.which(b):
                return b
        return self.r["bins"][0]

    def available(self) -> bool:
        return any(shutil.which(b) for b in self.r["bins"])

    def run(self, prompt, allow_write=False, timeout=1200, cwd=None, model=None,
            reasoning=None) -> dict:
        if allow_write:
            tmpl = self.r["write"]
        else:
            # NUNCA se usa la receta de escritura para leer: sin modo lectura, o con
            # uno cuya restriccion no esta verificada, el agente queda fuera.
            tmpl = self.r.get("read")
            if not tmpl:
                return rechazo(self.name, "la receta no tiene modo de solo lectura")
            if not lectura_segura(self):
                return rechazo(self.name, "su modo lectura no esta verificado ("
                               + str(self.restriccion_lectura) + "); si confias en el, "
                               'declara "lectura": "aprobacion_cli" en soou.config.json')
        por_stdin = self.r.get("prompt_via") == "stdin"
        argv = [self._bin()]
        if model and self.r.get("model_flag"):
            argv += [self.r["model_flag"], model]
        if por_stdin:
            argv += [t for t in tmpl if t != "{prompt}"]
        else:
            argv += [(prompt if t == "{prompt}" else t) for t in tmpl]
        try:
            r = _launch(argv, stdin_text=prompt if por_stdin else None,
                        timeout=timeout, cwd=cwd)
        except Exception as e:
            return fallo_lanzamiento(self.name, e)
        return {"ok": r.returncode == 0, "output": (r.stdout or r.stderr or "")}


def lanzar_desacoplado(args: list, cwd=None) -> bool:
    """Lanza `soou.py <args>` como proceso independiente, sin consola ni salida,
    que sobrevive a quien lo lanzo (un hook, la UI, una herramienta MCP)."""
    try:
        flags = 0
        if os.name == "nt":   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            flags = 0x00000008 | subprocess.CREATE_NEW_PROCESS_GROUP
        codigo = Path(__file__).resolve().parent.parent
        subprocess.Popen([sys.executable, str(codigo / "soou.py"), *args],
                         cwd=str(cwd or os.getcwd()), creationflags=flags, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, env=dict(os.environ),
                         start_new_session=(os.name != "nt"))
        return True
    except Exception:
        return False
