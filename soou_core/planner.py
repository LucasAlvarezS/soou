"""Planner: descompone una tarea en 1-5 pasos que CAMBIAN algo, con un agente
de lectura. No ejecuta nada ni arma el contexto del cerebro: quien lo llama le
pasa como obtenerlo (harness._plan_task). Capa top, debajo de harness."""

import json
import re
from soou_core import contrato, ejecutor, eventos


def _parse_json_list(text: str) -> list[str]:
    """Extrae el primer array JSON de strings presente en un texto."""
    match = re.search(r"\[.*?\]", text, re.DOTALL)
    if not match:
        return []
    try:
        value = json.loads(match.group(0))
    except (json.JSONDecodeError, TypeError):
        return []
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    return []


def _plan_task(task: str, notes, run_id: str | None = None, contexto_de=None) -> list[str]:
    """Descompone una tarea compleja en subtareas ordenadas sin ejecutarlas.
    `contexto_de(tarea, run_id) -> str` da el contexto del cerebro para el plan."""
    # pasa por el ejecutor como toda llamada a un agente: presupuesto, traza,
    # verificacion minima y fallback; en lectura, solo agentes con lectura segura.
    lista = ejecutor.candidatos("complex", "leer")
    if not lista:
        return [task]
    run_id = run_id or ejecutor.nuevo_run_id()
    req = contrato.TaskRequest(
        tarea=PROMPT_PLAN.format(tarea=task),
        contexto=contexto_de(task, run_id) if contexto_de else "", modo="leer",
        nivel="complex", run_id=run_id, paso="plan", operacion="plan", timeout=600)
    res, _ = ejecutor.ejecutar_con_fallback(req, lista)
    subs = _parse_json_list(res.respuesta) if res else []
    propuestas = subs[:5]
    subs = _solo_pasos_que_cambian(propuestas) or [task]
    descartados = [s for s in propuestas if s not in subs]
    eventos.emitir(run_id, "plan", subtareas=subs,
                   **({"descartados": descartados} if descartados else {}))
    if descartados:
        print(f"[plan] descarto {len(descartados)} paso(s) de solo leer/verificar "
              "(cada agente ya lee lo que necesita; la verificacion es de los validadores)")
    return subs


# Cada paso es una invocacion nueva del agente, que vuelve a cargar su contexto
# (en uso real, ~90-225k tokens y ~$0.13 por paso con Claude): un paso que no
# cambia nada es costo puro.
PROMPT_PLAN = (
    "Divide la tarea en el MENOR numero de pasos ordenados que la completan (de 1 a 5).\n"
    "- Si es un solo cambio coherente, devuelve UN solo paso.\n"
    "- Cada paso debe CAMBIAR algo (crear, editar, borrar archivos). No incluyas pasos de "
    "solo leer, revisar, explorar o entender: el agente de cada paso ya lee lo que necesita.\n"
    "- No incluyas pasos de ejecutar o verificar tests: soou corre los validadores al final.\n"
    "Devuelve SOLO un array JSON de strings, sin texto extra.\n\nTarea: {tarea}")


_SOLO_LEE = re.compile(
    r"^\s*(\d+[.)]\s*)?(leer|lee|revisar|revisa|analizar|analiza|entender|entiende|explorar|"
    r"explora|inspeccionar|inspecciona|investigar|investiga|verificar|verifica|validar|valida|"
    r"comprobar|comprueba|confirmar|confirma|probar|prueba|ejecutar|ejecuta|correr|corre|"
    r"read|review|inspect|explore|understand|verify|validate|check|run|test)\b", re.I)


_CAMBIA = re.compile(
    r"\b(agrega\w*|añad\w*|crea\w*|escrib\w*|edit\w*|modific\w*|implement\w*|actualiz\w*|"
    r"corr[ei]g\w*|arregl\w*|elimin\w*|borr\w*|renombr\w*|mueve|mover|refactor\w*|reemplaz\w*|"
    r"add|create|write|edit|modify|implement|update|fix|remove|delete|rename|replace)\b", re.I)


def _solo_pasos_que_cambian(subs: list) -> list:
    """Quita los pasos que solo leen o verifican, aunque el modelo los proponga.
    Un paso que empieza con 'leer' pero tambien crea algo se conserva."""
    return [s for s in subs if not (_SOLO_LEE.search(s) and not _CAMBIA.search(s))]
