from decimal import Decimal

from tienda.descuentos import descuento_por_cantidad
from tienda.precios import IVA, centavos


class Carrito:
    def __init__(self):
        self.lineas = []

    def agregar(self, sku, precio, cantidad=1):
        self.lineas.append((sku, Decimal(str(precio)), int(cantidad)))

    def total(self):
        total = Decimal("0")
        for _sku, precio, cantidad in self.lineas:
            linea = centavos(precio * cantidad * (1 + IVA))
            linea -= centavos(linea * descuento_por_cantidad(cantidad))
            total += linea
        return centavos(total)
