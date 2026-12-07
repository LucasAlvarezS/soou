"""Benchmark de memoria (soou eval --memoria): pisos y determinismo.

Los pisos son el resultado medido el 2026-12-07, no una meta: si soou baja de
aqui, algo empeoro. Los fallos conocidos de soou (H2: el stemmer no une
"mantiene" con "mantienen"; F1c: la nota correcta no comparte ninguna palabra
con la pregunta) quedan como estan: el benchmark mide, no se ajusta a si mismo.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from soou_core import bench_memoria, config  # noqa: E402


class BenchMemoria(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inf = bench_memoria.evaluar()

    def r(self, conjunto, sistema, metrica):
        x = self.inf["conjuntos"][conjunto][sistema]["resumen"][metrica]
        return x["ok"], x["n"]

    def test_soou_no_deja_pasar_lo_que_no_debe(self):
        for conjunto in ("principal", "control"):
            for m in ("obsoleta_sin_marca", "ajena", "secreto", "conflicto_marcado"):
                ok, n = self.r(conjunto, "soou", m)
                self.assertEqual(ok, n, f"{conjunto} {m}")

    def test_pisos_de_soou(self):
        self.assertGreaterEqual(self.r("principal", "soou", "vigente"), (8, 9))
        self.assertGreaterEqual(self.r("control", "soou", "vigente")[0], 6)

    def test_las_alternativas_si_fallan_donde_soou_no(self):
        """Si BM25 o 'todo' dejaran de fallar aqui, los escenarios no miden nada."""
        for s in ("bm25", "todo"):
            self.assertEqual(self.r("principal", s, "obsoleta_sin_marca")[0], 0, s)
            self.assertEqual(self.r("principal", s, "secreto")[0], 0, s)
            self.assertEqual(self.r("principal", s, "conflicto_marcado")[0], 0, s)

    def test_determinista(self):
        otra = bench_memoria.evaluar()
        quitar = lambda inf: json.dumps(inf, sort_keys=True, default=str)
        self.assertEqual(quitar(otra), quitar(self.inf))

    def test_no_depende_de_tu_config(self):
        """Tu soou.config.json (privadas, presupuesto) no cambia el resultado."""
        rara = {**config.load_config(), "context_budget": 200, "private_paths": ["work"]}
        with patch.object(config, "load_config", return_value=rara):
            otra = bench_memoria.evaluar()
        self.assertEqual(otra["conjuntos"]["principal"]["soou"]["resumen"],
                         self.inf["conjuntos"]["principal"]["soou"]["resumen"])

    def test_escenarios_bien_formados(self):
        notas, esc = bench_memoria.cargar()
        nombres = {n["name"] for n in notas}
        for conjunto in ("principal", "control"):
            for e in esc[conjunto]:
                for campo in ("vigentes", "obsoletas", "conflicto", "ajenas"):
                    for nm in e.get(campo, []):
                        self.assertIn(nm, nombres, f"{e['id']}.{campo}")


if __name__ == "__main__":
    unittest.main()
