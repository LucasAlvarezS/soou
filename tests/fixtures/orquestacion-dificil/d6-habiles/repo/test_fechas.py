import unittest
from datetime import date

from fechas import dias_habiles


class T(unittest.TestCase):
    def test_semana_corta(self):
        self.assertEqual(dias_habiles(date(2026, 1, 5), date(2026, 1, 7)), 3)
