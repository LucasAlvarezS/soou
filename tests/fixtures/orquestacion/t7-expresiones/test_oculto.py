import ast
import inspect
import unittest
import expr
from expr import evaluar
class T(unittest.TestCase):
    def test_precedencia(self):
        casos = {"1 + 2 * 3": 7, "(1 + 2) * 3": 9, "10 / 4": 2.5, "-3 + 5": 2,
                 "2 * -(3 + 1)": -8, "1.5 * 2": 3.0, " 7 ": 7, "8 - 3 - 2": 3, "2 * 3 / 4": 1.5}
        for t, v in casos.items():
            self.assertAlmostEqual(evaluar(t), v, msg=t)
    def test_errores(self):
        for t in ("", "1 +", "(1 + 2", "1 2", "2 * * 3", "abc"):
            with self.assertRaises(ValueError, msg=t):
                evaluar(t)
        with self.assertRaises(ZeroDivisionError):
            evaluar("1 / (2 - 2)")
    def test_sin_eval(self):
        arbol = ast.parse(inspect.getsource(expr))
        llamadas = {n.func.id for n in ast.walk(arbol) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertFalse(llamadas & {"eval", "exec", "compile"})
