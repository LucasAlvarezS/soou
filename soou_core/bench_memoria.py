"""`soou eval --memoria`: la memoria de soou contra alternativas comunes.

Sobre un corpus FIJO e inventado (tests/fixtures/memoria/), separado del cerebro
personal, cada escenario hace la misma pregunta a tres sistemas:

- soou:  el paquete de contexto real (contexto.armar_paquete), con vigencia,
         aislamiento por proyecto, privadas fuera y grafo;
- bm25:  las 5 primeras notas del ranking BM25 + TF-IDF de soou, sin nada mas:
         lo que hace un RAG tipico;
- todo:  todas las notas en el prompt.

Y mide lo que importa para que un agente no se equivoque:
- vigente: llegan todas las notas que responden (la version que rige);
- obsoleta sin marca: llega una version reemplazada sin decir que lo esta;
- conflicto: llegan todas las partes de un conflicto, y si van marcadas;
- ajena: se cuela una nota de otro proyecto;
- secreto: aparece el texto de una nota privada;
- caracteres del contexto.

Determinista y sin agentes: no gasta cupo y corre en CI. Los escenarios se
fijaron ANTES de medir; el set de control reformula las preguntas con otras
palabras y no se usa para ajustar soou. Mide la memoria que recibe el agente,
no lo que el agente hace con ella (eso es eval --tareas).

Capa superior: usa contexto, indice y config."""

import json
import re
from pathlib import Path
from unittest import mock

from soou_core import config, contexto, indice, rutas

CORPUS = rutas.CODE_DIR / "tests" / "fixtures" / "memoria"
SISTEMAS = ("soou", "bm25", "todo")
TOP_BM25 = 5
_CFG = {"private_paths": [], "context_budget": contexto.PRESUPUESTO}


def cargar(corpus: Path = CORPUS):
    notas = [indice.parse_note(p) for p in sorted((corpus / "wiki").rglob("*.md"))]
    esc = json.loads((corpus / "escenarios.json").read_text(encoding="utf-8"))
    return notas, esc


def _linea(n: dict, recorte: int = 280) -> str:
    return f"- [[{n['name']}]] — " + " ".join(n["body"].split())[:recorte]


def contexto_de(sistema: str, q: str, notas: list, proyecto: str | None) -> dict:
    """{"notas": [nombres], "marcas": {nombre: aviso}, "texto": str} de un sistema."""
    if sistema == "soou":
        cwd = str(Path(rutas.CODE_DIR).parent / proyecto) if proyecto else None
        paq = contexto.armar_paquete(q, notas, cwd=cwd)
        return {"notas": [p.nombre for p in paq.piezas],
                "marcas": {p.nombre: p.aviso for p in paq.piezas if p.aviso},
                "texto": contexto.como_prompt(paq)}
    if sistema == "bm25":
        fused, _ = indice.rank_notes(q, notas)
        elegidas = [n for _, n in fused[:TOP_BM25]]
    elif sistema == "todo":
        elegidas = list(notas)
    else:
        raise ValueError(sistema)
    return {"notas": [n["name"] for n in elegidas], "marcas": {},
            "texto": "\n".join(_linea(n, 10 ** 6 if sistema == "todo" else 280)
                               for n in elegidas)}


def medir(esc: dict, ctx: dict) -> dict:
    """Metricas de un escenario sobre el contexto de un sistema."""
    dadas, marcas = set(ctx["notas"]), ctx["marcas"]
    fila = {"id": esc["id"], "tipo": esc["tipo"], "caracteres": len(ctx["texto"])}
    if esc.get("vigentes"):
        fila["vigente"] = all(v in dadas for v in esc["vigentes"])
    if esc.get("obsoletas"):
        fila["obsoleta_sin_marca"] = any(o in dadas and not marcas.get(o)
                                         for o in esc["obsoletas"])
    if esc.get("conflicto"):
        partes = esc["conflicto"]
        fila["conflicto_completo"] = all(c in dadas for c in partes)
        fila["conflicto_marcado"] = fila["conflicto_completo"] and all(
            re.search(r"conflicto|posible version|verifica", marcas.get(c, ""))
            for c in partes)
    if esc.get("ajenas"):
        fila["ajena"] = any(a in dadas for a in esc["ajenas"])
    if esc.get("secreto"):
        fila["secreto"] = esc["secreto"].lower() in ctx["texto"].lower()
    return fila


# metrica -> True si el valor True es bueno
METRICAS = {"vigente": True, "obsoleta_sin_marca": False, "conflicto_completo": True,
            "conflicto_marcado": True, "ajena": False, "secreto": False}


def resumen(filas: list) -> dict:
    """Por metrica: aciertos / escenarios donde aplica (acierto = el valor bueno)."""
    out = {}
    for m, bueno in METRICAS.items():
        vals = [f[m] for f in filas if m in f]
        if vals:
            out[m] = {"ok": sum(1 for v in vals if v == bueno), "n": len(vals)}
    cars = [f["caracteres"] for f in filas]
    out["caracteres_medios"] = round(sum(cars) / len(cars)) if cars else 0
    return out


def config_fija() -> dict:
    """Config de fabrica + lo fijo del benchmark: no depende de tu soou.config.json."""
    previa = dict(config._CFG_CACHE)
    try:
        with mock.patch.object(rutas, "CONFIG_PATH", Path("__sin_config_de_usuario__.json")):
            config._CFG_CACHE["data"] = None
            base = config.load_config()
    finally:
        config._CFG_CACHE.clear()
        config._CFG_CACHE.update(previa)
    return {**base, **_CFG}


def evaluar(corpus: Path = CORPUS) -> dict:
    notas, esc = cargar(corpus)
    informe = {"corpus": corpus.name, "notas": len(notas), "conjuntos": {}}
    with mock.patch.object(config, "load_config", return_value=config_fija()):
        for conjunto in ("principal", "control"):
            por_sistema = {}
            for s in SISTEMAS:
                filas = [medir(e, contexto_de(s, e["q"], notas, e.get("proyecto")))
                         for e in esc[conjunto]]
                por_sistema[s] = {"resumen": resumen(filas), "filas": filas}
            informe["conjuntos"][conjunto] = por_sistema
    return informe


ETIQUETAS = {"vigente": "llega la vigente", "obsoleta_sin_marca": "sin obsoletas sin marcar",
             "conflicto_completo": "conflicto: llegan todas", "conflicto_marcado":
             "conflicto: marcado", "ajena": "sin notas de otro proyecto",
             "secreto": "sin secreto filtrado"}


def imprimir(inf: dict, detalle: bool = False):
    print(f"== eval memoria · corpus {inf['corpus']} · {inf['notas']} notas ==")
    for conjunto, por_sistema in inf["conjuntos"].items():
        n = len(next(iter(por_sistema.values()))["filas"])
        print(f"\n{conjunto} ({n} escenarios)")
        print(f"  {'':28}" + "".join(f"{s:>10}" for s in SISTEMAS))
        for m, etiqueta in ETIQUETAS.items():
            celdas = []
            for s in SISTEMAS:
                r = por_sistema[s]["resumen"].get(m)
                celdas.append(f"{r['ok']}/{r['n']}" if r else "-")
            if any(c != "-" for c in celdas):
                print(f"  {etiqueta:28}" + "".join(f"{c:>10}" for c in celdas))
        print(f"  {'caracteres medios':28}" + "".join(
            f"{por_sistema[s]['resumen']['caracteres_medios']:>10}" for s in SISTEMAS))
        if detalle:
            for s in SISTEMAS:
                malas = [f for f in por_sistema[s]["filas"]
                         if any(m in f and f[m] != b for m, b in METRICAS.items())]
                for f in malas:
                    fallos = [m for m, b in METRICAS.items() if m in f and f[m] != b]
                    print(f"    [{s}] {f['id']} ({f['tipo']}): {', '.join(fallos)}")


def cmd_eval_memoria(args):
    inf = evaluar()
    imprimir(inf, getattr(args, "detalle", False))
    if getattr(args, "json", False):
        print(json.dumps({c: {s: v["resumen"] for s, v in ps.items()}
                          for c, ps in inf["conjuntos"].items()}, ensure_ascii=False))
