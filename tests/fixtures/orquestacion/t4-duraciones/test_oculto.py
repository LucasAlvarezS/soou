import unittest
from tiempo import a_segundos
class T(unittest.TestCase):
    def test_validas(self):
        casos = {"1h30m15s": 5415, "45m": 2700, "2h": 7200, "90s": 90, "1h5s": 3605}
        for t, s in casos.items():
            self.assertEqual(a_segundos(t), s, t)
    def test_invalidas(self):
        for t in ("", "1x", "h", "10", "m5", "1h1h"):
            with self.assertRaises(ValueError, msg=t):
                a_segundos(t)
