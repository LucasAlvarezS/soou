import unittest
from confini import cargar
class T(unittest.TestCase):
    def test_herencia_encadenada_y_desordenada(self):
        c = cargar("[c : b]\nz = 3\n[a]\nx = 1\ny = 1\n[b : a]\ny = 2")
        self.assertEqual(c["c"], {"x": "1", "y": "2", "z": "3"})
        self.assertEqual(c["b"], {"x": "1", "y": "2"})
    def test_interpolacion(self):
        c = cargar("[db]\nhost = h\nport = 5432\nurl = ${host}:${port}\n[app]\ndsn = pg://${db.url}/x")
        self.assertEqual(c["db"]["url"], "h:5432")
        self.assertEqual(c["app"]["dsn"], "pg://h:5432/x")
    def test_interpolacion_con_herencia(self):
        c = cargar("[base]\nnombre = n\nsaludo = hola ${nombre}\n[hija : base]\nnombre = m")
        self.assertEqual(c["hija"]["saludo"], "hola m")
        self.assertEqual(c["base"]["saludo"], "hola n")
    def test_errores(self):
        for texto in ("[a : nadie]\nx = 1", "[a]\nx = ${y}", "[a]\nx = ${b.y}",
                      "[a : b]\nx=1\n[b : a]\ny=2", "[a]\nx = ${y}\ny = ${x}"):
            with self.assertRaises(ValueError, msg=texto):
                cargar(texto)
    def test_lo_de_antes_no_cambia(self):
        self.assertEqual(cargar("[a]\nx = 1\n# c\n[b]\ny=2"), {"a": {"x": "1"}, "b": {"y": "2"}})
