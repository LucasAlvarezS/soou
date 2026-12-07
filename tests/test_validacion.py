"""Veredicto de los validadores: que se aprobo, que no se ejecuto y si hubo
verificacion funcional.

Lo que NO debe pasar: que un validador que no se pudo correr cuente como
aprobado, ni que revisar el diff se presente como prueba de que la tarea
funciona."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from soou_core import harness  # noqa: E402


class VeredictoTests(unittest.TestCase):
    def test_solo_el_diff_no_es_verificacion_funcional(self):
        veredicto, texto = harness.validacion._verificacion_de_validadores(
            [("git diff", True, "1 file changed"), ("py compile", True, "ok")])
        self.assertEqual(veredicto, "sin_verificacion_funcional")
        self.assertIn("aprobadas: git diff, py compile", texto)
        self.assertTrue(texto.startswith("parcial"))

    def test_una_prueba_aprobada_si_lo_es(self):
        veredicto, texto = harness.validacion._verificacion_de_validadores(
            [("git diff", True, ""), ("unittest", True, "OK")])
        self.assertEqual(veredicto, "funcional")
        self.assertTrue(texto.startswith("si"))

    def test_no_ejecutado_no_es_aprobado(self):
        veredicto, texto = harness.validacion._verificacion_de_validadores(
            [("git diff", True, ""), ("npm test", None, "no ejecutado: sin node_modules")])
        self.assertEqual(veredicto, "sin_verificacion_funcional",
                         "npm test no corrio: no puede contar como prueba aprobada")
        self.assertIn("no ejecutadas: npm test", texto)

    def test_un_fallo_manda(self):
        veredicto, texto = harness.validacion._verificacion_de_validadores(
            [("pytest", True, ""), ("npm lint", False, "2 errores")])
        self.assertEqual(veredicto, "fallo")
        self.assertIn("npm lint", texto)

    def test_sin_validadores(self):
        veredicto, texto = harness.validacion._verificacion_de_validadores([])
        self.assertEqual(veredicto, "sin_verificacion_funcional")
        self.assertTrue(texto.startswith("no"))

    def test_clases(self):
        for nombre, clase in [("git diff", "basica"), ("py compile", "basica"),
                              ("npm lint", "estatica"), ("npm typecheck", "estatica"),
                              ("npm test", "funcional"), ("pytest", "funcional"),
                              ("unittest", "funcional"), ("cargo test", "funcional"),
                              ("make check", "estatica"), ("ruff .", "estatica")]:
            self.assertEqual(harness.validacion._clase_validador(nombre), clase, nombre)

    def test_check_no_es_prueba(self):
        """Antes la clase salia del nombre con una regex: todo lo que dijera
        'check' o 'test' era funcional y sellaba la nota como tests_passed."""
        v = harness.validacion
        for cmd in ("ruff check .", "make check", "npm run check", "mypy --check-untyped-defs",
                    "black --check .", "prettier --check .", "cargo check",
                    "tests/lint.sh", "pytest --collect-only", "./run_tests.sh"):
            self.assertEqual(v.clase_de_comando(cmd), "estatica", cmd)
        for cmd in ("pytest", "python -m pytest -q", "py -m unittest discover", "npm test",
                    "npm run test", "cargo test --quiet", "go test ./...", "npx vitest run"):
            self.assertEqual(v.clase_de_comando(cmd), "funcional", cmd)

    def test_un_estatico_aprobado_no_es_verificacion_funcional(self):
        v = harness.validacion
        veredicto, _ = v._verificacion_de_validadores(
            [v._con_clase(("ruff check .", True, "ok"), "estatica"),
             v._con_clase(("git diff", True, "1 file"), "basica")])
        self.assertEqual(veredicto, "sin_verificacion_funcional")
        self.assertEqual(harness.vigencia.de_veredicto(veredicto), "afirmado_por_agente")

    def test_un_nombre_desconocido_sin_clase_es_estatico(self):
        veredicto, _ = harness.validacion._verificacion_de_validadores(
            [("integration-check", True, "ok")])
        self.assertEqual(veredicto, "sin_verificacion_funcional")

    def test_soou_json_declara_el_tipo(self):
        v = harness.validacion
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".soou.json").write_text(json.dumps({"validators": [
                "ruff check .",
                "pytest",
                {"command": "./e2e.sh", "kind": "functional", "name": "e2e"},
                {"command": "make check", "kind": "static"},
                {"command": "x", "kind": "rapido"},
                {"kind": "functional"}]}), encoding="utf-8")
            vals = v._detectar_validadores(tmp)
        por_nombre = {n: (argv, motivo, v.clase_de(x)) for x in vals for n, argv, motivo in [x]}
        self.assertEqual(por_nombre["ruff check ."][2], "estatica")
        self.assertEqual(por_nombre["pytest"][2], "funcional")
        self.assertEqual(por_nombre["e2e"][0], ["./e2e.sh"])
        self.assertEqual(por_nombre["e2e"][2], "funcional")
        self.assertEqual(por_nombre["make check"][2], "estatica")
        self.assertIsNone(por_nombre["x"][0], "un kind desconocido no se adivina")
        self.assertIn("kind desconocido", por_nombre["x"][1])
        self.assertIsNone(por_nombre[".soou.json validators[5]"][0])

    def test_de_punta_a_punta_la_clase_declarada_decide_el_veredicto(self):
        """Validadores reales: un lint que pasa no basta; un script propio
        declarado functional, si."""
        v = harness.validacion
        py = sys.executable.replace("\\", "/")
        for decl, esperado in (
                ([{"command": f'"{py}" -c "print(1)"', "kind": "static", "name": "lint"}],
                 "sin_verificacion_funcional"),
                ([{"command": f'"{py}" -c "print(1)"', "kind": "functional", "name": "e2e"}],
                 "funcional")):
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / ".soou.json").write_text(json.dumps({"validators": decl}),
                                                      encoding="utf-8")
                resultados = v._run_validators(tmp)
                nombres = [n for n, _, _ in resultados]
                veredicto, _ = v._verificacion_de_validadores(resultados)
            self.assertIn(decl[0]["name"], nombres)
            self.assertEqual(veredicto, esperado, decl)

    def test_un_validador_que_no_se_puede_correr_queda_en_none(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(harness.validacion, "_detectar_validadores",
                             return_value=[("npm test", None, "npm no esta en el PATH")]):
            checks = {n: ok for n, ok, _ in harness.validacion._run_validators(tmp)}
        self.assertIsNone(checks["npm test"])


if __name__ == "__main__":
    unittest.main()
