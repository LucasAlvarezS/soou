from decimal import Decimal


def descuento_por_cantidad(cantidad):
    """Fraccion de descuento segun la cantidad de unidades de una linea."""
    if cantidad >= 10:
        return Decimal("0.2")
    if cantidad > 3:
        return Decimal("0.1")
    return Decimal("0")
