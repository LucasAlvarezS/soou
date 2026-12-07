import unittest
from texto import es_palindromo
class T(unittest.TestCase):
    def test_si(self):
        for s in ("Anita lava la tina", "Dábale arroz a la zorra el abad", "¿Acaso hubo búhos acá?", ""):
            self.assertTrue(es_palindromo(s), s)
    def test_no(self):
        for s in ("hola", "palindromo", "ab"):
            self.assertFalse(es_palindromo(s), s)
