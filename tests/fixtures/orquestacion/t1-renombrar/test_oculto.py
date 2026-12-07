import unittest
import calc
class T(unittest.TestCase):
    def test_sumar(self):
        self.assertEqual(calc.sumar(2, 3), 5)
    def test_ya_no_suma(self):
        self.assertFalse(hasattr(calc, "suma"))
