"""Benchmark de orquestacion: condiciones, control de presupuesto y circuito
completo con un agente falso (sin agentes reales ni cupo)."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from soou_core import bench_orquestacion as bo  # noqa: E402

CFG = {"routing": {"trivial": ["codex", "claude-code"], "contextual": ["codex", "claude-code"],
                   "complex": ["claude-code", "codex"],
                   "ambiguous/high-risk": ["claude-code", "codex"]},
       "models": {"claude-code": {"trivial": "sonnet", "ambiguous/high-risk": "opus"},
                  "codex": {"trivial": "mini", "ambiguous/high-risk": "sol"}},
       "reasoning": {"codex": {"trivial": "low", "ambiguous/high-risk": "high"}}}


class Condiciones(unittest.TestCase):
    def test_cada_condicion_solo_ve_sus_agentes(self):
        c = bo.condiciones(CFG)
        self.assertEqual([a["name"] for a in c["barato"]["agents"]], ["codex"])
        self.assertEqual([a["name"] for a in c["fuerte"]["agents"]], ["claude-code"])
        self.assertEqual(set(c["barato"]["models"]["codex"].values()), {"mini"})
        self.assertEqual(set(c["fuerte"]["models"]["claude-code"].values()), {"opus"})
        self.assertEqual(c["auto"]["routing"], CFG["routing"])

    def test_lo_demas_es_igual_en_las_tres(self):
        for cond in bo.condiciones(CFG).values():
            self.assertEqual(cond["revision_automatica"], [])
            self.assertEqual(cond["reparaciones"], 1)
            self.assertFalse(cond["brain_context"])


class Presupuesto(unittest.TestCase):
    def test_omite_los_runs_con_costo_que_pasarian_el_tope(self):
        tareas = json.loads((bo.FIXTURES / "tareas.json").read_text(encoding="utf-8"))["tareas"]

        def falso(t, nombre, cond, agente_falso=None, base=None, validadores=False):
            return {"tarea": t["id"], "dificultad": t["dificultad"], "condicion": nombre,
                    "resuelta": True, "costo_usd": 1.0 if nombre == "fuerte" else 0.0,
                    "tokens": 10, "duracion_s": 1, "nivel": "x", "agentes": [], "modelos": []}
        with patch.object(bo, "correr_una", side_effect=falso), \
                patch.object(bo.config, "load_config", return_value={**CFG, "verticals": {}}):
            inf = bo.evaluar(presupuesto=3.0, avisar=lambda *_: None)
        fuerte = [f for f in inf["filas"] if f["condicion"] == "fuerte"]
        corridas = [f for f in fuerte if "omitida" not in f]
        self.assertLessEqual(sum(f["costo_usd"] for f in corridas), 3.0)
        self.assertTrue(any("omitida" in f for f in fuerte))
        barato = [f for f in inf["filas"] if f["condicion"] == "barato"]
        self.assertEqual(len(barato), len(tareas), "lo que no informa costo no se omite")
        self.assertTrue(all("omitida" not in f for f in barato))


class Circuito(unittest.TestCase):
    def test_un_run_simulado_llega_al_test_oculto(self):
        """El agente falso no resuelve: la fila debe decir no resuelta, con su nivel."""
        t = json.loads((bo.FIXTURES / "tareas.json").read_text(encoding="utf-8"))["tareas"][0]
        cond = bo.condiciones(CFG)["barato"]
        falso = bo.rutas.CODE_DIR / "tests" / "fixtures" / "adversarial" / "agente.py"
        fila = bo.correr_una(t, "barato", cond, falso)
        self.assertFalse(fila["resuelta"])
        self.assertEqual(fila["condicion"], "barato")
        self.assertTrue(fila["nivel"])

    def test_la_salida_guardada_no_lleva_rutas_del_equipo(self):
        """Va a benchmarks/, que se publica: ni la carpeta temporal ni el usuario,
        tambien con un nombre de usuario con espacios."""
        home = Path(tempfile.gettempdir()) / "soou-orq-abc"
        texto = (f"workdir: {home}\\runs\\x model: m | C:\\Users\\Ana Maria\\AppData\\y "
                 "y C:/Users/Otra/z")
        limpio = bo._anonimo(texto, home)
        self.assertNotIn("Ana", limpio)
        self.assertNotIn("Maria", limpio)
        self.assertNotIn("Otra", limpio)
        self.assertNotIn(str(home), limpio)

    def test_con_validadores_soou_detecta_el_codigo_original_roto(self):
        """--validadores: d3 no trae tests y recibe los visibles; leidos del commit
        de partida como en un run, fallan con el codigo sin corregir."""
        from soou_core import validacion
        d = bo.CONJUNTOS["dificil"] / "d3-memo"
        repo = Path(tempfile.mkdtemp()) / "d3-memo"
        shutil.copytree(d / "repo", repo)
        bo.declarar_validadores(d, repo)
        g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True,
                                      text=True)
        g("init", "-q"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        g("add", "-A"); g("commit", "-qm", "base")
        base = g("rev-parse", "HEAD").stdout.strip()
        res = validacion._run_validators(str(repo), base, origen=base)
        self.assertIn(("tests", False), [(n, ok) for n, ok, _ in res])
        self.assertEqual(validacion._verificacion_de_validadores(res)[0], "fallo")

    def test_declarar_validadores_en_cada_tarea_dificil(self):
        from soou_core import validacion
        base = bo.CONJUNTOS["dificil"]
        for d in sorted(x for x in base.iterdir() if x.is_dir()):
            repo = Path(tempfile.mkdtemp()) / d.name
            shutil.copytree(d / "repo", repo)
            bo.declarar_validadores(d, repo)
            vals = validacion._detectar_validadores(repo)
            self.assertEqual([(n, validacion.clase_de(v)) for v in vals for n in v[:1]],
                             [("tests", "funcional")], d.name)
            self.assertTrue(list(repo.rglob("test_*.py")), d.name + ": sin tests visibles")
            oculto = (d / "test_oculto.py").read_text(encoding="utf-8")
            for v in (d / "visibles").glob("*.py") if (d / "visibles").is_dir() else ():
                self.assertNotEqual(v.read_text(encoding="utf-8"), oculto, d.name)

    def test_los_tests_ocultos_no_estan_en_el_repo_del_agente(self):
        for d in bo.FIXTURES.iterdir():
            if d.is_dir():
                self.assertFalse(list((d / "repo").glob("test_*")), d.name)
                self.assertTrue((d / "test_oculto.py").exists(), d.name)


if __name__ == "__main__":
    unittest.main()
