"""Cortes y huerfanos: lo que pasa con el agente cuando soou se corta.

Reproduce la prueba de confiabilidad: antes, un Ctrl+C se atendia recien cuando
el agente terminaba solo (hasta 20 min gastando tokens), y si soou moria de
golpe el agente seguia escribiendo en el worktree. Procesos reales, sin agentes
de verdad: el "agente" es un python que duerme y anota su pid.
"""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from soou_core import agentes, eventos, harness, procesos, sesiones  # noqa: E402

DORMILON = ("import os, sys, time, pathlib\n"
            "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
            "time.sleep(60)\n")


def _esperar(cond, limite=10.0):
    t0 = time.time()
    while time.time() - t0 < limite:
        if cond():
            return True
        time.sleep(0.1)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pidf = self.tmp / "agente.pid"
        self.argv = [sys.executable, "-c", DORMILON, str(self.pidf)]

    def tearDown(self):
        if self.pidf.exists():
            procesos.matar_arbol(int(self.pidf.read_text()))

    def pid_agente(self):
        self.assertTrue(_esperar(self.pidf.exists), "el agente no arranco")
        return int(self.pidf.read_text())


class Vivo(Base):
    def test_vivo_y_muerto(self):
        self.assertTrue(procesos.vivo(os.getpid()))
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.assertFalse(procesos.vivo(p.pid))
        for raro in (None, 0, -1, "x"):
            self.assertFalse(procesos.vivo(raro))

    @unittest.skipIf(os.name == "nt", "los zombies son de POSIX")
    def test_un_hijo_terminado_sin_recoger_no_esta_vivo(self):
        """POSIX: el hijo termino pero nadie hizo wait: es un zombie y os.kill(pid, 0)
        lo daba por vivo. El guardian esperaba para siempre (CI colgada)."""
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        self.assertTrue(_esperar(lambda: not procesos.vivo(p.pid), 10))
        p.wait()

    def test_consultar_no_mata(self):
        """En Windows os.kill(pid, 0) TERMINA el proceso: vivo() no debe usarlo."""
        p = subprocess.Popen(self.argv)
        try:
            pid = self.pid_agente()
            for _ in range(3):
                self.assertTrue(procesos.vivo(pid))
            self.assertIsNone(p.poll())
        finally:
            p.kill()
            p.wait()


class CtrlC(Base):
    def test_ctrl_c_se_atiende_al_instante_y_mata_al_agente(self):
        guion = ("import sys, threading, time, _thread\n"
                 f"sys.path.insert(0, {str(RAIZ)!r})\n"
                 "from soou_core import agentes\n"
                 "threading.Timer(1.0, _thread.interrupt_main).start()\n"
                 "t0 = time.time()\n"
                 "try:\n"
                 f"    agentes._launch({self.argv!r}, timeout=120)\n"
                 "except KeyboardInterrupt:\n"
                 "    print(f'cortado {time.time() - t0:.1f}')\n")
        t0 = time.time()
        r = subprocess.run([sys.executable, "-c", guion], capture_output=True, text=True,
                           timeout=60)
        self.assertIn("cortado", r.stdout, r.stderr)
        self.assertLess(float(r.stdout.split()[-1]), 5.0, "el Ctrl+C espero al agente")
        self.assertLess(time.time() - t0, 30)
        self.assertTrue(_esperar(lambda: not procesos.vivo(self.pid_agente())),
                        "el agente siguio vivo tras el Ctrl+C")

    def test_matar_todos_corta_agentes_de_otros_hilos(self):
        """Modo dual: los agentes esperan en hilos que el Ctrl+C no alcanza."""
        fin = {}

        def lanzar():
            t0 = time.time()
            try:
                agentes._launch(self.argv, timeout=120)
            except Exception:
                pass
            fin["s"] = time.time() - t0
        h = threading.Thread(target=lanzar)
        h.start()
        pid = self.pid_agente()
        self.assertEqual(agentes.matar_todos(), 1)
        h.join(timeout=20)
        self.assertFalse(h.is_alive())
        self.assertLess(fin["s"], 15)
        self.assertTrue(_esperar(lambda: not procesos.vivo(pid)))
        self.assertEqual(agentes.matar_todos(), 0, "el registro quedo limpio")


class Guardian(Base):
    def test_si_soou_muere_de_golpe_el_guardian_mata_al_agente(self):
        guion = (f"import sys\nsys.path.insert(0, {str(RAIZ)!r})\n"
                 "from soou_core import agentes\n"
                 f"agentes._launch({self.argv!r}, timeout=120)\n")
        soou = subprocess.Popen([sys.executable, "-c", guion])
        try:
            pid = self.pid_agente()
            self.assertTrue(procesos.vivo(pid))
            soou.kill()                                 # como cerrar la terminal
            soou.wait()
            self.assertTrue(_esperar(lambda: not procesos.vivo(pid), 10),
                            "el agente quedo huerfano")
        finally:
            if soou.poll() is None:
                soou.kill()

    def test_el_guardian_sale_solo_cuando_el_agente_termina(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
        self.assertEqual(procesos.guardian(os.getpid(), p.pid, intervalo=0.1), "agente_termino")
        p.wait()

    def test_un_agente_normal_no_deja_guardianes(self):
        antes = threading.active_count()
        r = agentes._launch([sys.executable, "-c", "print('hola')"], timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("hola", r.stdout)
        self.assertEqual(threading.active_count(), antes)


class Bus(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = patch.object(sesiones, "_runs_dir", return_value=self.tmp / "runs")
        self.p.start()
        self.addCleanup(self.p.stop)

    def test_run_de_un_proceso_muerto_es_interrumpido_al_instante(self):
        muerto = subprocess.Popen([sys.executable, "-c", "pass"])
        muerto.wait()
        eventos.emitir("run-x", "run_inicio", tarea="t", pid=muerto.pid)
        eventos._abiertos.discard("run-x")
        r = eventos.resumen("run-x")
        self.assertEqual(r["estado"], "interrumpido")
        self.assertIn("termino sin cerrar", r["fase"])

    def test_run_de_un_proceso_vivo_sigue_corriendo(self):
        eventos.emitir("run-y", "run_inicio", tarea="t")
        eventos._abiertos.discard("run-y")
        self.assertEqual(eventos.leer("run-y")[0]["pid"], os.getpid())
        self.assertEqual(eventos.resumen("run-y")["estado"], "corriendo")


class AvisoAMedias(unittest.TestCase):
    def test_un_corte_dice_donde_quedaron_los_cambios(self):
        tmp = Path(tempfile.mkdtemp())
        wt = tmp / "wt"
        wt.mkdir()
        g = lambda *a: subprocess.run(["git", "-C", str(wt), *a], capture_output=True)
        g("init", "-q")
        (wt / "a.py").write_text("x = 1\n")
        with patch.object(sesiones, "_runs_dir", return_value=tmp / "runs"):
            eventos.emitir("run-20261204-000000-ab12", "run_inicio", tarea="t")
            eventos.emitir("run-20261204-000000-ab12", "worktree", rama="r", wt=str(wt), root="")
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    harness._avisar_a_medias()
            finally:
                eventos._abiertos.discard("run-20261204-000000-ab12")
        self.assertIn("cambios a medias", out.getvalue())
        self.assertIn("--discard", out.getvalue())


class IndiceBloqueado(unittest.TestCase):
    """soou.db es un cache derivado de los .md: un bloqueo (otro run lo esta
    reconstruyendo) no puede tumbar un run. En la prueba de confiabilidad, un
    run concurrente se cayo con `database is locked`."""

    def setUp(self):
        from soou_core import indice, rutas
        self.indice, self.rutas = indice, rutas
        self.tmp = Path(tempfile.mkdtemp())
        self.previos = {n: getattr(rutas, n) for n in ("WIKI", "DB_PATH")}
        rutas.WIKI, rutas.DB_PATH = self.tmp / "wiki", self.tmp / "soou.db"
        (rutas.WIKI / "code").mkdir(parents=True)
        for i in range(5):
            (rutas.WIKI / "code" / f"nota-{i}.md").write_text(
                f"---\ntype: concept\n---\n# Nota {i}\nTema {i} con [[nota-{(i + 1) % 5}]].\n",
                encoding="utf-8")

    def tearDown(self):
        for n, v in self.previos.items():
            setattr(self.rutas, n, v)

    def test_con_la_base_bloqueada_lee_del_disco_lo_mismo(self):
        import sqlite3
        con_cache = self.indice.build_index()
        dueno = sqlite3.connect(str(self.rutas.DB_PATH))
        dueno.execute("BEGIN EXCLUSIVE")          # otro proceso escribiendo
        try:
            with patch.object(self.indice, "ESPERA_DB", 0.1):
                sin_cache = self.indice.build_index()
        finally:
            dueno.rollback()
            dueno.close()
        clave = lambda ns: [(n["name"], n["_tokens"], n["_links"], n["meta"]) for n in ns]
        self.assertEqual(len(sin_cache), 5)
        self.assertEqual(clave(sin_cache), clave(con_cache))

    def test_otro_error_de_la_base_no_se_esconde(self):
        import sqlite3
        with patch.object(self.indice, "_db", side_effect=sqlite3.OperationalError("disk I/O error")):
            with self.assertRaises(sqlite3.OperationalError):
                self.indice.build_index()


if __name__ == "__main__":
    unittest.main()
