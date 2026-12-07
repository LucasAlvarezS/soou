"""Procesos de los agentes: saber si un proceso vive y no dejar huerfanos.

Un agente corre en su propia sesion (POSIX) o sin consola (Windows), asi que
no recibe el Ctrl+C del usuario ni muere con la terminal. Antes, si soou se
cortaba, el agente seguia escribiendo en el worktree y gastando tokens hasta
terminar solo. Dos defensas:

- quien lanza el agente lo mata, con todo su arbol, ante cualquier salida
  (agentes._launch y agentes.matar_todos);
- un guardian por agente (este archivo como script): un proceso minimo que
  vigila a soou y, si soou desaparece sin limpiar (kill, terminal cerrada),
  mata el arbol del agente. Sale solo cuando el agente termina.

Capa base: solo libreria estandar. Lo usan agentes (lanzar) y eventos (saber si
el proceso de un run sigue vivo)."""

import os
import subprocess
import sys

INTERVALO_S = 0.5


def vivo(pid) -> bool:
    """True si existe un proceso con ese pid. Nunca lo toca: en Windows
    os.kill(pid, 0) lo TERMINARIA, por eso se consulta con la API."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5         # acceso denegado: existe
        try:
            codigo = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(codigo)):
                return True
            return codigo.value == 259                  # STILL_ACTIVE
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return not _zombie(pid)


def _zombie(pid: int) -> bool:
    """POSIX: un proceso que termino sigue existiendo como zombie hasta que su
    padre lo recoge, y os.kill(pid, 0) lo da por vivo. Si es hijo nuestro, se
    recoge aqui; si no, en Linux se mira su estado en /proc. Sin esto, el
    guardian esperaba para siempre a un hijo ya terminado (la CI de Linux y
    macOS se colgaba en test_el_guardian_sale_solo_cuando_el_agente_termina)."""
    try:
        recogido, _ = os.waitpid(pid, os.WNOHANG)
        if recogido == pid:
            return True
    except ChildProcessError:
        pass                                    # no es hijo nuestro
    except OSError:
        pass
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            estado = f.read().rsplit(b")", 1)[-1].split()[0]
        return estado == b"Z"
    except (OSError, IndexError):
        return False


def matar_arbol(pid) -> None:
    """Termina un proceso y todos sus descendientes (el agente lanza node,
    shells, tests...). El agente es lider de su sesion en POSIX: su grupo es su pid."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))],
                           capture_output=True, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            import signal
            os.killpg(int(pid), signal.SIGKILL)
    except Exception:
        pass


def vigilar(pid_agente):
    """Lanza el guardian del agente. Devuelve su Popen (o None si no se pudo:
    vigilar es una defensa extra, nunca impide lanzar al agente)."""
    try:
        pid_agente = int(pid_agente)
    except (TypeError, ValueError):
        return None
    try:
        nt = os.name == "nt"
        return subprocess.Popen(
            [sys.executable, "-I", os.path.abspath(__file__), str(os.getpid()), str(pid_agente)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
            if nt else 0,
            start_new_session=not nt, close_fds=True)
    except Exception:
        return None


def soltar(guardian) -> None:
    """El agente termino por las buenas: el guardian ya no hace falta."""
    if guardian is None:
        return
    try:
        guardian.kill()
        guardian.wait(timeout=5)
    except Exception:
        pass


def guardian(pid_padre: int, pid_agente: int, intervalo: float = INTERVALO_S) -> str:
    """Bucle del guardian. Devuelve por que salio: 'agente_termino' o 'padre_murio'."""
    import time
    while True:
        if not vivo(pid_agente):
            return "agente_termino"
        if not vivo(pid_padre):
            matar_arbol(pid_agente)
            return "padre_murio"
        time.sleep(intervalo)


if __name__ == "__main__":
    try:
        guardian(int(sys.argv[1]), int(sys.argv[2]))
    except Exception:
        pass
