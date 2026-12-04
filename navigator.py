"""Navegação no LinkedIn com browser-use.

O browser-use só NAVEGA: abre a busca, escolhe a vaga, clica em Easy Apply e em
Next/Review/Submit. As perguntas do formulário NÃO são respondidas por ele: em cada etapa
o agente chama a tool `fill_form_questions` (form_filler.py), que lê cada pergunta, envia
SÓ o texto dela ao Ollama, espera a resposta e escreve no campo.

Pensado para browser-use 0.x (versão fixada em requirements.txt).
"""
from __future__ import annotations

import inspect
import logging
from importlib.metadata import version

from browser_use import Agent, Browser, Tools

from config import Config
from form_filler import FormFiller
from models import JobResult

log = logging.getLogger("bot.navigator")

VALID_STATUS = {
    "applied", "skipped", "needs_review", "failed",
    "no_more_jobs", "login_required", "dry_run",
}

EXTRA_SYSTEM_RULES = """
You operate a LinkedIn job-application assistant.
- Stay on linkedin.com. Never follow links to external company sites.
- Never upload or change any file, never edit the LinkedIn profile, never message recruiters.
- Never click 'Easy Apply' yourself: use the tool `open_easy_apply`.
- Never type or select answers to application questions yourself: use the tool `fill_form_questions`.
- Never click ads or 'Promoted' items. Do only what the task says.
"""

FILL_TOOL_DESCRIPTION = (
    "Fill ALL unanswered questions of the CURRENT step of the Easy Apply dialog. Takes no arguments: "
    "it reads the questions itself, asks the AI assistant one question at a time, types/selects each "
    "answer in the form, and returns a short report starting with FILLED, NO_QUESTIONS, UNKNOWN, "
    "STUCK, NO_DIALOG or ERROR. Never fill answers yourself."
)


OPEN_TOOL_DESCRIPTION = (
    "Click the 'Easy Apply' button of the job currently selected in the right panel and wait for the "
    "application dialog to open. Takes no arguments. Returns a report starting with OPENED, NOT_FOUND "
    "(no Easy Apply: finish as skipped) or ERROR. Never click Easy Apply yourself."
)


# ----------------------------------------------------------------------- fábricas
def _bu_major() -> int:
    return int(version("browser-use").split(".")[0])


def build_llm(cfg: Config):
    """LLM que dirige a navegação (é ele, e só ele, que lê o conteúdo das páginas)."""
    if _bu_major() >= 1:  # 1.x removeu ChatOllama -> endpoint OpenAI-compatível do Ollama
        from browser_use import ChatOpenAI
        # Em 1.x o contexto não é configurável aqui: use num_ctx no Modelfile ou OLLAMA_CONTEXT_LENGTH.
        return ChatOpenAI(cfg.nav_model, base_url=f"{cfg.ollama_host}/v1", api_key="ollama")

    from browser_use import ChatOllama
    return ChatOllama(
        model=cfg.nav_model,
        host=cfg.ollama_host,
        timeout=300,
        ollama_options={"num_ctx": cfg.nav_num_ctx},   # só nas chamadas de navegação
    )


def build_browser(cfg: Config, cdp_url: str) -> Browser:
    """Conecta ao Chromium aberto por browser_host.py (mesmas abas, mesmo login)."""
    return Browser(
        cdp_url=cdp_url,
        keep_alive=True,                                # mantém o browser aberto entre os agentes
        allowed_domains=["linkedin.com", "*.linkedin.com"],
    )


def build_tools(filler: FormFiller) -> Tools:
    """Única ponte entre o agente e o preenchimento de perguntas."""
    tools = Tools()

    @tools.action(description=FILL_TOOL_DESCRIPTION)
    async def fill_form_questions() -> str:
        message = (await filler.fill_step()).message()
        log.info("fill_form_questions -> %s", message[:200])
        return message

    @tools.action(description=OPEN_TOOL_DESCRIPTION)
    async def open_easy_apply() -> str:
        message = await filler.open_easy_apply()
        log.info("open_easy_apply -> %s", message[:200])
        return message

    return tools


async def close_browser(browser: Browser) -> None:
    for name in ("kill", "stop", "close"):
        fn = getattr(browser, name, None)
        if fn is None:
            continue
        try:
            await fn()
            return
        except Exception as e:  # noqa: BLE001
            log.debug("browser.%s() falhou: %s", name, e)


# ----------------------------------------------------------------------- tarefa do agente
def _supported_agent_kwargs(**kw) -> dict:
    """Só repassa ao Agent os parâmetros que a versão instalada do browser-use aceita."""
    accepted = set(inspect.signature(Agent.__init__).parameters)
    skipped = [k for k in kw if k not in accepted]
    if skipped:
        log.info("Parâmetros ignorados nesta versão do browser-use: %s", skipped)
    return {k: v for k, v in kw.items() if k in accepted}


def _apply_task(cfg: Config, url: str, skip_labels: list[str]) -> str:
    skip_block = "\n".join(f"  - {s}" for s in skip_labels) or "  (none)"
    if cfg.dry_run:
        submit_rule = (
            "DRY RUN: NEVER click the final submit button. When you reach the Review step, "
            "close the dialog, click 'Discard' and finish with status 'dry_run'."
        )
    else:
        submit_rule = "On the final Review step click 'Submit application' ('Enviar candidatura')."

    return f"""
Open this LinkedIn job search results page: {url}
The LinkedIn interface may be in English or Portuguese. You must apply to exactly ONE job, then stop.

0. If a dialog is open (Easy Apply, 'Save this application?'), close it and click 'Discard' ('Descartar').
   If a login / sign-in page is shown, finish immediately with status 'login_required'.

1. PICK THE JOB. Go through the job cards in the left list from top to bottom (scroll the LIST, not the
   page, to load all cards). Choose the FIRST card that:
   - does NOT show the label 'Applied' / 'Candidatou-se' / 'Candidatura enviada' (those were already
     applied: IGNORE them completely), and
   - is NOT in this already-processed list (compare title and company):
{skip_block}
   If no card qualifies, or the page has no results, finish with status 'no_more_jobs'.

2. Click the card (one click). Wait for the right panel to show the job, then call the tool
   `open_easy_apply` (no arguments): it clicks 'Easy Apply' for you and waits for the dialog.
   - NOT_FOUND (already applied, or no Easy Apply button): do NOT apply; finish with status 'skipped'
     and a short reason. ERROR: click 'Easy Apply' yourself once.
   - OPENED: the report contains the job title and company; use them in your final answer.

3. With the dialog open, repeat for EVERY step of the dialog:
   a) If the step shows the Resume selection: select the MOST RECENTLY uploaded resume (the first / top
      one in the list, usually already selected). NEVER upload a new file.
   b) Call the tool `fill_form_questions` ONCE (no arguments). It answers every question of the step by
      itself. Do NOT type or select any answer yourself.
   c) Read its report:
      - starts with UNKNOWN or STUCK: close the dialog, click 'Discard' and finish with status
        'needs_review' (put the question in `reason`).
      - starts with NO_DIALOG: click 'Easy Apply' and try again.
      - starts with TOOL_BROKEN: do NOT call the tool again; close the dialog, click 'Discard' and
        finish with status 'failed'.
      - starts with ERROR: call the tool one more time; if it fails again, discard and finish 'failed'.
      - FILLED or NO_QUESTIONS: go on.
   d) Click 'Next' ('Avançar') or 'Review' ('Revisar'). If red validation errors appear, call
      `fill_form_questions` again (it re-answers the invalid fields) and click Next again.
   e) {submit_rule}

4. After submitting, when you see the confirmation ('Application sent' / 'Candidatura enviada'), close
   the confirmation dialog and finish with status 'applied'.

If something breaks and you cannot continue, close the dialog, click 'Discard' and finish with status
'failed' and the reason.

FINAL ANSWER: JSON with status (applied | skipped | needs_review | failed | no_more_jobs |
login_required | dry_run), title, company, reason.
""".strip()


def _parse_result(history) -> JobResult:
    out = getattr(history, "structured_output", None)
    if not isinstance(out, JobResult):
        raw = history.final_result()
        try:
            out = JobResult.model_validate_json(raw) if raw else None
        except Exception:  # noqa: BLE001
            out = None
    if out is None:
        return JobResult(status="failed", reason="agent finished without a valid result")
    out.status = out.status.strip().lower()
    if out.status not in VALID_STATUS:
        out.reason = f"unexpected status '{out.status}'. {out.reason}".strip()
        out.status = "failed"
    return out


async def apply_next_job(
    browser: Browser, llm, tools: Tools, filler: FormFiller, cfg: Config, url: str, skip_labels: list[str]
) -> JobResult:
    """Um agente novo por vaga: contexto pequeno = menos erros em modelos locais."""
    filler.reset()
    agent = Agent(
        task=_apply_task(cfg, url, skip_labels),
        llm=llm,
        browser=browser,
        tools=tools,
        output_model_schema=JobResult,
        use_vision=cfg.nav_use_vision,
        extend_system_message=EXTRA_SYSTEM_RULES,
        **_supported_agent_kwargs(
            flash_mode=cfg.nav_flash_mode,
            max_history_items=cfg.nav_max_history,
            llm_timeout=cfg.nav_llm_timeout,
            step_timeout=cfg.nav_llm_timeout + 60,
        ),
    )
    history = await agent.run(max_steps=cfg.max_steps_per_job)
    return _parse_result(history)
