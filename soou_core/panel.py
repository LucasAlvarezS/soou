"""Resumen del cerebro en JSON para paneles externos (el plugin de Orca).

Un solo comando, `soou panel`, para que el panel no tenga que conocer soou.db ni
llamar a varios verbos: tamaño del cerebro, un grafo chico con los nodos mas
conectados, que trajo el ultimo sync, que consultaron los agentes, la actividad
por dia (para los graficos) y los runs de soou en curso (para el mapa).

Las notas privadas (indice.es_privada) cuentan en los totales, pero su nombre no
sale: ni en el grafo ni en las recientes."""

import datetime as dt
import json
import re
import sys

from soou_core import eventos, indice, router, rutas, sesiones

VERSION = 1
NODOS_GRAFO = 60
RECIENTES = 6
DIAS_CONSULTAS = 7
DIAS_SERIE = 30
MAX_RUNS = 4
EXTRACTO = 420
VECINOS = 12


def _leer_json(ruta):
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _grafo(notas_visibles: list, edges: list, maximo: int) -> dict:
    """Los `maximo` nodos con mas aristas y las aristas entre ellos. Los nodos van
    como indices de una lista para que el JSON sea chico."""
    nombres = {n["name"] for n in notas_visibles}
    grado = {}
    for e in edges:
        s, t = e["source"], e["target"]
        if s in nombres and t in nombres and s != t:
            grado[s] = grado.get(s, 0) + 1
            grado[t] = grado.get(t, 0) + 1
    elegidos = sorted(grado, key=lambda n: (-grado[n], n))[:maximo]
    pos = {n: i for i, n in enumerate(elegidos)}
    por_nombre = {n["name"]: n for n in notas_visibles}
    nodos = [{"id": n, "vert": router.task_vertical(por_nombre[n]) or por_nombre[n]["area"],
              "deg": grado[n]} for n in elegidos]
    vistas, aristas = set(), []
    for e in edges:
        s, t = pos.get(e["source"]), pos.get(e["target"])
        if s is None or t is None or s == t:
            continue
        par = (min(s, t), max(s, t))
        if par not in vistas:
            vistas.add(par)
            aristas.append(list(par))
    return {"nodes": nodos, "edges": aristas}


def _sesiones() -> dict:
    """Sesiones capturadas y en que nivel van. `pendientes` son las que `soou sync`
    todavia no proceso (sin Nivel A ni B): las que resuelve el boton de sincronizar.
    `sin_ia` ya tienen el Nivel A pero esperan la destilacion con IA (Nivel B), que
    corre `soou distill` o el hook de fin de sesion, no `sync`."""
    total = pendientes = sin_ia = codex = 0
    if rutas.SESSIONS.exists():
        for f in rutas.SESSIONS.rglob("session-*.md"):
            total += 1
            codex += "codex" in f.name
            cabeza = f.read_text(encoding="utf-8", errors="ignore")[:200]
            if "distilled: yes" in cabeza:
                continue
            if "distilled: lite" in cabeza:
                sin_ia += 1
            else:
                pendientes += 1
    return {"total": total, "pendientes": pendientes, "sin_ia": sin_ia, "codex": codex,
            "claude_code": total - codex}


def _series(notas: list, hoy: dt.date, dias: int) -> dict:
    """Cuentas por dia de los ultimos `dias` (hoy incluido, el mas viejo primero):
    sesiones capturadas (por su carpeta sessions/AAAA/MM/DD), consultas al cerebro
    y notas con `updated` ese dia. Solo numeros: ningun nombre sale de aqui."""
    desde = hoy - dt.timedelta(days=dias - 1)
    pos = {(desde + dt.timedelta(days=i)).isoformat(): i for i in range(dias)}
    sesiones, consultas, tocadas = [0] * dias, [0] * dias, [0] * dias
    if rutas.SESSIONS.exists():
        for f in rutas.SESSIONS.rglob("session-*.md"):
            partes = f.relative_to(rutas.SESSIONS).parts
            if len(partes) >= 4:
                i = pos.get("-".join(partes[:3]))
                if i is not None:
                    sesiones[i] += 1
    for fila in eventos.leer_consultas(dias):
        i = pos.get(str(fila.get("ts", ""))[:10])
        if i is not None:
            consultas[i] += 1
    for n in notas:
        i = pos.get(str(n["meta"].get("updated", ""))[:10])
        if i is not None:
            tocadas[i] += 1
    return {"dias": dias, "desde": desde.isoformat(), "sesiones": sesiones,
            "consultas": consultas, "notas": tocadas}


def _runs(maximo: int) -> list:
    """Runs de soou corriendo o esperando tu decision, con sus pasos."""
    out = []
    for rid in eventos.runs(20):
        r = eventos.resumen(rid)
        if r["estado"] not in ("corriendo", "lanzado") and not r["decision_pendiente"]:
            continue
        out.append({
            "id": eventos.corto(rid), "tipo": r["tipo"],
            "tarea": " ".join((r["tarea"] or "").split())[:70],
            "estado": "decision" if r["decision_pendiente"] and r["estado"] not in ("corriendo", "lanzado")
            else r["estado"],
            "fase": r["fase"], "agente": r["agente"],
            "pasos": [{"sub": " ".join((p.get("sub") or "").split())[:40],
                       "agente": p.get("agente") or "", "estado": p.get("estado") or ""}
                      for p in (r["pasos"] or [])[:6]],
        })
        if len(out) >= maximo:
            break
    return out


def _consultas(dias: int) -> dict:
    filas = eventos.leer_consultas(dias)
    por_origen = {}
    for f in filas:
        origen = f.get("origen") or "?"
        por_origen[origen] = por_origen.get(origen, 0) + 1
    return {"dias": dias, "total": len(filas),
            "por_origen": sorted(por_origen.items(), key=lambda x: (-x[1], x[0]))}


def resumen() -> dict:
    notas, _, edges = indice.compute_graph()
    privadas = {n["name"] for n in notas if indice.es_privada(n)}
    visibles = [n for n in notas if n["name"] not in privadas]

    por_tipo, por_vertical = {}, {}
    for n in notas:
        t = n["meta"].get("type", "?")
        por_tipo[t] = por_tipo.get(t, 0) + 1
    for n in visibles:
        v = router.task_vertical(n) or n["area"]
        por_vertical[v] = por_vertical.get(v, 0) + 1
    conceptos = sum(v for t, v in por_tipo.items() if t in indice.CONCEPT_TYPES)
    sin_destilar = sum(1 for n in notas if n["meta"].get("type") == "doc"
                       and n["meta"].get("distilled") != "yes")
    base = conceptos + sin_destilar

    recientes = sorted(visibles, key=lambda n: (n["meta"].get("updated", ""), n["name"]),
                       reverse=True)[:RECIENTES]
    latido = _leer_json(rutas.HEARTBEAT_PATH) or {}
    ultimo = _leer_json(rutas.ROOT / "last-sync.json") or {}
    creadas = [n for n in ultimo.get("names") or [] if n not in privadas]

    return {
        "version": VERSION,
        "generado": dt.datetime.now().isoformat(timespec="seconds"),
        "cerebro": {
            "notas": len(notas), "aristas": len(edges), "conceptos": conceptos,
            "cobertura": round(conceptos / base * 100) if base else 0,
            "privadas": len(privadas),
            "verticales": sorted(por_vertical.items(), key=lambda x: (-x[1], x[0])),
        },
        "grafo": _grafo(visibles, edges, NODOS_GRAFO),
        "sync": {
            "ultimo": latido.get("ts"),
            "ultimo_con_notas": ultimo.get("timestamp"),
            "creadas": creadas[:8],
            "sesiones": _sesiones(),
        },
        "recientes": [{"name": n["name"], "type": n["meta"].get("type", "?"),
                       "vert": router.task_vertical(n) or n["area"],
                       "updated": n["meta"].get("updated", "")} for n in recientes],
        "consultas": _consultas(DIAS_CONSULTAS),
        "series": _series(notas, dt.date.today(), DIAS_SERIE),
        "runs": _runs(MAX_RUNS),
    }


def _extracto(cuerpo: str, maximo: int) -> str:
    """El cuerpo en texto corrido: sin titulos, sin marcas de enlace ni de formato."""
    lineas = [l for l in cuerpo.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    texto = " ".join(" ".join(lineas).split())
    texto = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), texto)
    texto = re.sub(r"[*_`>]+", "", texto)
    return texto if len(texto) <= maximo else texto[:maximo - 1].rsplit(" ", 1)[0] + "…"


def nota(nombre: str) -> dict:
    """La ficha de una nota para el panel. Una privada (o una que no existe) no da
    contenido: solo `encontrada: false`, igual que hacia los agentes."""
    notas = indice.load_notes()
    por_nombre = {n["name"]: n for n in notas}
    n = por_nombre.get(nombre)
    if n is None or indice.es_privada(n):
        return {"version": VERSION, "name": nombre, "encontrada": False}
    visibles = {x["name"] for x in notas if not indice.es_privada(x)}
    salen = [l for l in dict.fromkeys(indice.note_links(n)) if l in visibles and l != nombre]
    entran = [x["name"] for x in notas if x["name"] in visibles and x["name"] != nombre
              and nombre in indice.note_links(x)]
    return {
        "version": VERSION, "name": nombre, "encontrada": True,
        "type": n["meta"].get("type", "?"),
        "vert": router.task_vertical(n) or n["area"],
        "updated": n["meta"].get("updated", ""),
        "extracto": _extracto(n["body"], EXTRACTO),
        "salen": salen[:VECINOS], "entran": entran[:VECINOS],
        "total_salen": len(salen), "total_entran": len(entran),
    }


def cmd_panel(args):
    """JSON en UTF-8 por stdout, venga de donde venga la consola."""
    nombre = getattr(args, "nota", None)
    texto = json.dumps(nota(nombre) if nombre else resumen(), ensure_ascii=False)
    sys.stdout.buffer.write((texto + "\n").encode("utf-8"))
    sys.stdout.flush()
