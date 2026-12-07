import unittest
from stats import promedio
class T(unittest.TestCase):
    def test_vacia(self):
        self.assertEqual(promedio([]), 0.0)
    def test_normal(self):
        self.assertEqual(promedio([1, 2, 3, 4]), 2.5)
