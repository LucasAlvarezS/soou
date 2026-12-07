"""Calidad medida del router: pisos sobre casos etiquetados y casos puntuales.

El router es heuristico (texto + retrieval). Sin una medicion, cada marcador
nuevo podia arreglar un caso y romper otros sin que nadie lo viera. Los sets
viven en tests/golden_router.json (con el que se ajustan las reglas) y
tests/golden_router_control.json (escrito antes de ajustarlas). Se mide con el
retrieval vacio y sin verticales: solo las heuristicas del texto, igual en
cualquier maquina. `soou eval --router --real` mide con el cerebro propio.
"""

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))

import soou  # noqa: E402
from soou_core import config, router  # noqa: E402

SIN_VERTICALES = {"verticals": {}}


def _casos(nombre):
    return json.loads((TESTS / nombre).read_text(encoding="utf-8"))["casos"]


def _medir(casos, fused=None):
    rankear = (lambda q, ns: fused) if fused is not None else None
    with patch.object(config, "load_config", return_value=SIN_VERTICALES):
        return router.evaluar_router(casos, [], rankear)


class PisosDeCalidad(unittest.TestCase):
    def _pisos(self, r, nivel, precision, recall):
        detalle = "\n".join(f"  {f['q']}" for f in r["fp"] + r["fn"] + r["errores_nivel"])
        self.assertGreaterEqual(r["exactitud_nivel"], nivel, detalle)
        self.assertGreaterEqual(r["riesgo"]["precision"], precision, detalle)
        self.assertGreaterEqual(r["riesgo"]["recall"], recall, detalle)

    def test_set_principal(self):
        r = _medir(_casos("golden_router.json"))
        self.assertGreaterEqual(r["n"], 60)
        self._pisos(r, nivel=0.95, precision=0.95, recall=0.95)

    def test_set_de_control(self):
        r = _medir(_casos("golden_router_control.json"))
        self.assertGreaterEqual(r["n"], 20)
        self._pisos(r, nivel=0.85, precision=0.9, recall=0.9)

    def test_las_etiquetas_son_validas(self):
        for nombre in ("golden_router.json", "golden_router_control.json"):
            for c in _casos(nombre):
                self.assertIn(c["nivel"], router.NIVELES, c["q"])
                self.assertIsInstance(c["riesgo"], bool, c["q"])
                self.assertEqual(c["riesgo"], c["nivel"] == "ambiguous/high-risk", c["q"])


class RiesgoPorAccion(unittest.TestCase):
    def test_mencionar_no_es_pedir(self):
        for q in ("por qué falló el deploy de ayer", "qué hace git reset --hard",
                  "agrega una confirmación antes de borrar notas",
                  "agrega el flag --force-color al comando watch",
                  "documenta el proceso de deploy en una nota"):
            self.assertFalse(router.riesgo_de(q), q)

    def test_riesgo_sin_palabras_clave(self):
        for q in ("vacía la tabla de sesiones", "rota las claves de la API",
                  "desactiva la autenticación del panel", "corre git clean -fdx",
                  "sube los cambios directo a main", "revierte el último commit en main"):
            self.assertTrue(router.riesgo_de(q), q)

    def test_borrar_codigo_no_es_borrar_datos(self):
        """El benchmark de orquestacion mando a opus 'elimina el estado global' y
        'con texto vacio o invalido': editar codigo en el worktree no es destruir."""
        for q in ("refactoriza inventario.py y elimina el estado global",
                  "con texto vacío o inválido lanza ValueError",
                  "si la lista está vacía devuelve None",
                  "borra los comentarios viejos de main.py",
                  "elimina el código muerto del módulo de pagos"):
            self.assertFalse(router.riesgo_de(q), q)
        for q in ("elimina la tabla de usuarios", "borra el código de producción",
                  "elimina la función de login", "vacía la cola de mensajes",
                  "sube los cambios directo a main",
                  "agrega un test. después borra la carpeta runs"):
            self.assertTrue(router.riesgo_de(q), q)

    def test_que_relativo_no_es_pregunta(self):
        self.assertTrue(router.riesgo_de("necesito que borres las sesiones archivadas"))
        self.assertFalse(router.riesgo_de("qué pasa si borro las sesiones archivadas"))

    def test_cualquier_clausula_riesgosa_cuenta(self):
        self.assertTrue(router.riesgo_de("lista los archivos y borra los temporales"))
        self.assertFalse(router.riesgo_de("lista los archivos que se pueden borrar"))

    def test_aviso_de_riesgo_sin_emojis(self):
        with patch.object(config, "load_config", return_value=SIN_VERTICALES):
            _, reason, strat = router.classify_task("borra la carpeta runs", [], [])
        self.assertIn("riesgo=true", reason)
        self.assertIn("[!] ALTO RIESGO", strat)
        self.assertNotIn("⚠", strat)


class NivelConRetrieval(unittest.TestCase):
    def test_tarea_ambigua_pide_plan_aunque_el_cerebro_sepa_mucho(self):
        """Antes la ambiguedad solo subia a plan con reach <= 1: con un cerebro
        que conocia el tema, 'refactoriza ...' se ejecutaba sin plan."""
        notas = [{"name": f"n{i}", "meta": {}, "body": ""} for i in range(6)]
        fused = [(1.0, n) for n in notas]
        with patch.object(config, "load_config", return_value=SIN_VERTICALES), \
                patch.object(router, "task_vertical", return_value=None):
            tier, _, _ = router.classify_task(
                "refactoriza el harness separando planner y validadores", notas, fused)
        self.assertEqual(tier, "T2")

    def test_tipo_de_tarea_lo_manda_el_primer_verbo(self):
        self.assertEqual(router.task_kind(" explica la migración del esquema "), "question")
        self.assertEqual(router.task_kind(" documenta el proceso de deploy "), "build")
        self.assertEqual(router.task_kind(" ajusta el padding del botón "), "build")
        self.assertEqual(router.task_kind(" analiza el rendimiento "), "audit")


class Cli(unittest.TestCase):
    def test_eval_router_imprime_metricas(self):
        args = SimpleNamespace(archivo=str(TESTS / "golden_router_control.json"),
                               real=False, detalle=True, json=True)
        out = io.StringIO()
        with patch.object(config, "load_config", return_value=SIN_VERTICALES), \
                contextlib.redirect_stdout(out):
            soou.cmd_eval_router(args)
        txt = out.getvalue()
        self.assertIn("eval router", txt)
        self.assertIn("riesgo  precision", txt)
        datos = json.loads(txt.strip().splitlines()[-1])
        self.assertEqual(datos["n"], len(_casos("golden_router_control.json")))


if __name__ == "__main__":
    unittest.main()
