import unittest
from decimal import Decimal

from tienda.carrito import Carrito


class T(unittest.TestCase):
    def test_sin_descuento(self):
        c = Carrito()
        c.agregar("a", "10.00", 2)
        self.assertEqual(c.total(), Decimal("23.80"))
