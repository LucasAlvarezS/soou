"""Lector de configuracion tipo INI: secciones, claves = valores, comentarios con #."""


def cargar(texto):
    """Devuelve {seccion: {clave: valor}}; los valores son str sin espacios en los bordes."""
    out, actual = {}, None
    for n, linea in enumerate(texto.splitlines(), 1):
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        if linea.startswith("[") and linea.endswith("]"):
            actual = linea[1:-1].strip()
            out.setdefault(actual, {})
            continue
        if "=" not in linea or actual is None:
            raise ValueError(f"linea {n}: {linea!r}")
        clave, valor = linea.split("=", 1)
        out[actual][clave.strip()] = valor.strip()
    return out
