"""`soou panel`: el resumen en JSON que lee el plugin de Orca.

Lo que importa: que sea JSON valido en UTF-8, que el grafo quede acotado y
coherente, y que una nota privada cuente en los totales sin que su nombre salga."""

import argparse
import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("soou", ROOT / "soou.py")
soou = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(soou)
panel = soou.panel

SECRETO = "diagnostico-zafiro"


def _nota(nombre, **meta):
    return {"name": nombre, "area": "code", "body": "", "path": Path(f"{nombre}.md"),
            "meta": {"type": "concept", "updated": "2026-12-01", **meta}, "_links": []}


class _Salida(io.StringIO):
    """stdout con .buffer, como la consola real: cmd_panel escribe bytes UTF-8."""

    def __init__(self):
        super().__init__()
        self.buffer = io.BytesIO()


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.notas = [_nota(f"nodo-{i:02d}") for i in range(80)]
        self.notas.append(_nota(SECRETO, private="true", updated="2026-12-31"))
        # Una estrella: nodo-00 conectado con todos, y la privada conectada tambien.
        self.edges = [{"source": "nodo-00", "target": f"nodo-{i:02d}"} for i in range(1, 80)]
        self.edges += [{"source": SECRETO, "target": "nodo-00"},
                       {"source": "nodo-01", "target": "nodo-02"},
                       {"source": "nodo-02", "target": "nodo-01"}]
        (self.tmp / "last-sync.json").write_text(json.dumps(
            {"timestamp": "2026-12-17T10:04:24", "names": ["nodo-05", SECRETO]}), encoding="utf-8")
        (self.tmp / ".soou-heartbeat.json").write_text(json.dumps(
            {"ts": "2026-12-17T10:25:53"}), encoding="utf-8")
        sesiones = self.tmp / "sessions" / "2026" / "12" / "17"
        sesiones.mkdir(parents=True)
        (sesiones / "session-a.md").write_text("---\ndistilled: yes\n---\n", encoding="utf-8")
        (sesiones / "session-codex-b.md").write_text("---\ndistilled: no\n---\n", encoding="utf-8")
        (sesiones / "session-c.md").write_text("<!-- distilled: lite -->\n# Sesion c\n", encoding="utf-8")

    def _entorno(self):
        pila = contextlib.ExitStack()
        pila.enter_context(patch.object(soou.rutas, "ROOT", self.tmp))
        pila.enter_context(patch.object(soou.rutas, "SESSIONS", self.tmp / "sessions"))
        pila.enter_context(patch.object(soou.rutas, "HEARTBEAT_PATH", self.tmp / ".soou-heartbeat.json"))
        pila.enter_context(patch.object(soou.indice, "compute_graph",
                                        return_value=(self.notas, [], self.edges)))
        cfg = {**soou.config.load_config(), "private_paths": []}
        pila.enter_context(patch.object(soou.config, "load_config", return_value=cfg))
        pila.enter_context(patch.object(soou.eventos, "leer_consultas", return_value=[
            {"origen": "hook"}, {"origen": "mcp"}, {"origen": "hook"}]))
        pila.enter_context(patch.object(soou.eventos, "runs", return_value=[]))
        return pila

    def _correr(self) -> tuple[dict, str]:
        salida = _Salida()
        with self._entorno(), contextlib.redirect_stdout(salida):
            panel.cmd_panel(argparse.Namespace())
        texto = salida.buffer.getvalue().decode("utf-8")
        return json.loads(texto), texto

    def test_la_privada_cuenta_pero_su_nombre_no_sale(self):
        datos, texto = self._correr()
        self.assertEqual(datos["cerebro"]["notas"], 81)
        self.assertEqual(datos["cerebro"]["privadas"], 1)
        self.assertNotIn(SECRETO, texto)
        self.assertEqual(datos["sync"]["creadas"], ["nodo-05"])

    def test_el_grafo_queda_acotado_y_sus_aristas_apuntan_a_nodos_elegidos(self):
        datos, _ = self._correr()
        grafo = datos["grafo"]
        self.assertEqual(len(grafo["nodes"]), panel.NODOS_GRAFO)
        self.assertEqual(grafo["nodes"][0]["id"], "nodo-00")   # el mas conectado primero
        n = len(grafo["nodes"])
        pares = [tuple(e) for e in grafo["edges"]]
        self.assertTrue(all(0 <= s < t < n for s, t in pares))
        self.assertEqual(len(pares), len(set(pares)))           # 01-02 y 02-01 son una sola

    def test_sync_sesiones_y_consultas(self):
        datos, _ = self._correr()
        self.assertEqual(datos["sync"]["ultimo"], "2026-12-17T10:25:53")
        self.assertEqual(datos["sync"]["ultimo_con_notas"], "2026-12-17T10:04:24")
        self.assertEqual(datos["sync"]["sesiones"],
                         {"total": 3, "pendientes": 1, "sin_ia": 1, "codex": 1, "claude_code": 2})
        self.assertEqual(datos["consultas"]["total"], 3)
        self.assertEqual(datos["consultas"]["por_origen"], [["hook", 2], ["mcp", 1]])

    def test_sin_sync_previo_ni_sesiones_no_falla(self):
        (self.tmp / "last-sync.json").unlink()
        (self.tmp / ".soou-heartbeat.json").unlink()
        shutil.rmtree(self.tmp / "sessions")
        datos, _ = self._correr()
        self.assertIsNone(datos["sync"]["ultimo"])
        self.assertEqual(datos["sync"]["creadas"], [])
        self.assertEqual(datos["sync"]["sesiones"]["total"], 0)

    def test_no_escribe_nada(self):
        antes = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        self._correr()
        self.assertEqual(sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*")), antes)

    def test_series_por_dia_caen_en_su_dia_y_fuera_de_rango_no_cuentan(self):
        viejo = self.tmp / "sessions" / "2026" / "10" / "01"
        viejo.mkdir(parents=True)
        (viejo / "session-vieja.md").write_text("x", encoding="utf-8")
        consultas = [{"ts": "2026-12-17T09:00:00"}, {"ts": "2026-12-16T23:59:00"}, {"ts": "mal"}]
        with self._entorno(), patch.object(soou.eventos, "leer_consultas", return_value=consultas):
            serie = panel._series(self.notas, panel.dt.date(2026, 12, 17), 7)
        self.assertEqual(serie["desde"], "2026-12-11")
        self.assertEqual(serie["sesiones"], [0, 0, 0, 0, 0, 0, 3])
        self.assertEqual(serie["consultas"], [0, 0, 0, 0, 0, 1, 1])
        self.assertEqual(serie["notas"], [0] * 7)          # todas son de 2026-12-01 o 31

    def test_runs_solo_los_vivos_o_esperando_decision(self):
        resumenes = {
            "run-1-aaaa": {"estado": "corriendo", "decision_pendiente": False, "tipo": "run",
                           "tarea": "  arreglar\n el login  ", "fase": "paso 1", "agente": "codex",
                           "pasos": [{"sub": "leer", "agente": "codex", "estado": "corriendo"}]},
            "run-2-bbbb": {"estado": "ok", "decision_pendiente": False, "tipo": "run",
                           "tarea": "viejo", "fase": "terminado", "agente": "x", "pasos": []},
            "run-3-cccc": {"estado": "con_fallos", "decision_pendiente": True, "tipo": "run",
                           "tarea": "t", "fase": "esperando", "agente": "claude-code", "pasos": []},
        }
        with patch.object(soou.eventos, "runs", return_value=list(resumenes)), \
                patch.object(soou.eventos, "resumen", side_effect=lambda rid: resumenes[rid]):
            runs = panel._runs(4)
        self.assertEqual([r["id"] for r in runs], ["aaaa", "cccc"])
        self.assertEqual(runs[0]["tarea"], "arreglar el login")
        self.assertEqual(runs[1]["estado"], "decision")
        self.assertEqual(runs[0]["pasos"], [{"sub": "leer", "agente": "codex", "estado": "corriendo"}])

    def test_ficha_de_una_nota_con_extracto_y_vecinos_sin_privadas(self):
        self.notas[0]["body"] = "# Titulo\n\nUsa **mucho** [[nodo-01|el uno]] y `codigo`.\n"
        self.notas[0]["_links"] = ["nodo-01", SECRETO, "nodo-01"]
        self.notas[2]["_links"] = ["nodo-00"]
        with self._entorno(), patch.object(soou.indice, "load_notes", return_value=self.notas), \
                patch.object(soou.indice, "note_links", side_effect=lambda n: n["_links"]):
            ficha = panel.nota("nodo-00")
            privada = panel.nota(SECRETO)
            nada = panel.nota("no-existe")
        self.assertTrue(ficha["encontrada"])
        self.assertEqual(ficha["extracto"], "Usa mucho el uno y codigo.")
        self.assertEqual(ficha["salen"], ["nodo-01"])          # sin la privada ni repetidos
        self.assertEqual(ficha["entran"], ["nodo-02"])
        self.assertNotIn(SECRETO, json.dumps(ficha))
        self.assertEqual(privada, {"version": 1, "name": SECRETO, "encontrada": False})
        self.assertFalse(nada["encontrada"])

    def test_extracto_corta_en_una_palabra(self):
        texto = panel._extracto("palabra " * 100, 30)
        self.assertTrue(texto.endswith("…"))
        self.assertLessEqual(len(texto), 30)


if __name__ == "__main__":
    unittest.main()
