from __future__ import annotations

import base64
import logging
import sys
from types import SimpleNamespace

from autoagent.llm import (
    ContentPart,
    LLMClient,
    converter_para_gemini,
    converter_para_openai,
    degradar_mensagens_para_texto,
)
from autoagent.schemas import Order
from autoagent.token_optimizer import obter_telemetria, zerar_telemetria
from tests.helpers import make_config

PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_schemas_aceita_novas_chaves_de_modelo_e_preserva_antigas():
    for modelo in (
        "auto",
        "deepseek-api",
        "deepseek-reasoner",
        "deepseek-local",
        "gemma4-local",
        "gemini-flash",
        "gemini-pro",
        "vision-local",
        "vision-cloud",
    ):
        ordem = Order.parse(
            {
                "id": f"ordem_{modelo.replace('-', '_')}",
                "tipo": "browser",
                "modelo": modelo,
                "instrucao": "Abrir site de exemplo.",
            }
        )
        assert ordem.modelo == modelo


def test_converter_para_openai_e_gemini_com_imagem(tmp_path):
    img_path = tmp_path / "tela.png"
    img_path.write_bytes(PNG_1X1)

    mensagens = [
        {"role": "system", "content": "Seja objetivo."},
        {
            "role": "user",
            "content": [
                ContentPart.from_text("Onde está o botão do pincel?"),
                ContentPart.from_image(img_path),
            ],
        },
    ]

    oa = converter_para_openai(mensagens)
    assert oa[0] == {"role": "system", "content": "Seja objetivo."}
    assert isinstance(oa[1]["content"], list)
    assert oa[1]["content"][0] == {"type": "text", "text": "Onde está o botão do pincel?"}
    img_url = oa[1]["content"][1]["image_url"]["url"]
    assert img_url.startswith("data:image/png;base64,")
    assert base64.b64encode(PNG_1X1).decode("ascii") in img_url

    # Testa conversão para Gemini usando Part.from_bytes / Part.from_text simulados
    class _FakePart:
        @staticmethod
        def from_text(text: str):
            return ("part_text", text)

        @staticmethod
        def from_bytes(data: bytes, mime_type: str):
            return ("part_bytes", data, mime_type)

    sys_inst, contents = converter_para_gemini(
        mensagens,
        genai_types=SimpleNamespace(Part=_FakePart),
    )
    assert sys_inst == "Seja objetivo."
    assert contents[0] == ("part_text", "Onde está o botão do pincel?")
    assert contents[1] == ("part_bytes", PNG_1X1, "image/png")


def test_downgrade_seguro_para_rota_somente_texto_sem_enviar_image_url(tmp_path, monkeypatch, caplog):
    cfg = make_config(tmp_path, deepseek_api_key="ds-fake")
    llm = LLMClient(cfg)

    payloads_enviados = []

    class _FakeCompletions:
        def create(self, **kwargs):
            payloads_enviados.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Clique em B"))],
                usage=None,
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
    monkeypatch.setattr(llm, "_client_for", lambda _route: fake_client)

    zerar_telemetria()
    with caplog.at_level(logging.WARNING):
        resp = llm.chat_vision(
            "Clique no pincel",
            imagens=[PNG_1X1],
            chave="deepseek-api",
            ocr_fallback="Pincel @(40,20)",
        )

    assert resp == "Clique em B"
    assert len(payloads_enviados) == 1
    enviado = payloads_enviados[0]["messages"]
    # Nunca envia bloco image_url para DeepSeek
    for msg in enviado:
        assert isinstance(msg["content"], str)
        assert "image_url" not in msg["content"]
    assert "Pincel @(40,20)" in enviado[-1]["content"]
    assert "não aceita imagem" in caplog.text
    assert any("visao degradada" in m for m in obter_telemetria().motivos)


def test_select_route_por_capacidade(tmp_path, monkeypatch):
    # 1. Gemini configurado + Ollama offline -> vision usa gemini-flash, coder usa gemini-pro
    cfg1 = make_config(tmp_path, gemini_api_key="gem-fake", deepseek_api_key="")
    llm1 = LLMClient(cfg1)
    monkeypatch.setattr(llm1, "ollama_available", lambda ttl_s=30.0: False)
    assert llm1.select_route("vision") == "gemini-flash"
    assert llm1.select_route("coder") == "gemini-pro"
    assert llm1.select_route("planner") == "gemini-flash"

    # 2. Ollama online com vision-local -> vision prioriza vision-local, fast_text prioriza gemma4-local
    cfg2 = make_config(tmp_path, gemini_api_key="gem-fake", deepseek_api_key="ds-fake")
    llm2 = LLMClient(cfg2)
    monkeypatch.setattr(llm2, "ollama_available", lambda ttl_s=30.0: True)
    llm2._ollama_models = ["qwen2.5vl:7b", "gemma4:e4b-it-qat"]
    assert llm2.select_route("vision") == "vision-local"
    assert llm2.select_route("fast_text") == "gemma4-local"
    assert llm2.select_route("coder") == "deepseek-reasoner"

    # 3. Ollama online SEM VLM baixado -> vision sobe para gemini-flash
    llm2._ollama_models = ["gemma4:e4b-it-qat"]
    assert llm2.select_route("vision") == "gemini-flash"


def test_chat_legado_e_telemetria_multimodal_continuam_funcionando(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, gemini_api_key="gem-fake", openai_api_key="oa-fake")
    llm = LLMClient(cfg)

    class _FakeCompletions:
        def create(self, **kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="OK legado"))],
                usage={"prompt_tokens": 12, "completion_tokens": 3},
            )

    monkeypatch.setattr(
        llm,
        "_client_for",
        lambda _r: SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions())),
    )

    zerar_telemetria()
    # Chamada legada idêntica ao comportamento anterior
    out_texto = llm.chat([{"role": "user", "content": "Olá"}], chave="deepseek-api")
    assert out_texto == "OK legado"

    # Chamada multimodal sem usage retornado -> não infla estimativa com base64 gigante
    class _FakeCompletionsNoUsage:
        def create(self, **kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"acao": "done"}'))],
                usage=None,
            )

    monkeypatch.setattr(
        llm,
        "_client_for",
        lambda _r: SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletionsNoUsage())),
    )
    out_vis = llm.chat_vision(
        "Veja o botão",
        imagens=[PNG_1X1 * 50],
        chave="vision-cloud",
    )
    assert '"acao": "done"' in out_vis
    resumo = obter_telemetria().resumo()
    assert resumo["chamadas_llm"] == 2
    assert resumo["tokens_prompt"] < 500


def test_chamada_gemini_usa_google_genai_sdk_quando_disponivel(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, gemini_api_key="gem-fake")
    llm = LLMClient(cfg)

    chamadas = []

    class _FakePart:
        @staticmethod
        def from_text(text: str):
            return ("text", text)

        @staticmethod
        def from_bytes(data: bytes, mime_type: str):
            return ("bytes", len(data), mime_type)

    class _FakeGenAIConfig:
        def __init__(self, **kw):
            self.kw = kw

    class _FakeClient:
        def __init__(self, api_key: str):
            self.api_key = api_key
            self.models = SimpleNamespace(generate_content=self._gen)

        def _gen(self, **kw):
            chamadas.append(kw)
            return SimpleNamespace(
                text='{"clique": 1}',
                usage_metadata=SimpleNamespace(
                    prompt_token_count=300,
                    candidates_token_count=10,
                    cached_content_token_count=0,
                ),
            )

    fake_google = SimpleNamespace(
        genai=SimpleNamespace(
            Client=_FakeClient,
            types=SimpleNamespace(Part=_FakePart, GenerateContentConfig=_FakeGenAIConfig),
        )
    )
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_google.genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", fake_google.genai.types)

    zerar_telemetria()
    resp = llm.chat_vision(
        "Ache o ícone",
        imagens=[PNG_1X1],
        sistema="Responda JSON",
        chave="gemini-flash",
        response_json=True,
    )
    assert resp == '{"clique": 1}'
    assert len(chamadas) == 1
    assert chamadas[0]["model"] == cfg.model_gemini_fast
    assert ("bytes", len(PNG_1X1), "image/png") in chamadas[0]["contents"]
    assert chamadas[0]["config"].kw["response_mime_type"] == "application/json"
    assert obter_telemetria().resumo()["tokens_totais"] == 310
