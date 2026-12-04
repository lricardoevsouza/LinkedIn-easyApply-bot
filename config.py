"""Valores padrão do bot. NÃO edite este arquivo: suas configurações ficam em meu_config.py."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit, urlunsplit

BASE_DIR = Path(__file__).resolve().parent

# Códigos dos filtros (só usados quando `search_url` NÃO é informada)
_WORKPLACE = {"onsite": "1", "remote": "2", "hybrid": "3"}
_DATE = {"any": None, "day": "r86400", "week": "r604800", "month": "r2592000"}
_EXPERIENCE = {
    "internship": "1", "entry": "2", "associate": "3",
    "mid_senior": "4", "director": "5", "executive": "6",
}
_JOB_TYPE = {
    "full_time": "F", "part_time": "P", "contract": "C",
    "temporary": "T", "internship": "I", "volunteer": "V", "other": "O",
}
_SORT = {"recent": "DD", "relevant": "R"}


DEFAULT_JOB_COUNTRY = "Brazil"


def job_country_or_default(value) -> str:
    """JOB_COUNTRY do meu_config.py; vazio = "Brazil"."""
    return str(value or "").strip() or DEFAULT_JOB_COUNTRY


def _fold(s: str) -> str:
    """Minúsculas, sem acentos e com espaços normalizados (para comparar textos)."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s.casefold()).strip()


@lru_cache(maxsize=None)
def _word_rx(word: str) -> re.Pattern:
    """Casa a palavra INTEIRA. A borda só é exigida nas pontas que são letra/número
    (".NET" casa em "ASP.NET"; "Jr" não casa em "Jrs")."""
    w = _fold(word)
    left = r"(?<![a-z0-9])" if w[:1].isalnum() else ""
    right = r"(?![a-z0-9])" if w[-1:].isalnum() else ""
    return re.compile(left + re.escape(w) + right)


def _code(table: dict, key: str, name: str):
    if key not in table:
        raise ValueError(f"{name}='{key}' inválido. Opções: {', '.join(table)}")
    return table[key]


@dataclass
class Config:
    # ------------------------------------------------------------ ONDE BUSCAR
    # Opção 1 (recomendada): cole a URL pronta da busca do LinkedIn, com ou sem filtros.
    #   O bot vai direto para ela e NÃO altera os filtros (só troca `start=` para paginar).
    search_url: str | None = None

    # Opção 2: deixe `search_url=None` e o bot monta a URL com os campos abaixo.
    keywords: str = "python developer"
    location: str = "Brazil"
    geo_id: str | None = "106057199"          # 106057199 = Brasil
    workplace: list[str] = field(default_factory=lambda: ["remote"])  # onsite | remote | hybrid
    easy_apply: bool = True
    date_posted: str = "month"                 # any | day | week | month
    experience: list[str] = field(default_factory=list)   # entry, associate, mid_senior, ...
    job_type: list[str] = field(default_factory=list)     # full_time, contract, ...
    sort_by: str = "recent"                    # recent | relevant
    max_pages: int = 5                         # 25 vagas por página

    # ------------------------------------------------------------ modo de navegação
    # "scripted": o CÓDIGO (Playwright) clica nas vagas e no formulário; o Ollama só responde perguntas.
    #             Rápido, sem modelo de navegação (recomendado).
    # "agent"   : um agente browser-use (LLM) decide cada clique; exige um modelo local forte e rápido.
    navigation: str = "scripted"
    card_selector: str | None = None           # seletor CSS dos cards de vaga, se a detecção automática falhar
    max_dialog_steps: int = 12                 # etapas máximas do formulário Easy Apply por vaga
    skip_title_words: list[str] = field(default_factory=list)   # pula a vaga se o TÍTULO contiver uma destas
    skip_companies: list[str] = field(default_factory=list)     # pula a vaga se a EMPRESA for exatamente uma destas
    require_title_words: list[str] = field(default_factory=list)  # se preenchido: o TÍTULO precisa ter uma destas
    job_country: str = DEFAULT_JOB_COUNTRY       # país da vaga, enviado ao modelo em toda pergunta

    # ------------------------------------------------------------ limites / segurança
    max_applications: int = 25                 # por execução
    max_steps_per_job: int = 40                # passos máximos do agente por vaga
    max_consecutive_failures: int = 4          # aborta se falhar N vagas seguidas
    delay_between_jobs: tuple[int, int] = (20, 60)   # pausa aleatória (s) após cada candidatura
    dry_run: bool = False                      # True = percorre tudo mas NÃO envia

    # ------------------------------------------------------------ Ollama
    ollama_host: str = "http://localhost:11434"
    qa_model: str = "llama-job-bot"            # responde as perguntas do formulário
    nav_model: str = "llama-job-bot"           # modelo que NAVEGA (lê as páginas); pode ser outro
    nav_num_ctx: int = 32768                   # contexto SÓ das chamadas de navegação (browser-use 0.x)
    nav_use_vision: bool = False               # True só se nav_model aceitar imagens
    nav_flash_mode: bool = False               # True = mais rápido, mas alguns modelos locais deixam de emitir a ação
    nav_max_history: int = 8                   # passos anteriores mantidos no contexto (menos tokens por passo)
    nav_llm_timeout: int = 300                 # segundos por chamada ao modelo (modelo local é lento)
    qa_timeout: int = 120
    candidate_profile: str = ""                # texto extra com seus dados; vazio se já está no Modelfile
    # False: o modelo sempre tenta responder (só vira UNKNOWN se ele mesmo disser que não sabe).
    # True : instrui o modelo a responder UNKNOWN quando não tiver certeza -> vaga fica "needs_review".
    allow_unknown: bool = False

    # ------------------------------------------------------------ browser
    headless: bool = False                     # o 1º login precisa de janela visível
    cdp_port: int = 9333                       # porta de depuração (browser-use se conecta por ela)
    browser_channel: str | None = None         # "chrome" = usa o Google Chrome já instalado
    chrome_path: str | None = None             # ou o caminho do executável (opcional)
    profile_dir: Path = BASE_DIR / "browser_profile"   # o login do LinkedIn fica salvo aqui
    data_dir: Path = BASE_DIR / "data"         # jobs.json, cache e logs de perguntas

    # ------------------------------------------------------------ filtro de vagas (título / empresa)
    def skip_reason(self, title: str, company: str) -> str:
        """Motivo para pular a vaga pelos filtros do meu_config.py ('' = não pula)."""
        t, c = _fold(title), _fold(company)
        if self.require_title_words and not any(_word_rx(w).search(t) for w in self.require_title_words):
            return "título sem nenhuma das palavras obrigatórias"
        for w in self.skip_title_words:
            if _word_rx(w).search(t):
                return f'título contém "{w.strip()}"'
        for name in self.skip_companies:
            if _fold(name) == c:
                return f'empresa "{name.strip()}" na lista de exclusão'
        return ""

    # ------------------------------------------------------------ URL de cada página de resultados
    def page_url(self, page: int = 0) -> str:
        """URL da página `page` (0 = primeira). Usa `search_url` se existir; senão monta pelos filtros."""
        if not self.search_url:
            return self._build_url(page)

        raw = self.search_url.strip()
        if not raw.lower().startswith(("http://", "https://")):
            raise ValueError("search_url deve começar com https://")
        parts = urlsplit(raw)
        if page == 0:
            return raw                                   # exatamente como você forneceu
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["start"] = str(int(query.get("start", 0)) + page * 25)
        return urlunsplit(parts._replace(query=urlencode(query)))

    def _build_url(self, page: int) -> str:
        params: dict[str, str] = {
            "keywords": self.keywords,
            "sortBy": _code(_SORT, self.sort_by, "sort_by"),
        }
        if self.location:
            params["location"] = self.location
        if self.geo_id:
            params["geoId"] = self.geo_id
        if self.easy_apply:
            params["f_AL"] = "true"
        if self.workplace:
            params["f_WT"] = ",".join(_code(_WORKPLACE, w, "workplace") for w in self.workplace)
        if (tpr := _code(_DATE, self.date_posted, "date_posted")):
            params["f_TPR"] = tpr
        if self.experience:
            params["f_E"] = ",".join(_code(_EXPERIENCE, e, "experience") for e in self.experience)
        if self.job_type:
            params["f_JT"] = ",".join(_code(_JOB_TYPE, j, "job_type") for j in self.job_type)
        if page:
            params["start"] = str(page * 25)
        return "https://www.linkedin.com/jobs/search/?" + urlencode(params)


# =====================================================================
#  Suas configurações vêm de meu_config.py
# =====================================================================
def _load_user_settings() -> Config:
    try:
        import meu_config as u
    except ModuleNotFoundError:
        raise SystemExit("Falta o arquivo meu_config.py na pasta do bot. Extraia o zip de novo.")

    term = str(getattr(u, "SEARCH_TERM", "")).strip()
    url = getattr(u, "SEARCH_URL", None)
    kwargs: dict = dict(getattr(u, "EXTRA", {}) or {})
    kwargs["job_country"] = job_country_or_default(getattr(u, "JOB_COUNTRY", ""))
    if url:
        kwargs["search_url"] = url.replace("{term}", quote_plus(term))
    if term:
        kwargs.setdefault("keywords", term)               # usado só quando NÃO há SEARCH_URL
    for var, fld in (("SKIP_TITLE_WORDS", "skip_title_words"), ("SKIP_COMPANIES", "skip_companies"),
                     ("REQUIRE_TITLE_WORDS", "require_title_words")):
        items = [str(x) for x in (getattr(u, var, None) or []) if str(x).strip()]
        if items:
            kwargs[fld] = items
    try:
        return Config(**kwargs)
    except TypeError as e:
        valid = ", ".join(sorted(Config.__dataclass_fields__))
        raise SystemExit(f"Campo inválido em EXTRA no meu_config.py: {e}\nCampos válidos: {valid}")


CONFIG = _load_user_settings()

if __name__ == "__main__":
    print(CONFIG.page_url(0))
    print(CONFIG.page_url(1))
