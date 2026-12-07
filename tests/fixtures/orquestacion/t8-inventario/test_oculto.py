import unittest
import inventario
from inventario import Inventario
class T(unittest.TestCase):
    def test_basico(self):
        i = Inventario()
        i.agregar("tuerca", 5); i.quitar("tuerca", 2)
        self.assertEqual(i.stock("tuerca"), 3)
        self.assertEqual(i.stock("nada"), 0)
    def test_errores(self):
        i = Inventario()
        i.agregar("x", 1)
        with self.assertRaises(ValueError):
            i.quitar("x", 5)
        self.assertEqual(i.stock("x"), 1)
        for mala in (0, -3):
            with self.assertRaises(ValueError):
                i.agregar("x", mala)
    def test_instancias_independientes(self):
        a, b = Inventario(), Inventario()
        a.agregar("x", 2)
        self.assertEqual(b.stock("x"), 0)
    def test_sin_estado_global(self):
        self.assertFalse(hasattr(inventario, "STOCK"))
