"""Deteccion de notas obsoletas por hash de contenido (src_hash) en lugar de mtime.

Se prueba sobre todo lo que NO debe pasar: que un touch sin cambios marque la
nota, que una fuente ausente cuente como cambio, que la migracion selle una nota
obsoleta o pinned, y que una simulacion escriba algo. Sin red y sin agentes."""

import argparse
import contextlib
import hashlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
import soou  # noqa: E402
from soou_core import contexto, destilado, indice, rutas  # noqa: E402

NOMBRES = ("ROOT", "WIKI", "SOURCES", "SESSIONS", "DB_PATH", "CONFIG_PATH")
BASE = 1_700_000_000          # mtime fijo y anterior a "ahora"


class _Datos(unittest.TestCase):
    """Datos en <tmp>/data; las fuentes de proyecto en <tmp>/proj (ROOT.parent)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.previos = {n: getattr(rutas, n) for n in NOMBRES}
        datos = self.tmp / "data"
        rutas.ROOT, rutas.WIKI, rutas.SOURCES = datos, datos / "wiki", datos / "sources"
        rutas.SESSIONS, rutas.DB_PATH = datos / "sessions" / "raw", datos / "soou.db"
        rutas.CONFIG_PATH = datos / "soou.config.json"
        (rutas.WIKI / "code").mkdir(parents=True)
        (self.tmp / "proj").mkdir()

    def tearDown(self):
        for n, v in self.previos.items():
            setattr(rutas, n, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fuente(self, nombre, contenido, mtime=BASE):
        f = self.tmp / "proj" / nombre
        f.write_bytes(contenido)
        os.utime(f, (mtime, mtime))
        return f

    def touch(self, f, mtime=BASE + 1000):
        os.utime(f, (mtime, mtime))

    def nota(self, nombre, fuentes, src_mtime=BASE, src_hash=None, pinned="false",
             src_hashes=None):
        lineas = ["---", f"name: {nombre}", "area: code", "type: doc",
                  "sources: [" + ", ".join(f"proj/{f}" for f in fuentes) + "]"]
        if src_mtime is not None:
            lineas.append(f"src_mtime: {src_mtime}")
        if src_hash:
            lineas.append(f"src_hash: {src_hash}")
        if src_hashes:
            lineas.append("src_hashes: [" + ", ".join(src_hashes) + "]")
        lineas += [f"pinned: {pinned}", "updated: 2026-12-01", "---", "", "# cuerpo", ""]
        p = rutas.WIKI / "code" / f"{nombre}.md"
        p.write_text("\n".join(lineas), encoding="utf-8")
        return p

    def leer(self, p):
        return indice.parse_note(p)

    @staticmethod
    def sha(*partes):
        return hashlib.sha256(b"".join(partes)).hexdigest()


class CalculoTests(_Datos):
    def test_concatena_en_orden(self):
        a, b = self.fuente("a.md", b"uno"), self.fuente("b.md", b"dos")
        self.assertEqual(indice.calcular_src_hash([a, b]), self.sha(b"uno", b"dos"))
        self.assertNotEqual(indice.calcular_src_hash([b, a]), indice.calcular_src_hash([a, b]))

    def test_sin_fuentes_o_con_una_ausente_no_hay_hash(self):
        a = self.fuente("a.md", b"uno")
        self.assertIsNone(indice.calcular_src_hash([]))
        self.assertIsNone(indice.calcular_src_hash([a, self.tmp / "proj" / "no.md"]))


class ObsoletaTests(_Datos):
    def test_touch_sin_cambio_de_contenido_no_es_obsoleta(self):
        f = self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"], src_hash=self.sha(b"hola"))
        self.touch(f)
        self.assertFalse(indice.is_stale(self.leer(p)))

    def test_cambio_de_contenido_si_es_obsoleta(self):
        f = self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"], src_hash=self.sha(b"hola"))
        f.write_bytes(b"chau")
        os.utime(f, (BASE, BASE))          # aunque el mtime no avance
        self.assertTrue(indice.is_stale(self.leer(p)))

    def test_sin_src_hash_conserva_el_criterio_por_mtime(self):
        f = self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"])
        self.assertFalse(indice.is_stale(self.leer(p)))
        self.touch(f)
        self.assertTrue(indice.is_stale(self.leer(p)), "un touch si cuenta sin hash")

    def test_sin_src_hash_ni_src_mtime_no_es_obsoleta(self):
        f = self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"], src_mtime=None)
        self.touch(f)
        self.assertFalse(indice.is_stale(self.leer(p)))

    def test_fuente_ausente_no_cuenta_como_cambio(self):
        f = self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"], src_hash=self.sha(b"hola"))
        f.unlink()
        self.assertFalse(indice.is_stale(self.leer(p)))


class VariasFuentesTests(_Datos):
    def setUp(self):
        super().setUp()
        self.a = self.fuente("a.md", b"uno")
        self.b = self.fuente("b.md", b"dos")
        self.p = self.nota("n", ["a.md", "b.md"], src_hash=self.sha(b"uno", b"dos"),
                           src_hashes=[self.sha(b"uno"), self.sha(b"dos")])

    def test_touch_de_todas_sin_cambio_no_es_obsoleta(self):
        self.touch(self.a)
        self.touch(self.b)
        self.assertFalse(indice.is_stale(self.leer(self.p)))

    def test_cambio_en_una_si_es_obsoleta(self):
        self.b.write_bytes(b"tres")
        self.assertTrue(indice.is_stale(self.leer(self.p)))

    def test_falta_una_y_la_otra_no_cambio(self):
        self.b.unlink()
        self.assertFalse(indice.is_stale(self.leer(self.p)))
        self.touch(self.a, BASE)            # mtime igual al registrado
        self.assertFalse(indice.is_stale(self.leer(self.p)))

    def test_falta_una_y_la_otra_cambio_se_juzga_por_su_hash(self):
        # con un hash por fuente, la que existe se compara por contenido aunque
        # falte la otra; el mtime ya no decide nada
        self.b.unlink()
        self.a.write_bytes(b"otro")
        os.utime(self.a, (BASE, BASE))
        self.assertTrue(indice.is_stale(self.leer(self.p)))

    def test_falta_una_y_tocan_la_otra_sin_cambio_no_es_obsoleta(self):
        # hallazgo de la revision cruzada: antes caia al mtime y un touch la marcaba
        self.b.unlink()
        self.touch(self.a)
        self.assertFalse(indice.is_stale(self.leer(self.p)))
        solo_concat = self.nota("c", ["a.md", "b.md"], src_hash=self.sha(b"uno", b"dos"))
        self.assertFalse(indice.is_stale(self.leer(solo_concat)),
                         "sin hash por fuente no se puede afirmar un cambio: no se marca")

    def test_sellar_varias_fuentes_guarda_un_hash_por_fuente(self):
        n = self.nota("v", ["a.md", "b.md"])
        indice.sellar_hashes(aplicar=True)
        meta = self.leer(n)["meta"]
        self.assertEqual(meta["src_hashes"], f"[{self.sha(b'uno')}, {self.sha(b'dos')}]")
        self.b.unlink()
        self.touch(self.a)
        self.assertFalse(indice.is_stale(self.leer(n)))

    def test_falta_una_sin_src_mtime_no_es_obsoleta(self):
        p = self.nota("m", ["a.md", "b.md"], src_mtime=None, src_hash=self.sha(b"uno", b"dos"))
        self.b.unlink()
        self.touch(self.a)
        self.assertFalse(indice.is_stale(self.leer(p)))


class SelladoTests(_Datos):
    def contenidos(self):
        return {p: p.read_bytes() for p in rutas.WIKI.rglob("*.md")}

    def test_simulacion_no_escribe_nada(self):
        self.fuente("a.md", b"hola")
        self.nota("n", ["a.md"])
        antes = self.contenidos()
        self.assertEqual([c[0] for c in indice.sellar_hashes(aplicar=False)], ["n"])
        self.assertEqual(self.contenidos(), antes)

    def test_sella_la_vigente_y_luego_un_touch_no_la_marca(self):
        f = self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"])
        self.assertEqual(indice.sellar_hashes(aplicar=True), [("n", self.sha(b"hola"))])
        n = self.leer(p)
        self.assertEqual(n["meta"]["src_hash"], self.sha(b"hola"))
        self.assertEqual(n["meta"]["src_mtime"], str(BASE), "conserva src_mtime")
        self.assertTrue(n["body"].startswith("# cuerpo"))
        self.touch(f)
        self.assertFalse(indice.is_stale(self.leer(p)))
        self.assertEqual(indice.sellar_hashes(aplicar=True), [], "idempotente")

    def test_nunca_sella_una_nota_obsoleta(self):
        f = self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"])
        f.write_bytes(b"cambiada")
        self.touch(f)
        antes = p.read_bytes()
        self.assertEqual(indice.sellar_hashes(aplicar=True), [])
        self.assertEqual(p.read_bytes(), antes)
        self.assertTrue(indice.is_stale(self.leer(p)), "sigue obsoleta")

    def test_nunca_toca_una_nota_pinned(self):
        self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"], pinned="true")
        antes = p.read_bytes()
        self.assertEqual(indice.sellar_hashes(aplicar=True), [])
        self.assertEqual(p.read_bytes(), antes)

    def test_no_sella_si_falta_una_fuente_o_no_hay_src_mtime(self):
        self.fuente("a.md", b"hola")
        sin_fuente = self.nota("n", ["a.md", "no-existe.md"])
        sin_base = self.nota("m", ["a.md"], src_mtime=None)
        antes = (sin_fuente.read_bytes(), sin_base.read_bytes())
        self.assertEqual(indice.sellar_hashes(aplicar=True), [])
        self.assertEqual((sin_fuente.read_bytes(), sin_base.read_bytes()), antes)

    def test_provenance_sin_apply_no_escribe_y_con_apply_sella(self):
        self.fuente("a.md", b"hola")
        p = self.nota("n", ["a.md"])
        antes = self.contenidos()
        with contextlib.redirect_stdout(io.StringIO()) as salida:
            destilado.cmd_provenance(argparse.Namespace(apply=False))
        self.assertEqual(self.contenidos(), antes)
        self.assertIn("se sellarian", salida.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            destilado.cmd_provenance(argparse.Namespace(apply=True))
        self.assertEqual(self.leer(p)["meta"]["src_hash"], self.sha(b"hola"))

    def test_lint_avisa_las_sellables_sin_escribir(self):
        self.fuente("a.md", b"hola")
        self.nota("n", ["a.md"])
        antes = self.contenidos()
        with contextlib.redirect_stdout(io.StringIO()) as salida:
            soou.cmd_lint(argparse.Namespace())
        self.assertIn("Sin src_hash", salida.getvalue())
        self.assertIn("soou provenance --apply", salida.getvalue())
        self.assertEqual(self.contenidos(), antes)


class EscrituraTests(_Datos):
    def test_scan_guarda_src_hash_y_src_mtime(self):
        repo = self.tmp / "proyectos" / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "README.md").write_bytes(b"# Repo\n\ntexto\n")
        with contextlib.redirect_stdout(io.StringIO()):
            soou.cmd_scan(argparse.Namespace(root=str(repo.parent), force=False))
        notas = [indice.parse_note(p) for p in rutas.WIKI.rglob("*.md")]
        doc = next(n for n in notas if n["meta"].get("type") == "doc")
        self.assertEqual(doc["meta"]["src_hash"], self.sha(b"# Repo\n\ntexto\n"))
        self.assertTrue(doc["meta"]["src_mtime"].isdigit())
        # hallazgo de la revision cruzada: con --root fuera de la carpeta por
        # defecto la fuente no se resolvia y los cambios nunca se detectaban
        (repo / "README.md").write_bytes(b"# Repo\n\notro\n")
        self.assertTrue(indice.is_stale(doc))
        proy = next(n for n in notas if n["meta"].get("type") == "project")
        self.assertEqual(contexto.proyecto_de(repo, notas)[0]["name"], proy["name"],
                         "la nota de proyecto sigue mapeando su carpeta")

    def test_ingest_guarda_src_hash_y_detecta_cambios_de_contenido(self):
        origen = self.fuente("doc.md", b"contenido")
        with contextlib.redirect_stdout(io.StringIO()):
            soou.cmd_ingest(argparse.Namespace(file=str(origen), area="code", title="Doc"))
        p = rutas.WIKI / "code" / "doc.md"
        n = self.leer(p)
        self.assertEqual(n["meta"]["src_hash"], self.sha(b"contenido"))
        self.assertIn("src_mtime", n["meta"])
        copia = rutas.SOURCES / "code" / "doc.md"
        self.touch(copia, int(copia.stat().st_mtime) + 1000)
        self.assertFalse(indice.is_stale(n), "touch de la copia: sin cambio")
        copia.write_bytes(b"otro")
        self.assertTrue(indice.is_stale(n), "la fuente de ingest se resuelve bajo ROOT")


if __name__ == "__main__":
    unittest.main()
