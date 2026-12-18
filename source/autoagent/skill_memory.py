"""Memória de Skills / Playbooks verificados do Climo (Fase 3).

Armazena sequências bem-sucedidas e verificadas em
``config.state_dir / "skills" / "<slug>.json"`` com placeholders
(``{url}``, ``{destinatario}``, ``{texto}``, ``{arquivo}``, ...), registrando
taxa de sucesso e duração média. Permite reproduzir fluxos conhecidos com
custo zero de tokens antes de acionar o LLM.
"""

from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .logging_setup import get_logger
from .security import safe_filename

log = get_logger("skill_memory")

_RE_URL = re.compile(r"https?://[^\s\"'<>)\]]+", re.IGNORECASE)
_RE_ASPAS = re.compile(r"[\"'“”]([^\"'“”]{2,300})[\"'“”]")
_RE_CAMINHO = re.compile(r"(?:[A-Za-z]:\\|/)[^\s\"'<>|*?]{2,260}")
_RE_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")

_STOPWORDS = frozenset(
    {
        "a", "o", "as", "os", "um", "uma", "de", "do", "da", "dos", "das",
        "em", "no", "na", "nos", "nas", "para", "por", "com", "e", "que",
        "se", "ao", "à", "seu", "sua", "por favor", "favor",
    }
)


def _sem_acentos(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _slugificar(padrao: str) -> str:
    limpo = _sem_acentos(padrao).lower()
    limpo = re.sub(r"\{([a-z0-9_]+)\}", r"\1", limpo)
    limpo = re.sub(r"[^a-z0-9]+", "_", limpo).strip("_")
    h = hashlib.sha1(padrao.encode("utf-8", "replace")).hexdigest()[:8]
    prefixo = limpo[:48] or "skill"
    return safe_filename(f"{prefixo}_{h}", "skill")


def _agora_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _tokens_significativos(texto: str) -> list[str]:
    norm = _sem_acentos(texto).lower()
    # Preserva placeholders como tokens fortes
    achados = re.findall(r"\{[a-z0-9_]+\}|[a-z0-9_]{2,}", norm)
    return [t for t in achados if t not in _STOPWORDS]


@dataclass(slots=True)
class SkillRecord:
    """Skill/playbook verificado persistido em JSON."""

    slug: str
    nome: str
    padrao_instrucao: str
    tokens_chave: list[str] = field(default_factory=list)
    placeholders: list[str] = field(default_factory=list)
    acoes: list[dict[str, Any]] = field(default_factory=list)
    sucessos: int = 1
    falhas: int = 0
    tempo_medio_s: float = 0.0
    origem: str = "desktop_jarvis"
    criado_em: str = field(default_factory=_agora_iso)
    atualizado_em: str = field(default_factory=_agora_iso)

    @property
    def taxa_sucesso(self) -> float:
        total = max(1, int(self.sucessos) + int(self.falhas))
        return round(float(self.sucessos) / total, 4)

    def to_dict(self) -> dict[str, Any]:
        dados = asdict(self)
        dados["taxa_sucesso"] = self.taxa_sucesso
        return dados

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SkillRecord:
        return cls(
            slug=str(data.get("slug") or ""),
            nome=str(data.get("nome") or data.get("padrao_instrucao") or ""),
            padrao_instrucao=str(data.get("padrao_instrucao") or ""),
            tokens_chave=[str(t) for t in (data.get("tokens_chave") or [])],
            placeholders=[str(p) for p in (data.get("placeholders") or [])],
            acoes=[dict(a) for a in (data.get("acoes") or []) if isinstance(a, Mapping)],
            sucessos=max(0, int(data.get("sucessos") or 0)),
            falhas=max(0, int(data.get("falhas") or 0)),
            tempo_medio_s=max(0.0, float(data.get("tempo_medio_s") or 0.0)),
            origem=str(data.get("origem") or "desktop_jarvis"),
            criado_em=str(data.get("criado_em") or _agora_iso()),
            atualizado_em=str(data.get("atualizado_em") or _agora_iso()),
        )


def normalizar_instrucao(
    instrucao: str,
    *,
    entidades: Mapping[str, str] | None = None,
) -> tuple[str, dict[str, str]]:
    """Transforma valores concretos em placeholders canônicos (``{url}``, ``{texto}``, etc.).

    Devolve ``(padrao_normalizado, mapa_parametros)``.
    """
    texto = (instrucao or "").strip()
    if not texto:
        return "", {}

    params: dict[str, str] = {}
    trabalhado = texto

    # 1) Entidades explícitas (ex.: {"destinatario": "João", "url": "..."})
    if entidades:
        for chave, valor in sorted(entidades.items(), key=lambda kv: len(str(kv[1])), reverse=True):
            v = str(valor or "").strip()
            k = re.sub(r"[^a-z0-9_]", "_", str(chave or "").strip().lower()).strip("_")
            if not v or not k:
                continue
            if v in trabalhado:
                params[k] = v
                trabalhado = trabalhado.replace(v, f"{{{k}}}")

    # 2) URLs explícitas
    def _sub_url(m: re.Match[str]) -> str:
        val = m.group(0).rstrip(".,;")
        suf = m.group(0)[len(val):]
        chave = "url" if "url" not in params else f"url_{sum(1 for k in params if k.startswith('url')) + 1}"
        params[chave] = val
        return f"{{{chave}}}{suf}"

    trabalhado = _RE_URL.sub(_sub_url, trabalhado)

    # 3) Caminhos de arquivo/pasta
    def _sub_caminho(m: re.Match[str]) -> str:
        val = m.group(0)
        chave = "arquivo" if "arquivo" not in params else f"arquivo_{sum(1 for k in params if k.startswith('arquivo')) + 1}"
        params[chave] = val
        return f"{{{chave}}}"

    trabalhado = _RE_CAMINHO.sub(_sub_caminho, trabalhado)

    # 4) Trechos entre aspas -> {texto} / {texto_2}
    def _sub_aspas(m: re.Match[str]) -> str:
        val = m.group(1).strip()
        if not val or val.startswith("{"):
            return m.group(0)
        chave = "texto" if "texto" not in params else f"texto_{sum(1 for k in params if k.startswith('texto')) + 1}"
        params[chave] = val
        return f"{{{chave}}}"

    trabalhado = _RE_ASPAS.sub(_sub_aspas, trabalhado)

    # 5) Normalização textual preservando placeholders
    partes = re.split(r"(\{[a-z0-9_]+\})", trabalhado)
    saida: list[str] = []
    for parte in partes:
        if _RE_PLACEHOLDER.fullmatch(parte):
            saida.append(parte)
        else:
            norm = _sem_acentos(parte).lower()
            norm = re.sub(r"\s+", " ", norm)
            saida.append(norm)
    padrao = "".join(saida).strip(" .,:;!")
    return padrao, params


def _parametrizar_valor(valor: Any, params: Mapping[str, str]) -> Any:
    if isinstance(valor, str):
        res = valor
        for chave, concreto in sorted(params.items(), key=lambda kv: len(kv[1]), reverse=True):
            if concreto and concreto in res:
                res = res.replace(concreto, f"{{{chave}}}")
        return res
    if isinstance(valor, list):
        return [_parametrizar_valor(v, params) for v in valor]
    if isinstance(valor, Mapping):
        return {str(k): _parametrizar_valor(v, params) for k, v in valor.items()}
    return valor


def _instanciar_valor(valor: Any, params: Mapping[str, str]) -> tuple[Any, bool]:
    """Substitui ``{placeholder}`` pelo valor extraído. Retorna ``(valor, resolvido)``."""
    if isinstance(valor, str):
        placeholders = _RE_PLACEHOLDER.findall(valor)
        res = valor
        for ph in placeholders:
            if ph not in params:
                return valor, False
            res = res.replace(f"{{{ph}}}", params[ph])
        return res, True
    if isinstance(valor, list):
        lista = []
        for item in valor:
            v, ok = _instanciar_valor(item, params)
            if not ok:
                return valor, False
            lista.append(v)
        return lista, True
    if isinstance(valor, Mapping):
        out: dict[str, Any] = {}
        for k, v in valor.items():
            nv, ok = _instanciar_valor(v, params)
            if not ok:
                return valor, False
            out[str(k)] = nv
        return out, True
    return valor, True


class SkillMemory:
    """Repositório persistente de skills/playbooks em JSON."""

    def __init__(self, state_dir_or_config: Any) -> None:
        state_dir = getattr(state_dir_or_config, "state_dir", state_dir_or_config)
        self.skills_dir = Path(state_dir) / "skills"

    def _caminho(self, slug: str) -> Path:
        return self.skills_dir / f"{safe_filename(slug, 'skill')}.json"

    def listar(self) -> list[SkillRecord]:
        if not self.skills_dir.exists():
            return []
        itens: list[SkillRecord] = []
        for arq in sorted(self.skills_dir.glob("*.json")):
            try:
                dados = json.loads(arq.read_text(encoding="utf-8"))
                if isinstance(dados, Mapping) and dados.get("acoes"):
                    itens.append(SkillRecord.from_dict(dados))
            except Exception as exc:  # noqa: BLE001
                log.debug("Ignorando skill inválida %s: %s", arq.name, exc)
        itens.sort(key=lambda s: (-s.taxa_sucesso, -s.sucessos, s.tempo_medio_s))
        return itens

    def _salvar(self, record: SkillRecord) -> None:
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        destino = self._caminho(record.slug)
        tmp = destino.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(destino)

    def registrar_sucesso(
        self,
        instrucao: str,
        acoes: Sequence[Mapping[str, Any]],
        *,
        duracao_s: float = 0.0,
        entidades: Mapping[str, str] | None = None,
        origem: str = "desktop_jarvis",
    ) -> SkillRecord | None:
        """Persiste ou atualiza uma skill verificada após execução bem-sucedida."""
        acoes_limpas = [dict(a) for a in acoes if isinstance(a, Mapping) and a.get("acao")]
        if not instrucao.strip() or not acoes_limpas:
            return None

        padrao, params = normalizar_instrucao(instrucao, entidades=entidades)
        if not padrao:
            return None

        slug = _slugificar(padrao)
        acoes_param = [_parametrizar_valor(copy.deepcopy(a), params) for a in acoes_limpas]
        tokens = _tokens_significativos(padrao)
        placeholders = sorted(
            {
                ph
                for ac in acoes_param
                for ph in _RE_PLACEHOLDER.findall(json.dumps(ac, ensure_ascii=False))
            }
            | set(params.keys())
        )

        destino = self._caminho(slug)
        agora = _agora_iso()
        dur = max(0.0, float(duracao_s or 0.0))

        if destino.exists():
            try:
                atual = SkillRecord.from_dict(json.loads(destino.read_text(encoding="utf-8")))
                n_prev = atual.sucessos
                atual.sucessos = n_prev + 1
                if dur > 0:
                    atual.tempo_medio_s = round(
                        (atual.tempo_medio_s * n_prev + dur) / atual.sucessos, 3
                    )
                atual.acoes = acoes_param
                atual.placeholders = placeholders
                atual.atualizado_em = agora
                self._salvar(atual)
                return atual
            except Exception:  # noqa: BLE001
                pass

        record = SkillRecord(
            slug=slug,
            nome=instrucao.strip()[:120],
            padrao_instrucao=padrao,
            tokens_chave=tokens,
            placeholders=placeholders,
            acoes=acoes_param,
            sucessos=1,
            falhas=0,
            tempo_medio_s=round(dur, 3),
            origem=origem,
            criado_em=agora,
            atualizado_em=agora,
        )
        self._salvar(record)
        return record

    def registrar_falha(self, slug: str) -> None:
        """Incrementa contador de falhas quando o replay falhar em produção."""
        caminho = self._caminho(slug)
        if not caminho.exists():
            return
        try:
            atual = SkillRecord.from_dict(json.loads(caminho.read_text(encoding="utf-8")))
            atual.falhas += 1
            atual.atualizado_em = _agora_iso()
            self._salvar(atual)
        except Exception:  # noqa: BLE001
            pass

    def buscar(
        self,
        instrucao: str,
        *,
        entidades: Mapping[str, str] | None = None,
        min_score: float = 0.72,
        min_taxa_sucesso: float = 0.5,
    ) -> tuple[SkillRecord, list[dict[str, Any]], dict[str, str]] | None:
        """Encontra a melhor skill compatível e instancia placeholders com os parâmetros atuais."""
        padrao_novo, params_novos = normalizar_instrucao(instrucao, entidades=entidades)
        if not padrao_novo:
            return None
        tokens_novos = set(_tokens_significativos(padrao_novo))

        melhor: tuple[float, SkillRecord, list[dict[str, Any]]] | None = None

        for skill in self.listar():
            if (skill.sucessos + skill.falhas) >= 2 and skill.taxa_sucesso < min_taxa_sucesso:
                continue

            # Checa se todos os placeholders exigidos pela skill foram extraídos da nova ordem
            acoes_inst: list[dict[str, Any]] = []
            ok_params = True
            for ac in skill.acoes:
                inst, resolved = _instanciar_valor(ac, params_novos)
                if not resolved or not isinstance(inst, dict):
                    ok_params = False
                    break
                acoes_inst.append(inst)
            if not ok_params or not acoes_inst:
                continue

            if padrao_novo == skill.padrao_instrucao:
                score = 1.0
            else:
                seq = difflib.SequenceMatcher(None, padrao_novo, skill.padrao_instrucao).ratio()
                tokens_skill = set(skill.tokens_chave or _tokens_significativos(skill.padrao_instrucao))
                if tokens_novos and tokens_skill:
                    jaccard = len(tokens_novos & tokens_skill) / len(tokens_novos | tokens_skill)
                else:
                    jaccard = 0.0
                score = 0.65 * seq + 0.35 * jaccard

            if score < min_score:
                continue

            bonus_conf = 0.05 * skill.taxa_sucesso
            pontuacao = score + bonus_conf
            if melhor is None or pontuacao > melhor[0]:
                melhor = (pontuacao, skill, acoes_inst)

        if melhor is None:
            return None
        _, skill_escolhida, acoes_prontas = melhor
        return skill_escolhida, acoes_prontas, params_novos
