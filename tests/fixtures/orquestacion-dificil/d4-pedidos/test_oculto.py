import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pedidos import Pedido, TransicionInvalida
T0 = datetime(2026, 1, 1, 12)
class T(unittest.TestCase):
    def entregado(self):
        p = Pedido("100.00", T0)
        p.pagar(T0); p.enviar(T0 + timedelta(days=1)); p.entregar(T0 + timedelta(days=3))
        return p
    def test_cancelar_solo_antes_de_enviar(self):
        p = Pedido(10, T0); p.cancelar(T0); self.assertEqual(p.estado, "cancelado")
        p = Pedido(10, T0); p.pagar(T0); p.cancelar(T0); self.assertEqual(p.estado, "cancelado")
        for p in (self.entregado(),):
            with self.assertRaises(TransicionInvalida):
                p.cancelar(T0)
        p = Pedido(10, T0); p.pagar(T0); p.enviar(T0)
        with self.assertRaises(TransicionInvalida):
            p.cancelar(T0)
        p = Pedido(10, T0); p.cancelar(T0)
        with self.assertRaises(TransicionInvalida):
            p.cancelar(T0)
    def test_devolucion_y_reembolso(self):
        p = self.entregado()
        self.assertEqual(p.devolver("roto", T0 + timedelta(days=33)), Decimal("100.00"))
        self.assertEqual(p.estado, "devuelto")
        p = self.entregado()
        self.assertEqual(p.devolver("cambio de opinion", T0 + timedelta(days=4)), Decimal("90.00"))
    def test_plazo(self):
        p = self.entregado()
        with self.assertRaises(TransicionInvalida):
            p.devolver("roto", T0 + timedelta(days=33, seconds=1))
        self.assertEqual(p.estado, "entregado")
        p = Pedido(10, T0); p.pagar(T0)
        with self.assertRaises(TransicionInvalida):
            p.devolver("roto", T0)
    def test_historial(self):
        p = self.entregado()
        self.assertEqual([e for e, _ in p.historial], ["pagado", "enviado", "entregado"])
        self.assertEqual(p.historial[-1][1], T0 + timedelta(days=3))
