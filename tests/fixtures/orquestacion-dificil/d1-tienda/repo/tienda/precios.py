from decimal import Decimal, ROUND_HALF_UP

IVA = Decimal("0.19")


def centavos(x):
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
