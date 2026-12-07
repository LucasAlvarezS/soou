import unittest
from cache import LRU
class T(unittest.TestCase):
    def test_descarta_el_menos_usado(self):
        c = LRU(2)
        c.put("a", 1); c.put("b", 2)
        self.assertEqual(c.get("a"), 1)
        c.put("c", 3)
        self.assertIsNone(c.get("b"))
        self.assertEqual(c.get("a"), 1)
        self.assertEqual(c.get("c"), 3)
    def test_actualizar_no_duplica(self):
        c = LRU(2)
        c.put("a", 1); c.put("a", 9); c.put("b", 2); c.put("c", 3)
        self.assertIsNone(c.get("a"))
        self.assertEqual(c.get("b", "x"), 2)
        self.assertEqual(c.get("zz", "x"), "x")
    def test_capacidad_invalida(self):
        with self.assertRaises(ValueError):
            LRU(0)
