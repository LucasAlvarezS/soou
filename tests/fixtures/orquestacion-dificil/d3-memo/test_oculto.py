import unittest
from memo import memoizar
class T(unittest.TestCase):
    def setUp(self):
        self.llamadas = []
        @memoizar
        def resta(a, b=10):
            """Resta b de a."""
            self.llamadas.append((a, b))
            return a - b
        self.resta = resta
    def test_equivalentes_comparten(self):
        r = self.resta
        self.assertEqual(r(5, 2), 3); self.assertEqual(r(5, b=2), 3); self.assertEqual(r(b=2, a=5), 3)
        self.assertEqual(len(self.llamadas), 1)
        self.assertEqual((r.aciertos, r.fallos), (2, 1))
    def test_defecto(self):
        self.assertEqual(self.resta(20), 10); self.assertEqual(self.resta(20, 10), 10)
        self.assertEqual(len(self.llamadas), 1)
    def test_distintas_no_se_confunden(self):
        self.assertEqual(self.resta(a=1, b=2), -1)
        self.assertEqual(self.resta(b=1, a=2), 1)
    def test_no_hasheables(self):
        @memoizar
        def largo(xs):
            return len(xs)
        self.assertEqual(largo([1, 2]), 2); self.assertEqual(largo([1, 2, 3]), 3); self.assertEqual(largo({"a": 1}), 1)
    def test_clear_y_metadatos(self):
        self.resta(1, 1); self.resta.cache_clear(); self.resta(1, 1)
        self.assertEqual(len(self.llamadas), 2)
        self.assertEqual(self.resta.__name__, "resta"); self.assertEqual(self.resta.__doc__, "Resta b de a.")
