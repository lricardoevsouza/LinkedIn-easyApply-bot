"""Memória entre execuções (data/jobs.json): evita reaplicar/reabrir a mesma vaga."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path


class JobStore:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, dict] = json.loads(path.read_text("utf-8")) if path.exists() else {}

    @staticmethod
    def key(title: str, company: str, job_id: str = "") -> str:
        if job_id:
            return f"id:{job_id}"
        return re.sub(r"\s+", " ", f"{title}|{company}".strip().lower())

    def known(self, key: str) -> bool:
        """Já tratada antes? (as que falharam são retentadas)."""
        return key in self.data and self.data[key]["status"] != "failed"

    def add(self, r) -> None:
        key = self.key(r.title, r.company, getattr(r, "job_id", ""))
        self.data[key] = {
            "title": r.title, "company": r.company, "status": r.status,
            "reason": r.reason, "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")

    def recent_labels(self, n: int = 40) -> list[str]:
        """Vagas já tratadas em execuções anteriores (usado só no modo agent)."""
        rows = [v for v in self.data.values() if v["status"] != "failed"]
        rows.sort(key=lambda v: v["ts"], reverse=True)
        return [f'{v["title"]} @ {v["company"]}' for v in rows[:n]]


# --------------------------------------------------------------------- limpeza pela linha de comando
def _clean_cli(argv: list[str] | None = None) -> None:
    """Apaga vagas do jobs.json para o bot reavaliá-las.
        python store.py clean needs_review           apaga as vagas com esse status (aceita vários)
        python store.py clean --not-applied          apaga todas que NÃO são "applied"
    """
    import argparse

    from config import CONFIG

    ap = argparse.ArgumentParser(prog="bash run.sh clean", description=_clean_cli.__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("status", nargs="*", help="status a apagar (ex.: failed needs_review skipped)")
    ap.add_argument("--not-applied", action="store_true", help='apaga todas as vagas que não são "applied"')
    args = ap.parse_args(argv)
    if bool(args.status) == args.not_applied:
        ap.error('informe um ou mais status OU --not-applied')

    store = JobStore(CONFIG.data_dir / "jobs.json")
    if args.not_applied:
        drop = {k for k, v in store.data.items() if v["status"] != "applied"}
    else:
        wanted = {s.strip().lower() for s in args.status}
        drop = {k for k, v in store.data.items() if v["status"].lower() in wanted}
    if not drop:
        print("Nenhuma vaga com esse status. Nada foi apagado.")
        return
    for k in drop:
        del store.data[k]
    store.path.write_text(json.dumps(store.data, ensure_ascii=False, indent=1), "utf-8")
    print(f"{len(drop)} vaga(s) apagada(s) de {store.path.name}; restam {len(store.data)}. "
          "Na próxima execução o bot reavalia essas vagas.")


if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["clean"]:
        _clean_cli(sys.argv[2:])
    else:
        print("Uso: bash run.sh clean <status...> | bash run.sh clean --not-applied")
