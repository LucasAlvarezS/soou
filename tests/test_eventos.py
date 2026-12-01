"""Harness visible: bus de eventos, vista en vivo, recibo, revision y aviso en el
CLI del agente. Ningun test lanza un agente real ni escribe en los datos del
usuario: runs/, log.md y consultas viven en una carpeta temporal."""

import argparse
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
import soou  # noqa: E402
from soou_core import (agentes, config, contrato, ejecutor, eventos, harness,  # noqa: E402
                       rutas, sesiones, visor)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pila = contextlib.ExitStack()
        self.pila.enter_context(patch.object(sesiones, "_runs_dir",
                                             return_value=self.tmp / "runs"))
        self.pila.enter_context(patch.object(config, "load_config", return_value={}))
        self.previo_root = rutas.ROOT
        rutas.ROOT = self.tmp
        eventos._abiertos.clear()

    def tearDown(self):
        self.pila.close()
        rutas.ROOT = self.previo_root
        eventos._abiertos.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)


class BusTests(_Base):
    def _run_basico(self, rid="run-20261201-100000-abcd"):
        eventos.emitir(rid, "run_inicio", tarea="arregla el login", nivel="complex",
                       origen="mcp")
        eventos.emitir(rid, "plan", subtareas=["leer", "editar"])
        eventos.emitir(rid, "paso_inicio", paso="1/2", indice=0, sub="leer")
        eventos.emitir(rid, "contexto", paso="1/2", notas=["a", "b"], usados=900,
                       presupuesto=4000, fuera=1)
        eventos.emitir(rid, "agente_inicio", agente="codex", modelo="m1", intento=0,
                       paso="1/2", indice=0)
        eventos.emitir(rid, "agente_fin", agente="codex", ok=True, estado="completado",
                       uso={"tokens_entrada": 100, "costo_usd": 0.01}, duracion_ms=4000,
                       notas_entregadas=["a", "b"], notas_mencionadas=["a"], indice=0)
        eventos.emitir(rid, "paso_fin", paso="1/2", indice=0, estado="ok")
        return rid

    def test_el_resumen_sale_de_los_eventos(self):
        rid = self._run_basico()
        s = eventos.resumen(rid)
        self.assertEqual((s["tarea"], s["origen"], s["estado"]),
                         ("arregla el login", "mcp", "corriendo"))
        self.assertEqual([p["estado"] for p in s["pasos"]], ["ok", "pendiente"])
        self.assertEqual(s["pasos"][0]["agente"], "codex")
        self.assertEqual(s["uso"], {"tokens_entrada": 100, "costo_usd": 0.01})
        self.assertIn("paso 2/2", eventos.linea_estado(s))

    def test_cierre_con_decision_pendiente_y_decision(self):
        rid = self._run_basico()
        eventos.emitir(rid, "run_fin", estado="ok", decision_pendiente=True,
                       rama="soou/run-x", wt="/w", root="/r")
        s = eventos.resumen(rid)
        self.assertTrue(s["decision_pendiente"])
        self.assertEqual(s["fase"], "esperando tu decision")
        eventos.emitir(rid, "decision", accion="aceptado")
        s = eventos.resumen(rid)
        self.assertFalse(s["decision_pendiente"])
        self.assertEqual(s["decision"], "aceptado")

    def test_un_run_sin_senales_es_interrumpido_no_corriendo(self):
        rid = self._run_basico()
        s = eventos.resumen(rid, ahora=time.time() + eventos.SIN_SENALES_S + 60)
        self.assertEqual(s["estado"], "interrumpido")
        self.assertEqual(eventos.activos(ahora=time.time() + eventos.SIN_SENALES_S + 60), [])

    def test_cerrar_abiertos_no_deja_runs_colgados(self):
        rid = self._run_basico()
        self.assertTrue(eventos.esta_abierto(rid))
        eventos.cerrar_abiertos("cancelado", "Ctrl+C")
        self.assertFalse(eventos.esta_abierto(rid))
        self.assertEqual(eventos.resumen(rid)["estado"], "cancelado")

    def test_buscar_por_sufijo(self):
        rid = self._run_basico()
        self.assertEqual(eventos.buscar("abcd"), rid)
        self.assertIsNone(eventos.buscar("zzzz"))

    def test_un_observador_que_falla_no_tumba_al_emisor(self):
        def roto(_):
            raise RuntimeError("x")
        with eventos.observar(roto):
            self.assertIsNotNone(eventos.emitir("run-1", "latido", seg=1))

    def test_bitacora_con_prefijo_grep_able(self):
        rid = self._run_basico()
        eventos.emitir(rid, "run_fin", estado="ok", rama="soou/run-x")
        texto = eventos.bitacora().read_text(encoding="utf-8")
        linea = [l for l in texto.splitlines() if l.startswith("## [")][-1]
        self.assertRegex(linea, r"^## \[\d{4}-\d\d-\d\d \d\d:\d\d\] run \| ")
        self.assertIn("arregla el login", linea)
        self.assertTrue(str(eventos.bitacora()).startswith(str(self.tmp)))

    def test_consultas_registran_origen_y_notas(self):
        eventos.consulta("hook", "que puerto usa X", ["nota-x"], 300, 1200)
        filas = eventos.leer_consultas()
        self.assertEqual((filas[0]["origen"], filas[0]["notas"]), ("hook", ["nota-x"]))


class AvisoTests(_Base):
    def test_activo_se_muestra_y_terminado_se_anuncia_una_vez(self):
        eventos.emitir("run-a-1111", "run_inicio", tarea="tarea larga", nivel="complex")
        eventos.emitir("run-b-2222", "run_inicio", tarea="otra", nivel="complex")
        eventos.emitir("run-b-2222", "run_fin", estado="ok", decision_pendiente=True,
                       rama="soou/run-b")
        lineas = visor.lineas_aviso()
        self.assertTrue(any("1111" in l and "watch" in l for l in lineas))
        self.assertTrue(any("2222" in l and "review" in l for l in lineas))
        self.assertFalse(any("2222" in l for l in visor.lineas_aviso()))

    def test_la_barra_de_estado_dice_que_se_orquesta(self):
        self.assertEqual(visor.linea_barra(), "soou · sin runs en curso")
        eventos.emitir("run-p-1212", "run_inicio", tarea="x", nivel="complex")
        eventos.emitir("run-p-1212", "run_fin", estado="ok", decision_pendiente=True)
        self.assertIn("1212 espera tu decisión", visor.linea_barra())
        eventos.emitir("run-a-3434", "run_inicio", tarea="migrar la base", nivel="complex")
        eventos.emitir("run-a-3434", "agente_inicio", agente="codex", modelo="m")
        barra = visor.linea_barra()
        self.assertTrue(barra.startswith("soou · orquestando run 3434"), barra)
        self.assertIn("codex", barra)
        crudo = io.BytesIO()
        salida = io.TextIOWrapper(crudo, encoding="cp1252")
        with patch.object(sys, "stdout", salida):
            visor.cmd_statusline(argparse.Namespace())
        self.assertIn("orquestando", crudo.getvalue().decode("utf-8"), "sale en UTF-8")

    def test_el_aviso_del_hook_dice_orquestando(self):
        eventos.emitir("run-a-5656", "run_inicio", tarea="t", nivel="complex")
        self.assertTrue(any(l.startswith("soou · orquestando run 5656")
                            for l in visor.lineas_aviso()))

    def test_linea_de_arranque_del_run(self):
        t = visor.texto_orquestando({"run": "run-x-7878", "tarea": "agrega resta", "nivel": "complex",
                                     "plan": True, "preferido": "claude-code",
                                     "modelo_preferido": "sonnet", "fallback": ["codex"],
                                     "escritura": True})
        self.assertEqual(t, "soou > orquestando «agrega resta» · nivel complex · con plan · "
                            "claude-code·sonnet -> fallback codex · escribe en worktree aparte"
                            " · run 7878")

    def test_un_destilado_terminado_no_se_anuncia(self):
        eventos.emitir("run-d-3333", "run_inicio", tarea="distill", tipo_run="destilado")
        eventos.emitir("run-d-3333", "run_fin", estado="ok")
        self.assertEqual(visor.lineas_aviso(), [])

    def test_el_hook_muestra_runs_aunque_no_haya_notas(self):
        eventos.emitir("run-a-4444", "run_inicio", tarea="migrar la base", nivel="complex")
        with patch.object(soou.indice, "compute_graph", return_value=([], [], [])), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            soou.cmd_recall(argparse.Namespace(text=["algo", "sin", "notas"]))
        d = json.loads(out.getvalue())
        self.assertIn("4444", d["systemMessage"])
        self.assertIn("4444", d["hookSpecificOutput"]["additionalContext"])


class VivoTests(_Base):
    def test_lanzar_entrega_cada_linea_mientras_llega(self):
        vistas = []
        token = agentes.SALIDA_VIVA.set(lambda l, c: vistas.append((c, l)))
        try:
            r = agentes._launch([sys.executable, "-c",
                                 "import sys; print('uno'); print('dos', file=sys.stderr)"])
        finally:
            agentes.SALIDA_VIVA.reset(token)
        self.assertIn(("stdout", "uno"), vistas)
        self.assertIn(("stderr", "dos"), vistas)
        self.assertEqual(r.stdout.strip(), "uno")

    def test_timeout_en_vivo_mata_y_avisa(self):
        token = agentes.SALIDA_VIVA.set(lambda l, c: None)
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                agentes._launch([sys.executable, "-c", "import time; time.sleep(30)"],
                                timeout=1)
        finally:
            agentes.SALIDA_VIVA.reset(token)

    def test_resumir_stream_json_de_claude(self):
        tool = json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": "a/b.py"}}]}})
        self.assertEqual(agentes.resumir_linea(tool), "[Read] a/b.py")
        self.assertEqual(agentes.resumir_linea('{"type": "result"}'), "")
        self.assertEqual(agentes.resumir_linea("texto plano"), "texto plano")

    def test_claude_stream_json_trae_resultado_y_uso_reportado(self):
        salida = "\n".join([
            json.dumps({"type": "system"}),
            json.dumps({"type": "result", "result": "hecho", "is_error": False,
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "total_cost_usd": 0.0123, "num_turns": 2})])
        proc = subprocess.CompletedProcess([], 0, salida, "")
        with patch.object(agentes, "_launch", return_value=proc):
            r = agentes.ClaudeAdapter().run("x")
        self.assertEqual(r["output"], "hecho")
        self.assertEqual(r["uso"], {"tokens_entrada": 10, "tokens_salida": 5,
                                    "costo_usd": 0.0123, "turnos": 2})

    def test_intentar_deja_inicio_salida_fin_y_notas_mencionadas(self):
        ad = agentes.GenericAdapter("eco", sys.executable,
                                    ["-c", "print('uso la nota [[alfa]] y nada mas')"],
                                    lectura="aprobacion_cli")
        req = contrato.TaskRequest(tarea="t", contexto="- [[alfa]] — x\n- [[beta]] — ver [[gama]]",
                                   run_id="run-v-5555", nivel="trivial")
        with patch.object(config, "_budget_reserve", return_value=True), \
                patch.object(config, "_model_for", return_value=None), \
                patch.object(config, "_reasoning_for", return_value=None):
            res = ejecutor.intentar(ad, req)
        self.assertTrue(res.cumple("minimo"))
        tipos = [e["tipo"] for e in eventos.leer("run-v-5555")]
        self.assertEqual(tipos[0], "agente_inicio")
        self.assertIn("salida", tipos)
        fin = [e for e in eventos.leer("run-v-5555") if e["tipo"] == "agente_fin"][0]
        self.assertEqual(fin["notas_entregadas"], ["alfa", "beta"])
        self.assertEqual(fin["notas_mencionadas"], ["alfa"])

    def test_sin_run_id_no_hay_eventos(self):
        ad = agentes.GenericAdapter("eco", sys.executable, ["-c", "print('ok')"],
                                    lectura="aprobacion_cli")
        with patch.object(config, "_budget_reserve", return_value=True), \
                patch.object(config, "_model_for", return_value=None), \
                patch.object(config, "_reasoning_for", return_value=None):
            ejecutor.intentar(ad, contrato.TaskRequest(tarea="t"))
        self.assertEqual(eventos.runs(), [])

    def test_la_vista_en_vivo_no_revienta_con_consola_cp1252(self):
        crudo = io.BytesIO()
        cp = io.TextIOWrapper(crudo, encoding="cp1252")
        with patch.object(sys, "stdout", cp):
            visor.VistaEnVivo()({"tipo": "agente_fin", "run": "run-x-1", "agente": "a",
                                 "ok": True, "duracion_ms": 1000, "uso": {}})
        cp.flush()
        self.assertIn(b"a", crudo.getvalue())


class RevisionTests(_Base):
    def _repo_con_rama(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True,
                                      text=True, check=True)
        g("init", "-q", "-b", "main")
        g("config", "user.email", "t@t")
        g("config", "user.name", "t")
        (repo / "a.txt").write_text("a\n", encoding="utf-8")
        g("add", "-A")
        g("commit", "-q", "-m", "base")
        wt = self.tmp / "wt"
        g("worktree", "add", "-q", "-b", "soou/run-t", str(wt))
        (wt / "b.txt").write_text("b\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(wt), "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-q", "-m", "cambio"], check=True)
        rid = "run-r-6666"
        eventos.emitir(rid, "run_inicio", tarea="agrega b", nivel="contextual")
        eventos.emitir(rid, "run_fin", estado="ok", decision_pendiente=True,
                       rama="soou/run-t", wt=str(wt), root=str(repo))
        return repo, wt, rid

    def test_el_diff_es_el_de_la_rama(self):
        _, _, rid = self._repo_con_rama()
        self.assertIn("b.txt", visor.diff_del_run(eventos.resumen(rid)))

    def test_aceptar_mergea_y_registra_la_decision(self):
        repo, wt, rid = self._repo_con_rama()
        ok, msg = visor.aceptar(rid)
        self.assertTrue(ok, msg)
        self.assertTrue((repo / "b.txt").exists())
        self.assertFalse(wt.exists())
        self.assertEqual(eventos.resumen(rid)["decision"], "aceptado")
        self.assertFalse(visor.aceptar(rid)[0], "no se decide dos veces")

    def test_descartar_no_toca_el_repo(self):
        repo, wt, rid = self._repo_con_rama()
        ok, _ = visor.descartar(rid)
        self.assertTrue(ok)
        self.assertFalse((repo / "b.txt").exists())
        r = subprocess.run(["git", "-C", str(repo), "branch", "--list", "soou/run-t"],
                           capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "")

    def test_un_merge_que_choca_se_aborta_y_deja_todo_igual(self):
        repo, _, rid = self._repo_con_rama()
        (repo / "b.txt").write_text("otro\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-q", "-m", "choque"], check=True)
        ok, msg = visor.aceptar(rid)
        self.assertFalse(ok)
        self.assertIn("abort", msg)
        st = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
        self.assertEqual(st.strip(), "")
        self.assertTrue(eventos.resumen(rid)["decision_pendiente"])

    def test_el_revisor_no_es_el_agente_que_escribio(self):
        _, _, rid = self._repo_con_rama()
        eventos.emitir(rid, "agente_fin", agente="codex", ok=True)

        class Lector:
            def __init__(self, name):
                self.name, self.can_write, self.restriccion_lectura = name, False, "texto"
                self.llamado = False

            def available(self):
                return True

            def run(self, *a, **k):
                self.llamado = True
                return {"ok": True, "output": "APROBAR\n- bien"}

        codex, claude = Lector("codex"), Lector("claude-code")
        with patch.object(ejecutor, "candidatos", return_value=[codex, claude]), \
                patch.object(config, "_budget_reserve", return_value=True), \
                patch.object(config, "_model_for", return_value=None), \
                patch.object(config, "_reasoning_for", return_value=None):
            veredicto, _ = visor.revisar_con_ia(rid)
        self.assertEqual(veredicto, "aprobar")
        self.assertFalse(codex.llamado)
        self.assertTrue(claude.llamado)
        self.assertEqual(eventos.resumen(rid)["revision"]["agente"], "claude-code")


class RunExtremoAExtremoTests(_Base):
    def test_un_run_de_lectura_deja_el_ciclo_completo_en_el_bus(self):
        class Lector:
            name, can_write, restriccion_lectura = "eco", True, "aprobacion_cli"

            def available(self):
                return True

            def run(self, *a, **k):
                return {"ok": True, "output": "respuesta"}

        cfg = {"caps": {}, "profile": "single", "routing": {}, "brain_context": False}
        with patch.object(config, "load_config", return_value=cfg), \
                patch.object(config, "_budget_reserve", return_value=True), \
                patch.object(config, "_model_for", return_value=None), \
                patch.object(config, "_reasoning_for", return_value=None), \
                patch.object(soou.registro, "build_adapters", return_value=[Lector()]), \
                patch.object(soou.indice, "load_notes", return_value=[]), \
                patch.object(soou.indice, "rank_notes", return_value=([], "tfidf")),                 patch.object(harness.router, "classify_task", return_value=("T1", "r", "s")), \
                patch.object(harness, "_capture_run"), \
                contextlib.redirect_stdout(io.StringIO()):
            harness.cmd_run(argparse.Namespace(task=["explica", "x"], run_id="run-e-7777",
                                               origen="cli"))
        tipos = [e["tipo"] for e in eventos.leer("run-e-7777")]
        self.assertEqual(tipos[0], "run_inicio")
        self.assertIn("agente_fin", tipos)
        self.assertEqual(tipos[-1], "run_fin")
        self.assertEqual(eventos.resumen("run-e-7777")["estado"], "ok")

    def test_una_excepcion_cierra_el_run(self):
        cfg = {"caps": {}, "profile": "single", "routing": {}, "brain_context": False}
        with patch.object(config, "load_config", return_value=cfg), \
                patch.object(soou.registro, "build_adapters", return_value=[]), \
                patch.object(soou.indice, "load_notes", return_value=[]), \
                patch.object(soou.indice, "rank_notes", return_value=([], "tfidf")),                 patch.object(harness.router, "classify_task", return_value=("T1", "r", "s")), \
                patch.object(ejecutor, "candidatos", side_effect=[[], RuntimeError("boom")]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError):
                harness.cmd_run(argparse.Namespace(task=["t"], run_id="run-z-9999",
                                                   plan=True, write=True))
        s = eventos.resumen("run-z-9999")
        self.assertEqual(s["estado"], "fallo")
        self.assertIn("boom", s["motivo"])


if __name__ == "__main__":
    unittest.main()
