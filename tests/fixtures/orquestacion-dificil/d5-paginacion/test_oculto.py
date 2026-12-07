import unittest
from api import listar
def fila(i, t):
    return {"id": i, "creado": f"2026-01-01T00:00:{t:02d}"}
class T(unittest.TestCase):
    def recorrer(self, db, limite, insertar=None):
        vistos, cursor, n = [], None, 0
        while True:
            filas, cursor = listar(db, cursor, limite)
            vistos += [f["id"] for f in filas]
            n += 1
            if insertar and n == 1:
                insertar(db)
            if cursor is None:
                return vistos
            self.assertLess(n, 100)
    def test_orden_y_fin(self):
        db = [fila(3, 5), fila(1, 1), fila(2, 1), fila(4, 9)]
        self.assertEqual(self.recorrer(db, 2), [1, 2, 3, 4])
        self.assertEqual(listar([], None, 5), ([], None))
    def test_insertar_en_el_medio_no_repite_ni_salta(self):
        db = [fila(i, i) for i in range(1, 11)]
        def insertar(db):
            db.append(fila(100, 0)); db.append(fila(101, 3)); db.append(fila(102, 59))
        vistos = self.recorrer(db, 3, insertar)
        originales = list(range(1, 11))
        self.assertEqual([v for v in vistos if v in originales], originales)
        self.assertEqual(len(vistos), len(set(vistos)))
    def test_empates_de_fecha(self):
        db = [fila(i, 1) for i in range(7, 0, -1)]
        self.assertEqual(self.recorrer(db, 2), [1, 2, 3, 4, 5, 6, 7])
    def test_errores(self):
        with self.assertRaises(ValueError):
            listar([fila(1, 1)], "esto-no-es-un-cursor", 2)
        with self.assertRaises(ValueError):
            listar([fila(1, 1)], None, 0)
