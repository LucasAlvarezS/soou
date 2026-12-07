import copy
import unittest
from intervalos import fusionar, insertar
class T(unittest.TestCase):
    def test_fusionar(self):
        self.assertEqual(fusionar([[8, 10], [1, 3], [2, 6], [15, 18]]), [[1, 6], [8, 10], [15, 18]])
        self.assertEqual(fusionar([[1, 2], [2, 3]]), [[1, 3]])
        self.assertEqual(fusionar([]), [])
    def test_insertar(self):
        self.assertEqual(insertar([[1, 2], [3, 5], [6, 7], [8, 10]], [4, 8]), [[1, 2], [3, 10]])
        self.assertEqual(insertar([], [5, 7]), [[5, 7]])
        self.assertEqual(insertar([[1, 5]], [6, 8]), [[1, 5], [6, 8]])
    def test_no_modifica(self):
        a = [[3, 4], [1, 2]]
        b = copy.deepcopy(a)
        fusionar(a); insertar(b, [0, 9])
        self.assertEqual(a, [[3, 4], [1, 2]])
