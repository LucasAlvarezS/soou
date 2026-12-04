"""La barra de estado de Claude Code: lo que soou hace AHORA, en una linea.

Claude Code la vuelve a pedir con cada cambio de la conversacion y, con
`refreshInterval`, cada N segundos aunque nadie escriba. Por eso tiene que ser
barata: este modulo importa solo el bus de eventos (~0.05 s por llamada, contra
~0.13 s de cargar soou.py entero). No llama a ningun modelo: cuesta CPU, no tokens.

Uso directo: python soou_core/barra.py"""

import sys
import time
from pathlib import Path

if __name__ == "__main__":          # ejecutado como archivo: el paquete esta un nivel arriba
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from soou_core import eventos  # noqa: E402


def linea() -> str:
    """Corriendo > esperando tu decision > nada. Lleva el tiempo transcurrido y
    la hora de inicio: si la barra deja de refrescarse, la hora sigue siendo cierta."""
    activos = eventos.activos(15)
    if activos:
        s = activos[0]
        verbo = "destilando" if s["tipo"] == "destilado" else "orquestando"
        texto = f"soou · {verbo} {eventos.linea_estado(s)} · desde {s['inicio'][11:16]}"
        if len(activos) > 1:
            texto += f" · +{len(activos) - 1} más"
        return texto
    for rid in eventos.runs(15):
        s = eventos.resumen(rid)
        if s["decision_pendiente"]:
            c = eventos.corto(rid)
            fallos = " [!] con fallos," if s["estado"] == "con_fallos" else ""
            return f"soou · run {c}{fallos} espera tu decisión -> soou review {c}"
    return "soou · sin runs en curso"


def imprimir():
    """Nunca falla (una barra rota molesta mas que una vacia) y sale en UTF-8:
    Claude Code lee UTF-8 y la consola de Windows seria cp1252."""
    try:
        texto = linea()
    except Exception:
        texto = "soou"
    try:
        sys.stdout.buffer.write((texto + "\n").encode("utf-8"))
        sys.stdout.flush()
    except Exception:
        try:
            print(texto)
        except Exception:
            pass


if __name__ == "__main__":
    imprimir()
