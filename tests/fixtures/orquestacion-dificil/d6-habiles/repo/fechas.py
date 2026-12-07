from datetime import date, timedelta


def dias_habiles(desde, hasta, feriados=()):
    """Dias habiles (lunes a viernes, sin feriados) entre desde y hasta, AMBOS
    INCLUIDOS. Un feriado que cae en fin de semana no descuenta nada extra. Si
    hasta es anterior a desde, cuenta el mismo rango y devuelve el valor negativo.
    feriados: fechas (date) en cualquier orden; puede traer repetidos."""
    total = (hasta - desde).days
    for i in range(total):
        d = desde + timedelta(days=i)
        if d.weekday() >= 5:
            total -= 1
    for f in feriados:
        if desde <= f <= hasta:
            total -= 1
    return total
