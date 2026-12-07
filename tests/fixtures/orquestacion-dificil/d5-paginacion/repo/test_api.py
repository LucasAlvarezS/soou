import unittest

from api import listar


class T(unittest.TestCase):
    def test_primera_pagina(self):
        db = [{"id": i, "creado": f"2026-01-01T00:00:{i:02d}"} for i in range(5)]
        filas, _ = listar(db, limite=2)
        self.assertEqual([f["id"] for f in filas], [0, 1])
