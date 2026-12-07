import unittest
from decimal import Decimal
from tienda.carrito import Carrito
class T(unittest.TestCase):
    def total(self, *lineas):
        c = Carrito()
        for sku, precio, cant in lineas:
            c.agregar(sku, precio, cant)
        return c.total()
    def test_tres_unidades_tienen_descuento(self):
        self.assertEqual(self.total(("a", "9.99", 3)), Decimal("32.10"))
    def test_diez_unidades(self):
        self.assertEqual(self.total(("a", "1.25", 10)), Decimal("11.90"))
    def test_redondeo_una_sola_vez(self):
        self.assertEqual(self.total(("a", "0.01", 1), ("b", "0.01", 1), ("c", "0.01", 1)), Decimal("0.04"))
    def test_sin_descuento_sigue_igual(self):
        self.assertEqual(self.total(("a", "10.00", 2)), Decimal("23.80"))
    def test_mezcla(self):
        self.assertEqual(self.total(("a", "9.99", 3), ("b", "4.50", 1), ("c", "2.00", 12)), Decimal("60.30"))
