"""Bucle de reparacion: si los validadores fallan, el agente que hizo el cambio
recibe la salida y lo corrige en el mismo worktree, hasta que pasen o se agoten
las vueltas. Antes un fallo solo se reportaba y la rama quedaba rota.

Repo git real y validadores reales (unittest); los agentes son falsos. Nada sale
de la carpeta temporal."""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from soou_core import agentes, config, eventos, harness, indice, registro, rutas, sesiones  # noqa: E402

TEST_OK = ("import unittest\nfrom calc import resta\n\n"
           "class T(unittest.TestCase):\n"
           "    def test_resta(self):\n        self.assertEqual(resta(5, 3), 2)\n")
CON_BUG = "def resta(a, b):\n    return a + b\n"
BIEN = "def resta(a, b):\n    return a - b\n"


class _Agente:
    """Escribe calc.py con un bug; si el prompt trae el fallo de unittest, lo corrige."""
    name, can_write, restriccion_lectura = "claude-code", True, "aprobacion_cli"

    def __init__(self, corrige=True):
        self.corrige, self.prompts = corrige, []

    def available(self):
        return True

    def run(self, prompt, cwd=None, **k):
        self.prompts.append(prompt)
        if "FALLARON" in prompt:
            if self.corrige:
                (Path(cwd) / "calc.py").write_text(BIEN, encoding="utf-8")
                return {"ok": True, "output": "Corregi resta: usaba + en vez de -."}
            return {"ok": True, "output": "El fallo no tiene relacion con el cambio."}
        (Path(cwd) / "calc.py").write_text(CON_BUG, encoding="utf-8")
        (Path(cwd) / "test_calc.py").write_text(TEST_OK, encoding="utf-8")
        return {"ok": True, "output": "Agregue resta y su test."}


class ReparacionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        repo = self.tmp / "repo"
        repo.mkdir()
        g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, check=True)
        g("init", "-q")
        g("config", "user.email", "t@t")
        g("config", "user.name", "t")
        (repo / "README.md").write_text("calc\n", encoding="utf-8")
        g("add", "-A")
        g("commit", "-q", "-m", "base")
        self.repo = repo
        self.pila = contextlib.ExitStack()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(self.pila.close)
        self.pila.enter_context(patch.object(sesiones, "_runs_dir", return_value=self.tmp / "runs"))
        previo = rutas.ROOT
        rutas.ROOT = self.tmp
        self.addCleanup(setattr, rutas, "ROOT", previo)
        eventos._abiertos.clear()

    def _correr(self, agente, reparaciones=2):
        cfg = {"caps": {}, "verticals": {}, "routing": {}, "models": {}, "reasoning": {},
               "agents": [], "reparaciones": reparaciones}
        with patch.object(config, "load_config", return_value=cfg), \
                patch.object(config, "_budget_reserve", return_value=True), \
                patch.object(registro, "build_adapters", return_value=[agente]), \
                patch.object(indice, "rank_notes", return_value=([], "tfidf")), \
                patch.object(harness.router, "classify_task", return_value=("T1", "r", "s")), \
                patch.object(harness, "_brain_context", return_value=""), \
                contextlib.redirect_stdout(io.StringIO()):
            wt, branch, _ = harness.espacio._make_worktree(str(self.repo))
            harness._run_plan_execute("agrega resta con su test", ["Agregar resta y su test"],
                                      [], cfg, 0, wt=(str(self.repo), wt, branch),
                                      run_id="run-rep-0001")
        return Path(wt), eventos.resumen("run-rep-0001")

    def test_un_fallo_se_corrige_y_queda_verificacion_funcional(self):
        agente = _Agente()
        wt, s = self._correr(agente)
        self.assertEqual(s["validacion"]["veredicto"], "funcional")
        self.assertEqual(s["validacion"]["reparacion"], 1)
        self.assertEqual([r["ok"] for r in s["reparaciones"]], [True])
        self.assertEqual((wt / "calc.py").read_text(encoding="utf-8"), BIEN)
        # la reparacion le llego con la salida real del validador
        self.assertIn("unittest", agente.prompts[1])
        self.assertIn("AssertionError", agente.prompts[1])
        self.assertIn("No borres, saltes", agente.prompts[1])
        log = subprocess.run(["git", "-C", str(wt), "log", "--format=%s"],
                             capture_output=True, text=True, encoding="utf-8").stdout
        self.assertIn("soou reparación 1", log)

    def test_si_el_agente_no_cambia_nada_el_bucle_termina(self):
        agente = _Agente(corrige=False)
        _, s = self._correr(agente)
        self.assertEqual(s["validacion"]["veredicto"], "fallo")
        self.assertEqual(len(agente.prompts), 2, "una sola vuelta: sin cambios, no reintenta")
        self.assertEqual([r["ok"] for r in s["reparaciones"]], [False])

    def test_con_reparaciones_en_cero_no_repara(self):
        agente = _Agente()
        _, s = self._correr(agente, reparaciones=0)
        self.assertEqual(s["validacion"]["veredicto"], "fallo")
        self.assertEqual(len(agente.prompts), 1)
        self.assertEqual(s["reparaciones"], [])

    def test_el_tope_de_vueltas_se_respeta(self):
        class Terco(_Agente):
            def run(self, prompt, cwd=None, **k):
                if "FALLARON" in prompt:          # cambia algo, pero sigue mal
                    self.prompts.append(prompt)
                    (Path(cwd) / "calc.py").write_text(
                        CON_BUG + f"# intento {len(self.prompts)}\n", encoding="utf-8")
                    return {"ok": True, "output": "Probe otra cosa."}
                return super().run(prompt, cwd=cwd, **k)
        agente = Terco()
        _, s = self._correr(agente, reparaciones=2)
        self.assertEqual(len(s["reparaciones"]), 2)
        self.assertEqual(s["validacion"]["veredicto"], "fallo")
        self.assertEqual(len(agente.prompts), 3)


class ClaudePuedeCorrerTestsTests(unittest.TestCase):
    def _argv(self, escritura):
        r = subprocess.CompletedProcess([], 0, '{"result": "ok"}', "")
        with patch.object(agentes, "_launch", return_value=r) as lanzar:
            agentes.ClaudeAdapter().run("x", allow_write=escritura)
        return lanzar.call_args[0][0]

    def test_en_escritura_puede_correr_tests_y_nada_mas(self):
        argv = self._argv(True)
        self.assertIn("Bash(python -m unittest:*)", argv)
        self.assertFalse([a for a in argv if a == "Bash" or a.startswith("Bash(git")
                          or a.startswith("Bash(rm") or a.startswith("Bash(pip")])

    def test_en_lectura_no(self):
        argv = self._argv(False)
        self.assertFalse([a for a in argv if a.startswith("Bash(")])
        self.assertIn("Bash", argv[argv.index("--disallowedTools"):])


if __name__ == "__main__":
    unittest.main()
