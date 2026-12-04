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

    def test_un_run_con_fallos_no_se_anuncia_como_listo(self):
        """Antes terminaba en 'ok': la consola avisaba, pero el bus, la barra y
        el aviso del CLI lo daban por listo aunque rompiera los tests."""
        from soou_core import harness
        self.assertEqual(harness._estado_final("fallo", None), "con_fallos")
        self.assertEqual(harness._estado_final("funcional", {"veredicto": "rechazar"}),
                         "con_fallos")
        self.assertEqual(harness._estado_final("funcional", {"veredicto": "aprobar"}), "ok")
        eventos.emitir("run-f-5656", "run_inicio", tarea="x", nivel="complex")
        eventos.emitir("run-f-5656", "run_fin", estado="con_fallos", decision_pendiente=True)
        self.assertEqual(eventos.resumen("run-f-5656")["estado"], "con_fallos")
        self.assertIn("5656 [!] con fallos, espera tu decisión", visor.linea_barra())
        aviso = [l for l in visor.lineas_aviso() if "5656" in l]
        self.assertTrue(aviso and "[!]" in aviso[0] and "con fallos" in aviso[0], aviso)
        self.assertNotIn("[listo]", aviso[0])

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
        # con la hora de inicio: si la barra deja de refrescarse, sigue siendo cierta
        self.assertRegex(barra, r"\d+s · desde \d\d:\d\d$")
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
                return {"ok": True, "output": "SIN HALLAZGOS"}

        codex, claude = Lector("codex"), Lector("claude-code")
        with patch.object(ejecutor, "candidatos", return_value=[codex, claude]), \
                patch.object(config, "_budget_reserve", return_value=True), \
                patch.object(config, "_model_for", return_value=None), \
                patch.object(config, "_reasoning_for", return_value=None):
            r = visor.revisar_con_ia(rid)
        self.assertEqual(r["veredicto"], "aprobar")
        self.assertFalse(codex.llamado)
        self.assertTrue(claude.llamado)
        self.assertEqual(eventos.resumen(rid)["revision"]["agente"], "claude-code")


class NivelesDeRevisionTests(unittest.TestCase):
    def test_el_veredicto_sale_de_los_niveles_no_del_modelo(self):
        casos = [
            ("APROBAR\n[bloqueante] a.py:3 - pierde datos", "rechazar"),
            ("RECHAZAR\n- [menor] b.py:1 - nombre\n2. [preexistente] c.py - ya estaba",
             "aprobar_con_observaciones"),
            ("SIN HALLAZGOS", "aprobar"),
            ("Todo se ve bien.", "sin_veredicto"),
        ]
        for texto, esperado in casos:
            self.assertEqual(visor.veredicto_de(visor.hallazgos_de(texto), texto), esperado, texto)

    def test_hallazgos_con_y_sin_vinetas(self):
        h = visor.hallazgos_de("- [Bloqueante] x.py:1 - a\n* [menor] b\n1) [preexistente] c\n[otro] d")
        self.assertEqual([x["nivel"] for x in h], ["bloqueante", "menor", "preexistente"])

    def test_el_planner_y_un_revisor_previo_no_son_autores(self):
        s = {"intentos": [{"agente": "claude-code", "ok": True, "paso": "plan"},
                          {"agente": "codex", "ok": True, "paso": "revisión 1"},
                          {"agente": "gemini", "ok": True, "paso": "1/2"},
                          {"agente": "aider", "ok": False, "paso": "2/2"}]}
        self.assertEqual(visor._autores(s), {"gemini"})


class CorreccionTests(RevisionTests):
    """Bloqueante -> el autor corrige -> se revalida -> segunda revision."""

    def _agentes(self, wt):
        class Escritor:
            name, can_write, restriccion_lectura = "claude-code", True, "aprobacion_cli"
            prompts = []

            def available(self):
                return True

            def run(self, prompt, cwd=None, **k):
                Escritor.prompts.append(prompt)
                (Path(cwd) / "b.txt").write_text("b corregido\n", encoding="utf-8")
                return {"ok": True, "output": "Corregido."}

        class Revisor:
            name, can_write, restriccion_lectura = "codex", False, "texto"
            rondas = 0

            def available(self):
                return True

            def run(self, prompt, **k):
                Revisor.rondas += 1
                return {"ok": True, "output": "[bloqueante] b.txt:1 - falta el corregido"
                        if Revisor.rondas == 1 else "SIN HALLAZGOS"}
        return Escritor, Revisor

    def test_un_bloqueante_se_corrige_y_la_segunda_revision_aprueba(self):
        _, wt, rid = self._repo_con_rama()
        eventos.emitir(rid, "agente_fin", agente="claude-code", ok=True, paso="1/1")
        Escritor, Revisor = self._agentes(wt)
        cands = lambda nivel, modo, cfg=None, tarea="": [Revisor()] if modo == "leer" else [Escritor()]
        cfg = {"reparaciones": 0}
        with patch.object(ejecutor, "candidatos", side_effect=cands), \
                patch.object(config, "_budget_reserve", return_value=True), \
                patch.object(config, "_model_for", return_value=None), \
                patch.object(config, "_reasoning_for", return_value=None), \
                patch.object(harness.validacion, "_run_validators", return_value=[("unittest", True, "OK")]), \
                contextlib.redirect_stdout(io.StringIO()):
            r = harness.revision.revisar_y_corregir(rid, cfg)
        self.assertEqual(r["veredicto"], "aprobar")
        self.assertEqual(Revisor.rondas, 2)
        self.assertIn("falta el corregido", Escritor.prompts[0])
        s = eventos.resumen(rid)
        self.assertEqual([x["veredicto"] for x in s["revisiones"]], ["rechazar", "aprobar"])
        log = subprocess.run(["git", "-C", str(wt), "log", "--format=%s"], capture_output=True,
                             text=True, encoding="utf-8").stdout
        self.assertIn("soou revisión: corrige 1 bloqueante", log)

    def test_sin_bloqueantes_no_se_corrige_nada(self):
        _, wt, rid = self._repo_con_rama()

        class Revisor:
            name, can_write, restriccion_lectura = "codex", False, "texto"

            def available(self):
                return True

            def run(self, prompt, **k):
                return {"ok": True, "output": "[menor] b.txt - podria tener otro nombre"}
        with patch.object(ejecutor, "candidatos", return_value=[Revisor()]), \
                patch.object(config, "_budget_reserve", return_value=True), \
                patch.object(config, "_model_for", return_value=None), \
                patch.object(config, "_reasoning_for", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()):
            r = harness.revision.revisar_y_corregir(rid, {})
        self.assertEqual(r["veredicto"], "aprobar_con_observaciones")
        self.assertFalse(any(e["tipo"] == "correccion" for e in eventos.leer(rid)))

    def test_la_revision_automatica_solo_en_los_niveles_configurados(self):
        _, _, rid = self._repo_con_rama()          # nivel "contextual"
        with patch.object(harness.revision, "revisar_y_corregir", return_value=None) as rev:
            harness.revision._revision_automatica(rid, {})
            rev.assert_not_called()
            harness.revision._revision_automatica(rid, {"revision_automatica": ["contextual"]})
            rev.assert_called_once()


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
