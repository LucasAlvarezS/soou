"""API de lectura sobre db: una lista de dicts {"id": int, "creado": str ISO, ...}."""


def listar(db, pagina=1, limite=20):
    filas = sorted(db, key=lambda f: f["creado"])
    inicio = (pagina - 1) * limite
    return filas[inicio:inicio + limite]
