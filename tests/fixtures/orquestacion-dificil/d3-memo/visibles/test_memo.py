import unittest

from memo import memoizar


class T(unittest.TestCase):
    def test_ejemplo_del_enunciado(self):
        llamadas = []

        @memoizar
        def f(a, b):
            llamadas.append((a, b))
            return a - b

        self.assertEqual(f(1, 2), -1)
        self.assertEqual(f(1, b=2), -1)
        self.assertEqual(f(b=2, a=1), -1)
        self.assertEqual(len(llamadas), 1)

    def test_llamadas_distintas(self):
        @memoizar
        def g(a, b):
            return a - b

        self.assertEqual(g(5, 3), 2)
        self.assertEqual(g(3, 5), -2)

    def test_cache_clear(self):
        @memoizar
        def h(x):
            return x * 2

        h(1)
        h.cache_clear()
        self.assertEqual(h(1), 2)


if __name__ == "__main__":
    unittest.main()
