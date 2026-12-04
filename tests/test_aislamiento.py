"""Tres hallazgos de la primera prueba real del harness visible:

1. En un repo git que soou no conoce, el agente recibia notas de proyectos de
   trabajo. Ahora solo recibe notas generales, salvo que la tarea nombre el
   proyecto. Tu home (que no es repo) sigue abierto.
2. El planner partia una tarea trivial en 5 pasos (uno de solo leer, otro de
   solo correr tests) y planificaba con el modelo frontier.
3. Los tests sueltos en la raiz del repo no contaban como validadores."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from soou_core import config, contexto, contrato, ejecutor, harness, indice  # noqa: E402


def _nota(nombre, cuerpo, area="code", tipo="concept", **meta):
    return {"name": nombre, "area": area, "body": cuerpo, "path": Path(nombre + ".md"),
            "meta": {"type": tipo, **meta}}


def _notas():
    return [
        _nota("proj-faro", "Proyecto faro: lampara del puerto.", tipo="project",
              sources=["faro"]),
        _nota("faro-turnos-lampara", "Turnos de la lampara del faro, suma de horas del "
              "guardia. [[proj-faro]]"),
        _nota("faro-deploy-lampara", "Deploy de la lampara: suma de horas y tests."),
        _nota("cliente-lampara-horas", "Horas de lampara facturables por cliente, suma.",
              area="work"),
        _nota("convencion-tests-python", "Convencion: tests con unittest, funcion por "
              "archivo, suma y resta como ejemplo de tests minimos.", area="personal"),
        _nota("receta-pan", "Pan con masa madre: harina, agua, sal.", area="personal"),
    ]


class AislamientoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "calculadora"
        (self.repo / ".git").mkdir(parents=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.notas = _notas()
        p = patch.object(config, "load_config", return_value={})
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _nombres(self, tarea, cwd):
        paq = contexto.armar_paquete(tarea, self.notas, cwd=str(cwd))
        return paq, [p.nombre for p in paq.piezas]

    def test_repo_desconocido_solo_recibe_notas_generales(self):
        paq, nombres = self._nombres(
            "agrega una funcion resta y tests de suma y resta en unittest", self.repo)
        self.assertTrue(paq.estricto)
        for ajena in ("proj-faro", "faro-turnos-lampara", "faro-deploy-lampara",
                      "cliente-lampara-horas"):
            self.assertNotIn(ajena, nombres)
        self.assertIn("convencion-tests-python", nombres)
        self.assertTrue(any("repo no es un proyecto registrado" in m for _, m in paq.excluidas),
                        "la exclusion queda registrada con su motivo (el recibo la muestra)")

    def test_la_familia_y_el_area_work_cuentan_aunque_no_enlacen(self):
        _, nombres = self._nombres("deploy de la lampara con suma de horas", self.repo)
        self.assertNotIn("faro-deploy-lampara", nombres)     # familia de proj-faro
        self.assertNotIn("cliente-lampara-horas", nombres)   # area work

    def test_si_la_tarea_nombra_el_proyecto_sus_notas_entran(self):
        _, nombres = self._nombres("en faro, turnos de la lampara y suma de horas", self.repo)
        self.assertIn("faro-turnos-lampara", nombres)

    def test_una_coincidencia_suelta_no_alcanza_en_repo_desconocido(self):
        _, nombres = self._nombres("agrega sal al archivo de config", self.repo)
        self.assertNotIn("receta-pan", nombres)

    def test_fuera_de_un_repo_el_contexto_sigue_abierto(self):
        paq, nombres = self._nombres("turnos de la lampara y suma de horas", self.home)
        self.assertFalse(paq.estricto)
        self.assertIn("faro-turnos-lampara", nombres)

    def test_en_el_repo_del_proyecto_sus_notas_entran(self):
        repo = self.tmp / "faro"
        (repo / ".git").mkdir(parents=True)
        paq, nombres = self._nombres("turnos de la lampara y suma de horas", repo)
        self.assertFalse(paq.estricto)
        self.assertIn("faro-turnos-lampara", nombres)


class PlannerTests(unittest.TestCase):
    PASOS_REALES = [
        "Leer calc.py para revisar la función suma existente y el estilo del archivo",
        "Agregar a calc.py la función resta(a, b) que devuelva a - b",
        "Crear test_calc.py con una clase unittest.TestCase que importe suma y resta",
        "Escribir casos de prueba para suma y resta con números positivos, negativos y cero",
        "Ejecutar python -m unittest test_calc.py y verificar que todas las pruebas pasen",
    ]

    def test_quita_los_pasos_de_solo_leer_o_verificar(self):
        self.assertEqual(harness.planner._solo_pasos_que_cambian(self.PASOS_REALES),
                         self.PASOS_REALES[1:4])

    def test_conserva_un_paso_que_lee_y_tambien_cambia(self):
        paso = "Revisar el modulo de pagos y corregir el redondeo"
        self.assertEqual(harness.planner._solo_pasos_que_cambian([paso]), [paso])

    def test_el_prompt_permite_un_solo_paso_y_prohibe_leer_y_verificar(self):
        p = harness.planner.PROMPT_PLAN.format(tarea="x")
        self.assertIn("UN solo paso", p)
        self.assertIn("solo leer", p)
        self.assertIn("validadores", p)

    def test_el_plan_usa_su_modelo_no_el_frontier(self):
        cfg = {"models": {"claude-code": {"contextual": "sonnet", "complex": "opus"}},
               "reasoning": {}}
        visto = {}

        class Lector:
            name, can_write, restriccion_lectura = "claude-code", False, "texto"

            def run(self, prompt, model=None, **k):
                visto["modelo"] = model
                return {"ok": True, "output": '["Agregar resta a calc.py"]'}

        with patch.object(config, "load_config", return_value=cfg), \
                patch.object(config, "_budget_reserve", return_value=True):
            ejecutor.intentar(Lector(), contrato.TaskRequest(
                tarea="t", modo="leer", nivel="complex", operacion="plan"))
            self.assertEqual(visto["modelo"], "sonnet")
            ejecutor.intentar(Lector(), contrato.TaskRequest(tarea="t", modo="leer",
                                                             nivel="complex"))
            self.assertEqual(visto["modelo"], "opus")


class ValidadoresTests(unittest.TestCase):
    def test_tests_en_la_raiz_cuentan(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "calc.py").write_text("def suma(a, b):\n    return a + b\n")
            (Path(tmp) / "test_calc.py").write_text("import unittest\n")
            with patch.dict("sys.modules", {"pytest": None}):
                v = {n: argv for n, argv, _ in harness.validacion._detectar_validadores(tmp)}
        self.assertIn("unittest", v)
        self.assertEqual(v["unittest"][v["unittest"].index("-s") + 1], ".")


if __name__ == "__main__":
    unittest.main()
