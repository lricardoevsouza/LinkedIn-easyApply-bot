"""Orquestrador do bot de candidaturas no LinkedIn.

    python main.py              # roda com a URL/filtros de config.py
    python main.py --dry-run    # percorre as vagas e preenche as perguntas, mas NÃO envia
    python main.py --max 3      # para após 3 vagas (vale também no --dry-run)
    python main.py --agent      # usa o agente browser-use (LLM) em vez da navegação por código
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import random
from collections import Counter
from dataclasses import replace

from browser_host import BrowserHost
from config import CONFIG, Config
from form_filler import FormFiller
from ollama_qa import OllamaAnswerer
from store import JobStore
from version import VERSION

log = logging.getLogger("bot")


async def run_agent(cfg: Config, host: BrowserHost, filler: FormFiller, store: JobStore, stats: Counter) -> None:
    """Modo 'agent': um agente browser-use (LLM) escolhe a vaga e clica. Exige um bom modelo local."""
    from models import JobResult
    from navigator import apply_next_job, build_browser, build_llm, build_tools, close_browser

    llm, browser, tools = build_llm(cfg), build_browser(cfg, host.cdp_url), build_tools(filler)
    attempted_keys: set[str] = set()
    attempted_labels: list[str] = []
    label = lambda r: f"{r.title or '?'} @ {r.company or '?'}"  # noqa: E731
    failures, stop, relogins = 0, False, 0
    try:
        for page in range(cfg.max_pages):
            if stop:
                break
            url = cfg.page_url(page)
            log.info("=== Página %d/%d: %s", page + 1, cfg.max_pages, url)
            while not stop:
                if stats["applied"] + stats["dry_run"] >= cfg.max_applications:
                    log.info("Limite de %d vagas atingido.", cfg.max_applications)
                    stop = True
                    break
                skip = list(dict.fromkeys(attempted_labels + store.recent_labels()))[-60:]
                try:
                    result = await apply_next_job(browser, llm, tools, filler, cfg, url, skip)
                except Exception as e:  # noqa: BLE001
                    log.exception("Erro no agente")
                    result = JobResult(status="failed", reason=f"exception: {e}")

                if result.status == "no_more_jobs":
                    log.info("Sem mais vagas nesta página.")
                    break
                if result.status == "login_required":
                    if relogins >= 2 or cfg.headless:
                        log.error("Sessão expirada. Rode de novo (sem --headless) para entrar no LinkedIn.")
                        stop = True
                        break
                    relogins += 1
                    await host.ensure_login(force=True)
                    continue

                key = JobStore.key(result.title, result.company)
                if result.title.strip() and key in attempted_keys:
                    log.warning("Agente repetiu a vaga %s — contando como falha.", label(result))
                    failures += 1
                else:
                    if result.title.strip():
                        attempted_keys.add(key)
                        attempted_labels.append(label(result))
                        if result.status != "dry_run":
                            store.add(result)
                    stats[result.status] += 1
                    failures = failures + 1 if result.status == "failed" else 0
                    log.info("[%s] %s — %s", result.status.upper(), label(result), result.reason)

                if failures >= cfg.max_consecutive_failures:
                    log.error("%d falhas seguidas — abortando por segurança.", failures)
                    stop = True
                    break
                await asyncio.sleep(random.uniform(*cfg.delay_between_jobs) if result.status == "applied"
                                    else random.uniform(3, 8))
    finally:
        await close_browser(browser)


async def run(cfg: Config) -> None:
    log.info("LinkedIn Bot versão %s | navegação: %s | dry-run: %s", VERSION,
             getattr(cfg, "navigation", "scripted"), cfg.dry_run)
    log.info("País da vaga enviado ao modelo: %s", cfg.job_country)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)

    # 1) Ollama (só responde perguntas) — falha cedo se o modelo não existir
    answerer = OllamaAnswerer(cfg)
    answerer.warmup()

    # 2) Browser (Playwright é o dono); usa o login salvo, só pede login se não houver
    store = JobStore(cfg.data_dir / "jobs.json")
    stats: Counter = Counter()
    host = BrowserHost(cfg)
    await host.start()
    try:
        await host.ensure_login()
        filler = FormFiller(host.context, answerer, cfg)

        if getattr(cfg, "navigation", "scripted") == "agent":
            await run_agent(cfg, host, filler, store, stats)
        else:
            from scripted import ScriptedRunner
            await ScriptedRunner(cfg, host, filler, store, stats).run()
    finally:
        await host.close()
        log.info("Resumo: %s", dict(stats) or "nenhuma vaga processada")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="não envia candidaturas")
    ap.add_argument("--max", type=int, help="máximo de vagas nesta execução")
    ap.add_argument("--headless", action="store_true", help="browser sem janela (só após já ter logado)")
    ap.add_argument("--agent", action="store_true", help="navegação por agente browser-use (LLM)")
    args = ap.parse_args()

    cfg = CONFIG
    if args.dry_run:
        cfg = replace(cfg, dry_run=True)
    if args.max:
        cfg = replace(cfg, max_applications=args.max)
    if args.headless:
        cfg = replace(cfg, headless=True)
    if args.agent:
        cfg = replace(cfg, navigation="agent")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        asyncio.run(run(cfg))
    except KeyboardInterrupt:
        log.info("Interrompido pelo usuário.")


if __name__ == "__main__":
    main()
