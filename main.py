"""Orquestrador do bot de candidaturas no LinkedIn.

    python main.py              # roda com as URLs/filtros do meu_config.py
    python main.py --dry-run    # percorre as vagas e preenche as perguntas, mas NÃO envia
    python main.py --max 3      # para após 3 vagas (vale também no --dry-run)
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from collections import Counter
from dataclasses import replace

from browser_host import BrowserHost
from config import CONFIG, Config
from form_filler import FormFiller
from ollama_qa import OllamaAnswerer
from scripted import ScriptedRunner
from store import JobStore
from version import VERSION

log = logging.getLogger("bot")


async def run(cfg: Config) -> None:
    log.info("LinkedIn Bot versão %s | dry-run: %s", VERSION, cfg.dry_run)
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

        searches = cfg.searches or [(cfg.search_url, cfg.job_country)]
        for n, (url, country) in enumerate(searches, 1):
            c = replace(cfg, search_url=url, job_country=country)
            answerer.cfg = filler.cfg = c
            log.info("##### Busca %d/%d | país enviado ao modelo: %s", n, len(searches), country)
            runner = ScriptedRunner(c, host, filler, store, stats)
            await runner.run()
            if runner.stop_all:
                break
    finally:
        await host.close()
        log.info("Resumo: %s", dict(stats) or "nenhuma vaga processada")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="não envia candidaturas")
    ap.add_argument("--max", type=int, help="máximo de vagas nesta execução")
    ap.add_argument("--headless", action="store_true", help="browser sem janela (só após já ter logado)")
    args = ap.parse_args()

    cfg = CONFIG
    if args.dry_run:
        cfg = replace(cfg, dry_run=True)
    if args.max:
        cfg = replace(cfg, max_applications=args.max)
    if args.headless:
        cfg = replace(cfg, headless=True)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        asyncio.run(run(cfg))
    except KeyboardInterrupt:
        log.info("Interrompido pelo usuário.")


if __name__ == "__main__":
    main()
