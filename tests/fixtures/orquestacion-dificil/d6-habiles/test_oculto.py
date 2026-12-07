import unittest
from datetime import date
from fechas import dias_habiles
D = date
class T(unittest.TestCase):
    def test_incluye_extremos(self):
        self.assertEqual(dias_habiles(D(2026, 1, 2), D(2026, 1, 5)), 2)
        self.assertEqual(dias_habiles(D(2026, 1, 5), D(2026, 1, 9)), 5)
        self.assertEqual(dias_habiles(D(2026, 1, 5), D(2026, 1, 5)), 1)
        self.assertEqual(dias_habiles(D(2026, 1, 3), D(2026, 1, 4)), 0)
    def test_feriados(self):
        self.assertEqual(dias_habiles(D(2026, 1, 5), D(2026, 1, 9), [D(2026, 1, 7)]), 4)
        self.assertEqual(dias_habiles(D(2026, 1, 5), D(2026, 1, 11), [D(2026, 1, 10)]), 5)
        self.assertEqual(dias_habiles(D(2026, 1, 5), D(2026, 1, 9), [D(2026, 1, 7), D(2026, 1, 7)]), 4)
        self.assertEqual(dias_habiles(D(2026, 1, 5), D(2026, 1, 9), [D(2025, 12, 25)]), 5)
    def test_invertido(self):
        self.assertEqual(dias_habiles(D(2026, 1, 9), D(2026, 1, 5)), -5)
        self.assertEqual(dias_habiles(D(2026, 1, 9), D(2026, 1, 5), [D(2026, 1, 7)]), -4)
    def test_mes_largo(self):
        self.assertEqual(dias_habiles(D(2026, 2, 1), D(2026, 2, 28)), 20)
