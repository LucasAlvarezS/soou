"""Espacio de trabajo de un run: el git worktree aparte, su rama, los puntos
de control (un commit por paso verde) y el estado reanudable del plan.

El repo del usuario no se toca mientras el run trabaja: todo pasa en una rama
soou/<run_id> dentro de runs/. Capa top, debajo de harness."""

from pathlib import Path
import json
import subprocess
from soou_core import ejecutor, sesiones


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


def descartar(root, wt_path, branch) -> None:
    """Quita el worktree del run y su rama (el repo del usuario no se toca)."""
    subprocess.run(["git", "-C", root, "worktree", "remove", "--force", wt_path],
                   capture_output=True)
    subprocess.run(["git", "-C", root, "branch", "-D", branch], capture_output=True)


def base_de(wt_path) -> str | None:
    """Commit de partida del run (HEAD del worktree recien creado)."""
    try:
        r = subprocess.run(["git", "-C", str(wt_path), "rev-parse", "HEAD"],
                           capture_output=True, text=True, timeout=15)
        return r.stdout.strip() or None
    except Exception:
        return None


def huella_repo(root) -> dict:
    """Estado del repo del usuario al empezar el run: HEAD y archivos con cambios.
    Sirve para notar si algo escribio en el repo, fuera del worktree, mientras el
    run trabajaba (un agente con acceso a rutas absolutas puede hacerlo)."""
    try:
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=15).stdout.strip()
        estado = subprocess.run(["git", "-C", str(root), "status", "--porcelain",
                                 "--untracked-files=all"],
                                capture_output=True, text=True, timeout=30).stdout
        return {"head": head, "estado": sorted(l for l in estado.splitlines() if l.strip())}
    except Exception:
        return {}


def cambios_en_repo(root, huella: dict | None) -> list:
    """Lineas de `git status` del repo del usuario que no estaban al empezar el
    run (y un aviso si cambio su HEAD). No dice QUIEN cambio: pudiste ser tu."""
    if not huella:
        return []
    ahora = huella_repo(root)
    if not ahora:
        return []
    nuevas = sorted(set(ahora["estado"]) - set(huella.get("estado") or []))
    if ahora["head"] != huella.get("head"):
        nuevas.insert(0, f"HEAD {str(huella.get('head'))[:10]} -> {ahora['head'][:10]}")
    return nuevas
