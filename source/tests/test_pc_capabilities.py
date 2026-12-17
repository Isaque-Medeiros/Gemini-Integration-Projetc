"""Testes abrangentes das novas capacidades PC Assistant, Agendador, WinAPI e Chat NL."""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from autoagent import events, funcoes  # noqa: E402
from autoagent.config import Config  # noqa: E402
from autoagent.executor import Executor  # noqa: E402
from autoagent.scheduler import SchedulerError, SchedulerService  # noqa: E402
from autoagent.schemas import ACOES_PC_ASSISTANT, Order, OrderValidationError  # noqa: E402
from autoagent.tasks.pc_assistant import (  # noqa: E402
    PCAssistantError,
    buscar_arquivos,
    compactar_zip,
    converter_documento,
    criar_documento,
    encontrar_duplicados,
    extrair_zip,
    ler_documento,
    limpar_temporarios,
    organizar_pasta,
    renomear_em_lote,
    telemetria_sistema,
    validar_url_publica,
)
from autoagent.token_optimizer import planejar  # noqa: E402
from control_server import (  # noqa: E402
    ControlPlaneService,
    _nlp_para_ordem_deterministica,
    create_fallback_server,
    detectar_acao_destrutiva,
)


def _temp_config(root: Path) -> Config:
    return Config.load(data_dir=root)


class TestPCAssistantAndScheduler(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfg = _temp_config(self.root / "appdata")
        self.cfg.ensure_dirs()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_buscar_organizar_duplicados_e_renomear(self) -> None:
        pasta = self.root / "work"
        pasta.mkdir()
        (pasta / "relatorio_a.pdf").write_bytes(b"conteudo-1")
        (pasta / "foto.png").write_bytes(b"img-bytes")
        (pasta / "foto_copia.png").write_bytes(b"img-bytes")
        (pasta / "planilha.csv").write_text("nome,valor\na,1\n", encoding="utf-8")

        achados = buscar_arquivos(pasta, extensoes=[".png"])
        self.assertEqual(achados["total"], 2)

        dups = encontrar_duplicados(pasta, min_bytes=4)
        self.assertEqual(dups["grupos_duplicados"], 1)
        self.assertEqual(len(dups["grupos"][0]["arquivos"]), 2)

        sim = organizar_pasta(pasta, dry_run=True)
        self.assertTrue(sim["dry_run"])
        self.assertGreaterEqual(sim["total_planejado"], 4)
        self.assertTrue((pasta / "relatorio_a.pdf").exists())

        real = organizar_pasta(pasta, dry_run=False)
        self.assertFalse(real["dry_run"])
        self.assertTrue((pasta / "Documentos" / "relatorio_a.pdf").is_file())
        self.assertTrue((pasta / "Imagens" / "foto.png").is_file())

        ren = renomear_em_lote(pasta / "Imagens", padrao_busca="", prefixo="img_", dry_run=False)
        self.assertGreaterEqual(ren["total"], 2)
        nomes = sorted(p.name for p in (pasta / "Imagens").iterdir())
        self.assertTrue(all(n.startswith("img_") for n in nomes))

    def test_zip_compactar_extrair_e_bloqueio_zip_slip(self) -> None:
        origem = self.root / "src_files"
        origem.mkdir()
        (origem / "notas.txt").write_text("oi climo", encoding="utf-8")

        zip_path = self.root / "pacote.zip"
        res_zip = compactar_zip(origem, zip_path)
        self.assertTrue(Path(res_zip["arquivo_zip"]).is_file())
        self.assertGreater(res_zip["arquivos"], 0)

        dest_ok = self.root / "extraido"
        res_ext = extrair_zip(zip_path, dest_ok)
        self.assertGreater(res_ext["arquivos_extraidos"], 0)
        self.assertTrue((dest_ok / "notas.txt").is_file())

        malicioso = self.root / "slip.zip"
        with zipfile.ZipFile(malicioso, "w") as zf:
            zf.writestr("../../fora.txt", "perigoso")
        with self.assertRaises(PCAssistantError):
            extrair_zip(malicioso, dest_ok)

    def test_documentos_csv_json_md_e_docx_puro(self) -> None:
        csv_file = self.root / "dados.csv"
        criar_documento(
            self.cfg,
            titulo="Vendas",
            dados=[{"produto": "cafe", "qtd": 3}, {"produto": "cha", "qtd": 5}],
            formato="csv",
            caminho_doc=str(csv_file),
        )
        lido_csv = ler_documento(csv_file)
        self.assertIn("cafe", lido_csv["conteudo"])

        json_out = self.root / "dados.json"
        converter_documento(csv_file, "json", self.cfg, caminho_destino=str(json_out))
        dados_json = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertEqual(len(dados_json), 2)
        self.assertEqual(dados_json[0]["produto"], "cafe")

        docx_file = self.root / "ata.docx"
        criar_documento(
            self.cfg,
            titulo="Ata de Reuniao",
            paragrafos=["Item 1: Revisar instalador.", "Item 2: Publicar release."],
            formato="docx",
            caminho_doc=str(docx_file),
        )
        self.assertTrue(docx_file.is_file())
        lido_docx = ler_documento(docx_file)
        self.assertIn("Revisar instalador", lido_docx["conteudo"])

    def test_telemetria_limpeza_temporarios_e_ssrf(self) -> None:
        tel = telemetria_sistema()
        self.assertIn("sistema", tel)
        self.assertIn("discos", tel)
        self.assertGreaterEqual(len(tel["discos"]), 1)

        tmp_pasta = self.root / "tmp_clean"
        tmp_pasta.mkdir()
        velho = tmp_pasta / "antigo.tmp"
        velho.write_bytes(b"123456")
        res_dry = limpar_temporarios(pasta_alvo=tmp_pasta, dias_minimos=0, dry_run=True)
        self.assertTrue(velho.exists())
        self.assertGreaterEqual(res_dry["candidatos"], 1)

        for ruim in (
            "http://127.0.0.1:8787/health",
            "http://169.254.169.254/latest/meta-data",
            "http://10.0.0.5/",
            "file:///etc/passwd",
        ):
            with self.assertRaises(PCAssistantError):
                validar_url_publica(ruim)

    def test_scheduler_ciclo_completo_e_executor(self) -> None:
        disparados: list[dict] = []
        svc = SchedulerService(
            self.cfg,
            enqueue_callback=lambda payload, src: disparados.append({"payload": payload, "src": src}),
        )
        agora = datetime.now().astimezone()
        sch = svc.create_schedule(
            nome="Lembrete Teste",
            trigger_type="interval",
            interval_s=120,
            order_payload={
                "id": "tpl_1",
                "tipo": "pc_assistant",
                "acao": "telemetria_sistema",
            },
            now=agora - timedelta(seconds=200),
        )
        self.assertEqual(len(svc.list_schedules()), 1)

        # Persistencia recarregando em nova instancia
        svc2 = SchedulerService(self.cfg, enqueue_callback=lambda p, s: disparados.append({"payload": p, "src": s}))
        self.assertEqual(len(svc2.list_schedules()), 1)

        hits = svc2.due_tick(now=agora)
        self.assertEqual(len(hits), 1)
        self.assertEqual(len(disparados), 1)
        self.assertEqual(svc2.list_schedules()[0]["run_count"], 1)

        with self.assertRaises(SchedulerError):
            svc2.create_schedule(trigger_type="interval", interval_s=5, order_payload={"tipo": "pc_assistant"})

        self.assertTrue(svc2.delete_schedule(sch["id"]))
        self.assertEqual(svc2.list_schedules(), [])

        # Executor zero-token
        ordem = Order.parse({"id": "ord_tel_1", "tipo": "pc_assistant", "acao": "telemetria_sistema"})
        plano = planejar(ordem, self.cfg)
        self.assertTrue(plano.zero_token or not self.cfg.token_economy_modo)
        rep = Executor(self.cfg).executar(ordem)
        self.assertEqual(rep.status, "SUCESSO")
        self.assertIn("Disco", rep.detalhes)

    def test_schemas_funcoes_e_control_server_rotas_e_nl(self) -> None:
        inv = funcoes.inventario()
        self.assertEqual(inv["divergencias"], [])
        self.assertEqual(inv["faltando"], [])
        self.assertIn("double_click_xy", funcoes.ACOES_DESKTOP)
        self.assertIn("lock_workstation", funcoes.ACOES_DESKTOP)
        self.assertEqual(events.engine_label_for_tipo("pc_assistant"), "PC Assistant")
        self.assertEqual(events.engine_label_for_tipo("agendamento"), "Scheduler")

        for acao in ACOES_PC_ASSISTANT:
            Order.parse({"id": f"pc_{acao}", "tipo": "pc_assistant", "acao": acao})
        with self.assertRaises(OrderValidationError):
            Order.parse({"id": "pc_bad", "tipo": "pc_assistant", "acao": "acao_inexistente"})

        ord_org, _ = _nlp_para_ordem_deterministica("Organize a pasta Downloads em simulação")
        self.assertEqual(ord_org["tipo"], "pc_assistant")
        self.assertEqual(ord_org["acao"], "organizar_pasta")
        self.assertTrue(ord_org["dry_run"])

        ord_tel, _ = _nlp_para_ordem_deterministica("Mostre quanto tem de espaço em disco e bateria do pc")
        self.assertEqual(ord_tel["tipo"], "pc_assistant")
        self.assertEqual(ord_tel["acao"], "telemetria_sistema")

        ord_vol, _ = _nlp_para_ordem_deterministica("Aumentar o volume do Windows")
        self.assertEqual(ord_vol["acao"], "controlar_midia")

        ord_rem, _ = _nlp_para_ordem_deterministica("Me lembre daqui a 10 minutos de beber agua")
        self.assertEqual(ord_rem["tipo"], "agendamento")
        self.assertEqual(ord_rem["delay_s"], 600)

        dest_tmp, _ = detectar_acao_destrutiva(
            {"tipo": "pc_assistant", "acao": "limpar_temporarios", "parametros": {"executar": True}}
        )
        self.assertTrue(dest_tmp)

        svc = ControlPlaneService(self.cfg, auto_dispatch=False)
        code, data = svc.create_schedule(
            {
                "nome": "Check sistema",
                "trigger_type": "daily",
                "daily_time": "09:30",
                "ordem_agendada": {"tipo": "pc_assistant", "acao": "telemetria_sistema"},
            }
        )
        self.assertEqual(code, 200)
        sid = data["schedule"]["id"]
        self.assertEqual(len(svc.list_schedules()), 1)
        code_tog, data_tog = svc.toggle_schedule(sid, {"enabled": False})
        self.assertEqual(code_tog, 200)
        self.assertFalse(data_tog["schedule"]["enabled"])
        code_del, _ = svc.delete_schedule(sid)
        self.assertEqual(code_del, 200)
        self.assertEqual(svc.list_schedules(), [])

    def test_http_telemetry_and_schedules_roundtrip(self) -> None:
        from dataclasses import replace

        cfg = replace(self.cfg, inbox_token="tok-teste-seguro-123")
        srv, svc = create_fallback_server(cfg, host="127.0.0.1", port=0)
        svc.auto_dispatch = False
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            hdrs = {"Authorization": "Bearer tok-teste-seguro-123", "Content-Type": "application/json"}
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/telemetry", headers=hdrs)
            r1 = conn.getresponse()
            body1 = json.loads(r1.read().decode("utf-8"))
            self.assertEqual(r1.status, 200)
            self.assertIn("discos", body1)

            conn.request(
                "POST",
                "/api/schedules",
                body=json.dumps(
                    {
                        "nome": "Ping HTTP",
                        "trigger_type": "once",
                        "delay_s": 120,
                        "ordem_agendada": {"tipo": "pc_assistant", "acao": "telemetria_sistema"},
                    }
                ).encode("utf-8"),
                headers=hdrs,
            )
            r2 = conn.getresponse()
            body2 = json.loads(r2.read().decode("utf-8"))
            self.assertEqual(r2.status, 200)
            sid = body2["schedule"]["id"]

            conn.request("POST", f"/api/schedules/{sid}/toggle", body=b"{}", headers=hdrs)
            r3 = conn.getresponse()
            body3 = json.loads(r3.read().decode("utf-8"))
            self.assertEqual(r3.status, 200)
            self.assertFalse(body3["schedule"]["enabled"])

            conn.request("DELETE", f"/api/schedules/{sid}", headers=hdrs)
            r4 = conn.getresponse()
            r4.read()
            self.assertEqual(r4.status, 200)
            conn.close()
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
