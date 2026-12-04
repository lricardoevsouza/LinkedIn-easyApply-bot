"""Testes do país da vaga (JOB_COUNTRY). Rodar: .venv/bin/python -m unittest discover -s tests"""
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import CONFIG, job_country_or_default  # noqa: E402
from ollama_qa import OllamaAnswerer  # noqa: E402


def _prompt(country: str) -> str:
    qa = OllamaAnswerer.__new__(OllamaAnswerer)          # sem conectar ao Ollama
    qa.cfg = replace(CONFIG, job_country=country, candidate_profile="", allow_unknown=False)
    return qa._prompt("Do you need visa sponsorship?", "choice", ["Yes", "No"], strict=False)


class JobCountryTest(unittest.TestCase):
    def test_vazio_vira_brazil(self):
        self.assertEqual(job_country_or_default(""), "Brazil")
        self.assertEqual(job_country_or_default(None), "Brazil")
        self.assertEqual(job_country_or_default("   "), "Brazil")

    def test_preenchido_usa_o_valor(self):
        self.assertEqual(job_country_or_default("Japan"), "Japan")
        self.assertEqual(job_country_or_default(" Hong Kong "), "Hong Kong")

    def test_prompt_comeca_com_o_pais(self):
        prompt = _prompt("Thailand")
        self.assertEqual(prompt.splitlines()[0], "Job location country: Thailand")
        self.assertIn("Do you need visa sponsorship?", prompt.splitlines()[1:])


if __name__ == "__main__":
    unittest.main()
