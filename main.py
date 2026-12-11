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
from datetime import datetime
from pathlib import Path

from browser_host import BrowserHost
from config import CONFIG, Config
from form_filler import FormFiller
from ollama_qa import OllamaAnswerer
from scripted import ScriptedRunner
from store import JobStore
from version import VERSION

log = logging.getLogger("bot")


async def run(cfg: Config) -> None:
    log.info("LinkedIn Bot versão %s | dry-run: %s | máx.: %d", VERSION, cfg.dry_run, cfg.max_applications)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)

    # 1) Ollama (só responde perguntas) — falha cedo se o modelo não existir
    answerer = OllamaAnswerer(cfg)
    answerer.warmup()

    # 2) Browser (Playwright é o dono); usa o login salvo, só pede login se não houver
    store = JobStore(cfg.data_dir / "jobs.json")
    stats: Counter = Counter()
    per_search: list[tuple[str, Counter]] = []
    started = datetime.now()
    end_reason = "concluída"
    host = BrowserHost(cfg)
    try:
        await host.start()
        await host.ensure_login()
        filler = FormFiller(host.context, answerer, cfg)

        searches = cfg.searches or [(cfg.search_url, cfg.job_country)]
        for n, (url, country) in enumerate(searches, 1):
            c = replace(cfg, search_url=url, job_country=country)
            answerer.cfg = filler.cfg = c
            log.info("##### Busca %d/%d | país enviado ao modelo: %s", n, len(searches), country)
            before = stats.copy()
            per_search.append((country, Counter()))
            runner = ScriptedRunner(c, host, filler, store, stats)
            try:
                await runner.run()
            finally:
                per_search[-1] = (country, stats - before)
            if runner.stop_all:
                end_reason = "parada antecipada (limite, login ou falhas seguidas)"
                break
    except asyncio.CancelledError:
        end_reason = "interrompida pelo usuário"
        raise
    except BaseException as e:
        end_reason = f"erro: {type(e).__name__}: {e}"
        raise
    finally:
        await host.close()
        log.info("Resumo: %s", dict(stats) or "nenhuma vaga processada")
        write_run_log(cfg.data_dir / "execucoes.log", cfg, started, end_reason, stats, per_search)


def _fmt(c: Counter) -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(c.items())) or "nenhuma vaga processada"


def write_run_log(path: Path, cfg: Config, started: datetime, end_reason: str,
                  stats: Counter, per_search: list[tuple[str, Counter]]) -> None:
    """Acrescenta ao arquivo um bloco com data/hora, duração e contagens desta execução."""
    ended = datetime.now()
    secs = int((ended - started).total_seconds())
    lines = [
        f"=== {started:%Y-%m-%d %H:%M:%S} -> {ended:%H:%M:%S} "
        f"({secs // 3600:d}h{secs % 3600 // 60:02d}m{secs % 60:02d}s) | versão {VERSION}"
        f" | {'DRY-RUN' if cfg.dry_run else 'real'} | máx. {cfg.max_applications} | {end_reason}",
        f"    Total: {_fmt(stats)}",
    ] + [f"    {country}: {_fmt(c)}" for country, c in per_search]
    try:
        with path.open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n\n")
        log.info("Log da execução gravado em %s", path)
    except OSError as e:
        log.warning("Não consegui gravar o log de execução (%s): %s", path, e)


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
