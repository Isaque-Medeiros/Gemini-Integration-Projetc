from __future__ import annotations

import os
import stat
from pathlib import Path

from autoagent.config import Config
from autoagent.reporter import Reporter, TaskReport
from autoagent.settings_store import (
    KEYRING_SERVICE,
    accept_onboarding_consent,
    has_onboarding_consent,
    load_settings,
    migrate_env_to_settings_and_keyring,
)
from autoagent.skill_memory import SkillMemory
from control_server import ControlPlaneService


class _MemoryKeyring:
    """Stub em memória simulando o Cofre de Credenciais do Windows (keyring)."""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str) -> str | None:
        return self.store.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self.store[(service_name, username)] = password

    def delete_password(self, service_name: str, username: str) -> None:
        self.store.pop((service_name, username), None)


def test_nenhuma_escrita_em_install_dir_somente_leitura(monkeypatch, tmp_path: Path):
    install_dir = tmp_path / "ProgramFiles_Climo"
    install_dir.mkdir(parents=True)
    # Simula pasta de instalação estritamente somente leitura
    os.chmod(install_dir, stat.S_IRUSR | stat.S_IXUSR)

    data_dir = tmp_path / "LocalAppData_Climo"
    monkeypatch.setenv("CLIMO_INSTALL_DIR", str(install_dir))
    monkeypatch.setenv("CLIMO_DATA_DIR", str(data_dir))
    monkeypatch.delenv("CLIMO_HOME", raising=False)
    monkeypatch.delenv("AUTOAGENT_HOME", raising=False)

    try:
        cfg = Config.load(env_file=install_dir / "inexistente.env")
        assert cfg.install_dir == install_dir.resolve()
        assert cfg.data_dir == data_dir
        cfg.ensure_dirs()

        # Executa Reporter, SkillMemory e ControlPlaneService gravando apenas em data_dir
        rep = Reporter(cfg)
        rep.save(
            TaskReport(
                ordem_id="pkg_test_1",
                tipo="shell",
                modelo="auto",
                status="SUCESSO",
                sumario="Sem escrita em install_dir",
            )
        )
        SkillMemory(cfg).registrar_sucesso("abrir bloco de notas", [{"acao": "open_app"}])
        svc = ControlPlaneService(cfg, auto_dispatch=False)
        status_code, res = svc.handle_chat(
            {"message": "Abra https://example.com", "executar_agora": False}
        )
        assert status_code == 200 and res["ok"] is True

        # install_dir permanece vazio e intocado
        assert list(install_dir.iterdir()) == []
        assert (cfg.reports_dir / "relatorio_pkg_test_1.md").is_file()
        assert (cfg.state_dir / "conversations.json").is_file()
    finally:
        os.chmod(install_dir, stat.S_IRWXU)


def test_migracao_env_para_settings_json_e_keyring(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "ClimoData"
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                'DEFAULT_MODEL="gemini-flash"',
                "STREAM_FPS=15",
                'DEEPSEEK_API_KEY="sk-secret-deepseek-123"',
                'INBOX_TOKEN="tok-super-secreto"',
            ]
        ),
        encoding="utf-8",
    )

    kr = _MemoryKeyring()
    res = migrate_env_to_settings_and_keyring(env_file, data_dir, keyring_backend=kr)
    assert res["migrated"] is True
    assert res["secrets_migrated"] == 2
    assert res["settings_migrated"] == 2
    assert res["env_scrubbed"] is True

    # Segredos foram para o cofre e removidos do .env + settings.json
    assert kr.get_password(KEYRING_SERVICE, "DEEPSEEK_API_KEY") == "sk-secret-deepseek-123"
    assert kr.get_password(KEYRING_SERVICE, "INBOX_TOKEN") == "tok-super-secreto"
    assert "sk-secret-deepseek-123" not in env_file.read_text(encoding="utf-8")

    saved = load_settings(data_dir)
    assert saved["default_model"] == "gemini-flash"
    assert "DEEPSEEK_API_KEY" not in saved
    assert "INBOX_TOKEN" not in saved

    # Config.load resolve segredos diretamente do keyring e settings.json
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("INBOX_TOKEN", raising=False)
    monkeypatch.delenv("DEFAULT_MODEL", raising=False)
    monkeypatch.setenv("CLIMO_DATA_DIR", str(data_dir))
    cfg = Config.load(env_file=env_file, data_dir=data_dir, keyring_backend=kr)
    assert cfg.default_model == "gemini-flash"
    assert cfg.stream_fps == 15
    assert cfg.deepseek_api_key == "sk-secret-deepseek-123"
    assert cfg.inbox_token == "tok-super-secreto"


def test_deteccao_container_msix_e_consentimento_onboarding(monkeypatch, tmp_path: Path):
    local_app = tmp_path / "LocalAppData"
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    monkeypatch.setenv("PACKAGE_FAMILY_NAME", "IsaqueDeMedeirosPinto.Climo_abc123")
    monkeypatch.delenv("CLIMO_DATA_DIR", raising=False)
    monkeypatch.delenv("CLIMO_HOME", raising=False)
    monkeypatch.delenv("AUTOAGENT_HOME", raising=False)

    cfg = Config.load(env_file=tmp_path / "nao_existe.env")
    assert cfg.msix_packaged is True
    assert cfg.data_dir == local_app / "Packages" / "IsaqueDeMedeirosPinto.Climo_abc123" / "LocalCache" / "Local" / "Climo"
    assert cfg.browser_channel == "msedge"

    assert has_onboarding_consent(cfg.data_dir) is False
    accept_onboarding_consent(cfg.data_dir)
    assert has_onboarding_consent(cfg.data_dir) is True
