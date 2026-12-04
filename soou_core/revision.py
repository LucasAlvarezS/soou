"""Revision con niveles al final de un run y una ronda de correccion de los
hallazgos bloqueantes, con revalidacion. La revision en si (prompt, hallazgos,
veredicto) vive en visor; aqui se decide cuando corre y como se corrige.
Capa top, debajo de harness."""

import subprocess
from soou_core import config, contrato, ejecutor, espacio, eventos, validacion, visor


REVISION_AUTOMATICA = ["ambiguous/high-risk"]   # niveles con revisor de otra familia al final


PROMPT_CORRECCION = (
    "Un revisor de otra familia encontro problemas BLOQUEANTES en el cambio hecho para "
    "esta tarea:\n{tarea}\n\nHallazgos bloqueantes:\n{hallazgos}\n\n"
    "Corrige SOLO estos puntos, con el cambio minimo.\n"
    "- Si un hallazgo es incorrecto, no lo cambies y explica por que.\n"
    "- No borres ni debilites tests para ocultar un problema.\n"
    "- Puedes correr los tests para comprobar tu correccion.")


def revisar_y_corregir(run_id: str, cfg: dict | None = None, corregir: bool = True):
    """Revisor con niveles sobre la rama del run. Si hay hallazgos BLOQUEANTES,
    el agente que escribio los corrige en el worktree, se vuelve a validar (con
    el bucle de reparacion) y se revisa otra vez. Una sola ronda de correccion:
    lo que siga bloqueante queda a la vista para tu decision. Devuelve la ultima
    revision ({veredicto, hallazgos, texto, agente}) o None."""
    cfg = cfg or config.load_config()
    s = eventos.resumen(run_id)
    print("\n[revisión]")
    ronda = 1 + len(s.get("revisiones") or [])
    r = visor.revisar_con_ia(run_id, ronda=ronda)
    if r is None or r["veredicto"] != "rechazar" or not corregir or not s.get("wt"):
        return r
    bloqueantes = [h for h in r["hallazgos"] if h["nivel"] == "bloqueante"]
    autores = visor._autores(s)
    nivel = s.get("nivel") or "complex"
    lista = ejecutor.candidatos(nivel, "escribir", cfg, s.get("tarea") or "")
    lista.sort(key=lambda a: a.name not in autores)       # primero, quien escribio
    if not lista:
        return r
    eventos.emitir(run_id, "correccion", bloqueantes=len(bloqueantes), agente=lista[0].name)
    req = contrato.TaskRequest(
        tarea=PROMPT_CORRECCION.format(
            tarea=s["tarea"][:2000],
            hallazgos="\n".join(f"- {h['texto']}" for h in bloqueantes)),
        workspace=s["wt"], modo="escribir", exige_cambios=True, run_id=run_id,
        paso="corrección de la revisión", nivel=nivel, operacion="repair")
    res, _ = ejecutor.ejecutar_con_fallback(req, lista)
    eventos.emitir(run_id, "correccion_fin", ok=res is not None,
                   agente=res.agente if res else None)
    if res is None:
        print("[revisión] ningún agente pudo corregir los bloqueantes; quedan para tu decisión")
        return r
    antes = subprocess.run(["git", "-C", s["wt"], "rev-parse", "HEAD"], capture_output=True,
                           text=True).stdout.strip() or None
    espacio._checkpoint(s["wt"], f"soou revisión: corrige {len(bloqueantes)} bloqueante(s)")
    # el diff de la revalidacion muestra la correccion, no "sin cambios"
    validacion._validar_y_reparar(s["wt"], antes, s["tarea"], nivel, run_id, res.agente, cfg,
                       checkpoint=True)
    return visor.revisar_con_ia(run_id, ronda=ronda + 1)


def _revision_automatica(run_id: str, cfg: dict):
    """Revisa al final los runs de los niveles en `revision_automatica` (por
    defecto, solo ambiguous/high-risk: los riesgosos y caros)."""
    niveles = cfg.get("revision_automatica", REVISION_AUTOMATICA)
    if not isinstance(niveles, list) or eventos.resumen(run_id).get("nivel") not in niveles:
        return None
    r = revisar_y_corregir(run_id, cfg)
    if r:
        print(visor.texto_revision(r))
    return r
