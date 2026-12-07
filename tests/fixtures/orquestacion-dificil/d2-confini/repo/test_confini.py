import unittest

from confini import cargar


class T(unittest.TestCase):
    def test_basico(self):
        self.assertEqual(cargar("[a]\nx = 1\n# nada\n[b]\ny=2"), {"a": {"x": "1"}, "b": {"y": "2"}})

    def test_error(self):
        with self.assertRaises(ValueError):
            cargar("x = 1")
