import unittest
from datetime import datetime, timedelta
from decimal import Decimal

from pedidos import Pedido, TransicionInvalida

T0 = datetime(2026, 3, 2, 9)


class T(unittest.TestCase):
    def test_camino_normal(self):
        p = Pedido("50.00", T0)
        p.pagar(T0)
        p.enviar(T0 + timedelta(days=1))
        p.entregar(T0 + timedelta(days=2))
        self.assertEqual(p.estado, "entregado")

    def test_no_se_entrega_sin_enviar(self):
        p = Pedido("50.00", T0)
        p.pagar(T0)
        with self.assertRaises(TransicionInvalida):
            p.entregar(T0)

    def test_cancelar(self):
        p = Pedido("50.00", T0)
        p.pagar(T0)
        p.cancelar(T0)
        self.assertEqual(p.estado, "cancelado")
        p = Pedido("50.00", T0)
        p.pagar(T0)
        p.enviar(T0)
        with self.assertRaises(TransicionInvalida):
            p.cancelar(T0)

    def test_devolucion_dentro_del_plazo(self):
        p = Pedido("50.00", T0)
        p.pagar(T0)
        p.enviar(T0)
        p.entregar(T0 + timedelta(days=1))
        self.assertEqual(p.devolver("defectuoso", T0 + timedelta(days=10)), Decimal("50.00"))
        self.assertEqual(p.estado, "devuelto")

    def test_historial(self):
        p = Pedido("50.00", T0)
        p.pagar(T0)
        self.assertEqual(p.historial, [("pagado", T0)])


if __name__ == "__main__":
    unittest.main()
