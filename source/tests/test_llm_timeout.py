from __future__ import annotations

import time

import pytest

from autoagent.llm import LLMClient, LLMTimeout
from tests.helpers import make_config


def test_prazo_expirado_antes_da_chamada_ao_modelo(tmp_path):
    cfg = make_config(tmp_path, deepseek_api_key="chave-fake-para-teste")
    cliente = LLMClient(cfg)
    with pytest.raises(LLMTimeout):
        cliente.complete("Olá", deadline=time.monotonic() - 1)
