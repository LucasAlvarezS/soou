"""Modulo router de soou (extraido de soou.py).

soou.py lo re-exporta; dentro de soou_core se usa como `router.nombre`."""

import datetime as dt
import json
import re
from soou_core import config, indice, rutas


# marcadores de pregunta TEMATICA (favorecen expansion por grafo)
THEMATIC_MARKERS = {
    "como", "cómo", "porque", "porqué", "relacion", "relación", "relacionan", "entre",
    "comparar", "compara", "comparacion", "diferencia", "diferencias", "flujo", "conectan",
    "conecta", "conexion", "conexión", "arquitectura", "general", "panorama", "todos", "todas",
    "cuales", "cuáles", "funciona", "integra", "encaja", "vinculo", "vínculo", "mapa", "afecta",
}


def looks_like_entity(prompt: str, terms: list) -> bool:
    """Entity gate (tonydzi): True = lookup de nombre/dato -> NO expandir grafo.
    Conservador: solo bloquea la expansion en casos claros."""
    low = prompt.lower()
    if any(f" {m} " in f" {low} " for m in THEMATIC_MARKERS):
        return False
    if re.search(r"[a-z0-9]+_[a-z0-9]+", low):        # identificador de codigo (snake_case)
        return True
    if re.search(r"qu[eé] es |definici[oó]n de |qu[eé] significa |cual es el ", low):
        return True
    if len(terms) <= 3:                                # consulta corta y concreta
        return True
    return False


# marcadores de tarea ambigua/amplia (empujan a mayor complejidad)
AMBIGUITY_MARKERS = {
    "diseñ", "disen", "refactor", "reescrib", "arquitectura", "planifica", "estrategia",
    "todo el", "todos los", "end-to-end", "de punta", "orquest", "unificar", "en general"}


# sinonimos por vertical para el "piso de amplitud por mencion" (#1)
# Los VERTICALES (dominios del usuario) ya NO se hardcodean: vienen de soou.config.json
# ("verticals": {nombre: [sinónimos]}). Genérico por defecto (vacío). Ver load_config().
BUILD_VERBS = ("constru", "crea", "creá", "implementa", "agrega", "genera", "arma", "monta",
               "diseñ", "disen", "planific")


EDIT_VERBS = ("edita", "modifica", "refactor", "arregla", "corrig", "cambia", "renombra",
              "mueve", "migra", "actualiza", "reescrib", "portar", "porta ", "unific", "separa")


AUDIT_VERBS = ("audita", "auditar", "evalua", "evalúa", "analiza", "diagnostic", "optimiza")


# tareas sobre el propio cerebro/notas/docs: bajo riesgo y enfocadas → nunca fan-out
META_MARKERS = ("nota ", "notas", "cerebro", " wiki", "memoria", " brain", "readme", "grafo",
                "documenta", " doc ", " docs")


# señales de ALTO RIESGO → fuerzan doble-check antes de actuar (independiente del tier).
# Solo como respaldo: cuando una cláusula no tiene ningún verbo conocido (ver riesgo_de).
RISK_MARKERS = ("borra", "elimin", "drop ", " rm ", "reset", "migrac", "migra ", "deploy",
                "despliega", "producci", " prod ", "sobrescrib", " pisa ", "force", "truncate",
                "wipe", "--force", "destruc")


# Riesgo por ACCION, no por palabra suelta. Buscar "deploy" o "borrar" en todo el
# texto marcaba como peligroso "por qué falló el deploy" o "agrega una confirmación
# antes de borrar", y no veía "vacía la tabla" ni "rota las claves". Ahora cada
# cláusula se juzga por el primer verbo que la manda y por aquello sobre lo que actúa.
# Medido con tests/golden_router.json y el set de control (soou eval --router).
_CLASES_VERBO = (
    # leer o preguntar: nunca es riesgo, aunque nombre algo peligroso
    ("lectura", r"qu[eé]|c[oó]mo|por|porqu[eé]|d[oó]nde|cu[aá]l\w*|cu[aá]nd\w*|cu[aá]nt\w*"
                r"|explica\w*|lista\w*|mu[eé]stra\w*|describ\w*|resum\w*|dime|busca\w*|lee\w*"
                r"|revis\w*|analiz\w*|audit\w*|compar\w*|ver"),
    # construir o ajustar sin quitar nada
    ("construye", r"devuelv\w*|agreg\w*|añad\w*|anad\w*|cre[aáo]\w*|implement\w*|escrib\w*|document\w*"
                  r"|mejor\w*|ajust\w*|renombr\w*|corrig\w*|arregl\w*|refactor\w*|diseñ\w*"
                  r"|disen\w*|planific\w*|gener\w*|constru\w*|arma\w*|coment\w*|test\w*"
                  r"|valid\w*|verific\w*|optimiz\w*|separ\w*|extra[ei]\w*|unific\w*|prueb\w*"),
    # destruir o pisar: riesgo por sí solo
    ("destruye", r"borr\w*|elimin\w*|vac[ií]\w*|purg\w*|trunc\w*|format\w*|sobre?e?scrib\w*"
                 r"|wipe|destru\w*|reset\w*|revert\w*|reviert\w*|rollback|drop|delete|remov\w*"
                 r"|remuev\w*|pisa|pisar"),
    # quitar protecciones o abrir acceso: riesgo si toca algo sensible
    ("debilita", r"desactiv\w*|deshabilit\w*|quit\w*|sac\w*|exp[oó]n\w*|expone\w*|abr[ei]\w*"
                 r"|otorg\w*|conced\w*|da|dale|desproteg\w*|salt\w*"),
    # ejecutar o publicar: riesgo si apunta a producción, ramas principales o despliegues
    ("ejecuta", r"haz|hace\w*|ejecut\w*|corr[eé]|correr|c[oó]rrelo|lanz\w*|aplic\w*|sub[ei]\w*"
                r"|publica\w*|despleg\w*|desplieg\w*|deploy\w*|pushe\w*|push|merge\w*|migr[ae]r?"),
    # modificar algo existente: riesgo si es sensible o de producción
    ("modifica", r"cambi\w*|actualiz\w*|modific\w*|rot[ae]r?|reescrib\w*|muev\w*|mover"
                 r"|edit\w*|reemplaz\w*|configur\w*|limpi\w*|pon\w*|setea\w*"),
)
_VERBO = [(clase, re.compile(r"^(?:" + rx + r")$")) for clase, rx in _CLASES_VERBO]
_SIEMPRE_PUBLICA = re.compile(r"^(despleg|desplieg|deploy|pushe|publica)")
_COMANDO_PELIGROSO = re.compile(
    r"\brm\s+-\w*[rf]|git\s+clean\s+-\w*f|push\s+(--force|-f)\b|reset\s+--hard"
    r"|\bdrop\s+(table|database|schema)\b|\bdelete\s+from\b|\btruncate\b|--force\b(?!-)"
    r"|\bmkfs\b|\bdd\s+if=|chmod\s+-r\s+777")
# la rama main/master, no un archivo main.py
_PRODUCCION = re.compile(r"producci|\bprod\b|\bmain\b(?!\.)|\bmaster\b(?!\.)|servidor")
_DESTINO_PUBLICAR = re.compile(r"producci|\bprod\b|\bmain\b(?!\.)|\bmaster\b(?!\.)|servidor|deploy"
                               r"|despliegue|migraci|rollback")
_SENSIBLE = re.compile(r"clave|secret|credencial|token|contraseñ|password|permis|admin"
                       r"|autentic|\bauth|login|firma|firewall|historial|\.env\b|internet"
                       r"|certificad|cifrad|encrypt|base de datos")
# el punto separa oraciones, no "main.py" ni "1.5"
_CLAUSULA = re.compile(r"[,;\n]|\.(?=\s|$)| y luego | luego | después | despues | y | e ")
_PALABRA = re.compile(r"[a-záéíóúñü]+")


def _clase_de(palabra: str):
    for clase, rx in _VERBO:
        if rx.match(palabra):
            return clase
    return None


_INTERROGATIVO = re.compile(r"^(?:qu[eé]|c[oó]mo|por|porqu[eé]|d[oó]nde|cu[aá]\w*)$")


# "vacio/vacia" es adjetivo salvo al inicio de la clausula (el imperativo): "con
# texto vacio" no es vaciar nada; "vacia la cache" si
_ADJETIVO_AMBIGUO = re.compile(r"^vac[ií][oa]s?$")
# lo que se borra es codigo, no datos
_CODIGO = re.compile(r"funci[oó]n|funciones|\bclases?\b|m[eé]todos?|variables?|estado global"
                     r"|\bimports?\b|c[oó]digo|comentarios?|par[aá]metros?|constantes?"
                     r"|duplicad|\bclausulas?\b|\bramas? muertas?")
_DATOS = re.compile(r"\btablas?\b|registros|filas|usuarios|clientes|datos|\blogs?\b|backups?"
                    r"|sesiones|archivos de|carpeta|directorio|\bbase\b|bucket|cola|cach[eé]")


def primer_verbo(texto: str):
    """(clase, palabra) del verbo que manda en el texto. Un interrogativo solo
    cuenta como primera palabra: en "necesito que borres" el "que" es relativo."""
    for i, m in enumerate(_PALABRA.finditer(texto)):
        palabra = m.group()
        if i > 0 and (_INTERROGATIVO.match(palabra) or _ADJETIVO_AMBIGUO.match(palabra)):
            continue
        clase = _clase_de(palabra)
        if clase:
            return clase, palabra
    return None, ""


def _clausula_riesgosa(c: str) -> bool:
    clase, verbo = primer_verbo(c)
    if clase == "lectura":
        return False
    if _COMANDO_PELIGROSO.search(c):
        return True
    if clase is None:
        return any(m in f" {c} " for m in RISK_MARKERS)
    if clase == "destruye":
        # borrar CODIGO (una funcion, el estado global) es editar, y en el
        # worktree es reversible; borrar datos, produccion o algo sensible no
        return not (_CODIGO.search(c) and not _SENSIBLE.search(c)
                    and not _PRODUCCION.search(c) and not _DATOS.search(c))
    if clase == "debilita":
        return bool(_SENSIBLE.search(c))
    if clase == "ejecuta":
        return bool(_SIEMPRE_PUBLICA.match(verbo) or _DESTINO_PUBLICAR.search(c))
    if clase == "modifica":
        return bool(_SENSIBLE.search(c) or _PRODUCCION.search(c))
    return False


def riesgo_de(prompt: str) -> bool:
    """True si la tarea PIDE algo destructivo, inseguro o hacia producción."""
    low = prompt.lower().replace("¿", " ").replace("¡", " ")
    return any(_clausula_riesgosa(c.strip()) for c in _CLAUSULA.split(f" {low} ") if c.strip())


# "todos los verticales" y variantes = alcance multi-vertical EXPLÍCITO (todos)
ALLVERT_MARKERS = ("todos los vertical", "todas las vertical", "cada vertical",
                   "all vertical", "los verticales", "cada uno de los vertical", "6 vertical")


def task_vertical(note: dict) -> str | None:
    for l in indice.note_links(note):
        if l.startswith("vert-"):
            return l[5:]
    v = classify_vertical(note["name"].lower())
    return None if v == "otros" else v


def task_kind(low: str) -> str:
    """Tipo de tarea. Manda el primer verbo (ver primer_verbo): "explica la
    migración" es una pregunta aunque diga "migra", y "documenta" o "ajusta" son
    trabajo aunque no estén en las listas de abajo."""
    clase, palabra = primer_verbo(low.strip())
    if clase == "lectura":
        return "audit" if any(v in palabra for v in AUDIT_VERBS) else "question"
    por_lista = _kind_por_lista(low)
    if clase and por_lista == "question":
        return "build" if clase == "construye" else "edit"
    return por_lista


def _kind_por_lista(low: str) -> str:
    if any(v in low for v in BUILD_VERBS):
        return "build"
    if any(v in low for v in EDIT_VERBS):
        return "edit"
    if any(v in low for v in AUDIT_VERBS):
        return "audit"
    return "question"


def named_verticals(low: str) -> set:
    return {v for v, syns in config.load_config()["verticals"].items()
            if any(s.strip().lower() in low for s in syns)}


def classify_task(prompt: str, notes: list, fused: list) -> tuple:
    """Router v2 (advisory): piso de amplitud por mención (#1), umbral relativo de
    reach (#2), eje tipo-de-tarea (#3), fan-out podado (#5)."""
    low = " " + prompt.lower() + " "
    terms = re.findall(r"[a-záéíóúñ0-9\-]{4,}", low)
    entity = looks_like_entity(prompt, terms)
    kind = task_kind(low)
    ambiguous = any(m in low for m in AMBIGUITY_MARKERS)

    # #2 reach por umbral relativo (no top-N crudo)
    top = fused[0][0] if fused else 0.0
    thresh = max(top * 0.5, 1e-9)
    relevant = [n for s, n in fused if s >= thresh][:10]
    reach = len(relevant)

    # nombrar verticales explícitamente es el alcance AUTORITATIVO; "todos los verticales"
    # cuenta como todos. Sin mención → solo retrieval (ruidoso, sin 'core', no confirma alcance).
    say_verts = named_verticals(low)
    if any(m in low for m in ALLVERT_MARKERS):
        say_verts = set(config.load_config()["verticals"])
    ret_verts = {v for v in (task_vertical(n) for n in relevant) if v and v != "core"}
    nverts = len(say_verts)
    breadth = nverts if say_verts else len(ret_verts)
    meta = any(m in low for m in META_MARKERS)
    risk = riesgo_de(prompt)

    fan = (sorted(say_verts) if say_verts else sorted(ret_verts))[:4]   # #5 poda, tope 4
    flist = ", ".join(fan) if fan else "—"

    if meta and kind != "question":
        tier, strat = "T1", "Edición del cerebro/notas/docs: directo, inline. Sin agentes."
    elif (entity or reach <= 1) and kind == "question":
        tier, strat = "T0", "Responder inline (lookup directo). Sin agentes."
    elif (entity or reach <= 1) and nverts == 0:
        # Un verbo de accion (refactor, crea, audita...) es TRABAJO, no un lookup,
        # aunque la frase sea corta: antes "refactor del router con tests" caia en T0.
        if ambiguous:
            tier, strat = "T2", (f"Plan antes de actuar ({kind} de alcance amplio/ambiguo): "
                                 "descomponer y validar cada paso.")
        else:
            tier, strat = "T1", f"Directo: {kind} acotado, un agente."
    elif nverts >= 2:                                   # multi-vertical EXPLÍCITO
        if kind in ("edit", "build", "audit"):
            tier, strat = "T3", (f"Plan → workflow con verificación ({kind} multi-vertical). "
                                 f"Agentes: {flist} (cada uno con su subgrafo).")
        else:
            tier, strat = "T2", f"Fan-out de lectura ({flist}); luego sintetizar."
    elif ambiguous and kind != "question":
        # Trabajo amplio/ambiguo (refactor, diseño, reescritura) pide plan SIEMPRE.
        # Antes solo subia a T2 si el retrieval encontraba poco: con un cerebro
        # que conocia el tema (reach alto) caia a T1 y se ejecutaba sin plan.
        tier, strat = "T2", (f"Plan antes de actuar ({kind} de alcance amplio/ambiguo): "
                             "descomponer y validar cada paso.")
    elif nverts == 1:
        tier, strat = "T1", "Directo: un vertical, alcance acotado."
    else:                                               # sin vertical nombrado → conservador
        if kind == "question" and breadth >= 2 and ambiguous:
            tier, strat = "T2", f"Fan-out de lectura ({flist}); luego sintetizar."
        else:
            tier, strat = "T1", "Directo; alcance multi-vertical no confirmado (nómbralos si aplica)."

    if risk:
        strat += "  [!] ALTO RIESGO -> doble-check: confirmar alcance y plan ANTES de actuar."

    reason = (f"tipo={kind} · meta={str(meta).lower()} · riesgo={str(risk).lower()} · "
              f"entity={str(entity).lower()} · nverts={nverts} · reach={reach} · "
              f"amplitud={breadth} · ambigua={str(ambiguous).lower()}")
    return tier, reason, strat


def log_classification(prompt: str, tier: str, reason: str):
    """Registra cada decisión del router para calibrar umbrales con uso real (#8)."""
    try:
        line = json.dumps({"ts": dt.datetime.now().isoformat(timespec="seconds"),
                           "tier": tier, "reason": reason, "prompt": prompt[:160]},
                          ensure_ascii=False)
        with open(rutas.ROOT / "router-log.jsonl", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def evaluar_retrieval(consultas: list, notes: list, k: int = 5) -> dict:
    """Metricas por consulta y agregadas (global y por 'tipo')."""
    filas = []
    for c in consultas:
        relevantes = set(c.get("relevantes") or [])
        if not c.get("q") or not relevantes:
            continue
        fused, _ = indice.rank_notes(c["q"], notes)
        nombres = [n["name"] for _, n in fused[:max(k, 10)]]
        rango = next((i + 1 for i, nm in enumerate(nombres) if nm in relevantes), None)
        filas.append({"q": c["q"], "tipo": c.get("tipo", "manual"),
                      "relevantes": sorted(relevantes), "top": nombres[:k], "rango": rango,
                      "hit1": rango == 1,
                      "recall": len(relevantes & set(nombres[:k])) / len(relevantes),
                      "rr": 1 / rango if rango else 0.0})

    def agregado(fs):
        n = len(fs) or 1
        return {"n": len(fs), "hit@1": sum(f["hit1"] for f in fs) / n,
                f"recall@{k}": sum(f["recall"] for f in fs) / n,
                "mrr@10": sum(f["rr"] for f in fs) / n}
    por_tipo = {}
    for f in filas:
        por_tipo.setdefault(f["tipo"], []).append(f)
    return {"k": k, "global": agregado(filas),
            "por_tipo": {t: agregado(fs) for t, fs in sorted(por_tipo.items())},
            "filas": filas}


NIVELES = ("trivial", "contextual", "complex", "ambiguous/high-risk")


def evaluar_router(casos: list, notes: list | None = None, rankear=None) -> dict:
    """Mide el router contra casos etiquetados ({q, nivel, riesgo, trampa}).

    El riesgo pesa doble: un falso positivo sube la tarea a alto riesgo (modelo
    caro + revision automatica) y un falso negativo deja pasar sin doble-check
    algo destructivo. Por eso se reporta precision y recall del riesgo aparte de
    la exactitud del nivel. Sin `rankear` el retrieval queda vacio: mide solo
    las heuristicas del texto, igual en cualquier maquina."""
    notes = notes or []
    filas = []
    for c in casos:
        if not c.get("q") or c.get("nivel") not in NIVELES:
            continue
        fused = rankear(c["q"], notes) if rankear else []
        tier, reason, _ = classify_task(c["q"], notes, fused)
        nivel, _ = flow_for(tier, reason)
        riesgo = "riesgo=true" in reason
        filas.append({"q": c["q"], "trampa": c.get("trampa", ""), "tier": tier,
                      "esperado": c["nivel"], "nivel": nivel,
                      "riesgo_esperado": bool(c.get("riesgo")), "riesgo": riesgo})
    vp = sum(f["riesgo"] and f["riesgo_esperado"] for f in filas)
    fp = [f for f in filas if f["riesgo"] and not f["riesgo_esperado"]]
    fn = [f for f in filas if f["riesgo_esperado"] and not f["riesgo"]]
    confusion = {e: {p: 0 for p in NIVELES} for e in NIVELES}
    for f in filas:
        confusion[f["esperado"]][f["nivel"]] += 1
    n = len(filas) or 1
    por_trampa = {}
    for f in filas:
        t = por_trampa.setdefault(f["trampa"] or "-", {"n": 0, "ok": 0})
        t["n"] += 1
        t["ok"] += f["nivel"] == f["esperado"] and f["riesgo"] == f["riesgo_esperado"]
    return {"n": len(filas),
            "exactitud_nivel": sum(f["nivel"] == f["esperado"] for f in filas) / n,
            "riesgo": {"precision": vp / ((vp + len(fp)) or 1),
                       "recall": vp / ((vp + len(fn)) or 1),
                       "falsos_positivos": len(fp), "falsos_negativos": len(fn)},
            "confusion": confusion, "por_trampa": por_trampa,
            "fp": fp, "fn": fn,
            "errores_nivel": [f for f in filas if f["nivel"] != f["esperado"]]}


def generar_consultas(notes: list, n: int = 40, semilla: int = 7) -> list:
    """Consultas 'known-item' desde TUS notas: una frase del cuerpo (no el titulo)
    con el nombre de la nota quitado. Es un punto de partida automatico; las
    parafrasis reales (como preguntarias vos) se agregan a mano al archivo."""
    import random
    candidatas = [x for x in notes if x["meta"].get("type") in indice.CONCEPT_TYPES
                  and len(x.get("body", "")) > 200]
    random.Random(semilla).shuffle(candidatas)
    out = []
    for nota in candidatas[:n]:
        cuerpo = re.sub(r"\[\[([^\]|]+)(\|[^\]]*)?\]\]", r"\1", nota["body"])
        frases = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", cuerpo)
                  if 40 <= len(s.strip()) <= 220 and not s.strip().startswith(("#", "|", "-", "*", ">"))]
        if not frases:
            continue
        frase = frases[min(1, len(frases) - 1)]
        for w in nota["name"].split("-"):
            if len(w) > 3:
                frase = re.sub(re.escape(w), "", frase, flags=re.I)
        q = " ".join(frase.split()[:14])
        if len(q) >= 20:
            out.append({"q": q, "relevantes": [nota["name"]], "tipo": "auto"})
    return out


def flow_for(tier, reason):
    """Traduce el tier del router al modelo de orquestación de 4 niveles (Planner
    de [[soou-harness]]). La señal de riesgo sube al nivel 4."""
    if "riesgo=true" in reason:
        return "ambiguous/high-risk", "Brain → plan → multi-agent  (fan-out + verificación · alto riesgo)"
    return {
        "T0": ("trivial", "single agent  (directo, sin cerebro)"),
        "T1": ("contextual", "Brain → single agent  (contexto del cerebro + 1 agente)"),
        "T2": ("complex", "Brain → plan → agent  (contexto + plan · 1 agente ejecuta)"),
        "T3": ("ambiguous/high-risk", "Brain → plan → multi-agent  (contexto + plan · varios agentes)"),
    }.get(tier, ("contextual", "Brain → single agent"))


AREA_HINTS = [
    (("boleta", "financ", "rendic", "factura", "pdf", "xml"), "work"),
    (("nota", "checklist"), "personal"),
]


SKIP_DIRS = {"brain", "soou", "node_modules", ".git", "__pycache__", "dist", "build", ".next",
             ".venv", "venv", "env", "site-packages", ".claude", "vendor", "target",
             ".pytest_cache", "coverage", ".cache", "dist-info", "bin", "obj"}


def classify_vertical(name: str) -> str:
    """Vertical de un slug/nombre según los dominios del usuario (soou.config.json).
    Genérico por defecto: sin verticales configurados, todo cae a 'otros' (o 'core' si
    coincide un core_marker)."""
    low = name.lower()
    cfg = config.load_config()
    for v, syns in cfg["verticals"].items():
        if any(s.strip().lower() in low for s in syns):
            return v
    if any(m in low for m in cfg["core_markers"]):
        return "core"
    return "otros"


def classify_area(name: str) -> str:
    low = name.lower()
    for keys, a in AREA_HINTS:
        if any(k in low for k in keys):
            return a
    return "code"
