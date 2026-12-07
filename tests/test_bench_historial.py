"""Reporte del historial real (soou eval --historial), con trazas y eventos sinteticos."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from soou_core import bench_historial, eventos, sesiones  # noqa: E402


class Historial(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = patch.object(sesiones, "_runs_dir", return_value=self.tmp)
        self.p.start()
        self.addCleanup(self.p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        filas = []
        for i in range(4):
            filas.append({"ts": f"2026-12-0{i + 1}T10:00:00", "gen_ai.operation.name": "execute_step",
                          "gen_ai.agent.name": "a", "soou.mode": "run-write",
                          "soou.status": "ok" if i < 3 else "error",
                          "soou.error_code": None if i < 3 else "E_NO_PUDO",
                          "duration_ms": 1000 * (i + 1), "soou.cost_usd": 0.5})
        filas.append({"ts": "2026-12-05T10:00:00", "gen_ai.operation.name": "execute_step",
                      "soou.mode": "eval", "soou.status": "ok"})          # benchmark: fuera
        (self.tmp / "trazas.jsonl").write_text("\n".join(json.dumps(f) for f in filas),
                                               encoding="utf-8")
        for rid, decision in (("run-1", "aceptado"), ("run-2", "descartado")):
            eventos.emitir(rid, "run_inicio", tarea="t")
            eventos.emitir(rid, "worktree", rama="r", wt="w", root="x")
            eventos.emitir(rid, "agente_fin", agente="a", ok=True, uso={"costo_usd": 0.25})
            eventos.emitir(rid, "validacion", veredicto="funcional")
            eventos.emitir(rid, "run_fin", estado="ok", decision_pendiente=True)
            eventos.emitir(rid, "decision", accion=decision)

    def test_separa_benchmarks_y_cuenta_exito_costo_y_errores(self):
        inf = bench_historial.evaluar()
        self.assertEqual(inf["trazas_reales"], 4)
        m = inf["por_modo"]["run-write"]
        self.assertEqual((m["ok"], m["intentos"]), (3, 4))
        self.assertEqual(m["errores"], {"E_NO_PUDO": 1})
        self.assertEqual(m["costo_usd"], 2.0)
        self.assertNotIn("eval", inf["por_modo"])

    def test_decisiones_y_costo_por_run(self):
        r = bench_historial.evaluar()["por_run"]
        self.assertEqual(r["runs"], 2)
        self.assertEqual(r["aceptados_de_decididos"], (1, 2))
        self.assertEqual(r["costo_total_usd"], 0.5)

    def test_avisa_cuando_hay_pocos_datos(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bench_historial.imprimir(bench_historial.evaluar())
        self.assertIn("pocos datos", out.getvalue())
        self.assertIn("no prueban como rinde soou", out.getvalue())


if __name__ == "__main__":
    unittest.main()
