"""Testes dos filtros de título. Rodar: .venv/bin/python -m unittest discover -s tests"""
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import CONFIG  # noqa: E402

CFG = replace(CONFIG, require_title_words=[], skip_companies=[], skip_title_words=["Intern", "Lead"],
              main_language="Java", skip_other_languages=["Python", "React", "Golang", "Data"])


class TitleFiltersTest(unittest.TestCase):
    def test_java_nunca_pulada_por_outra_linguagem(self):
        for t in ("Backend Java/Python Senior", "Java React Full Stack Developer", "Data Engineer (Java/Spark)"):
            self.assertEqual(CFG.skip_reason(t, "X"), "", t)

    def test_outra_linguagem_sem_java_e_pulada(self):
        for t in ("Python Developer", "Senior Golang Engineer", "JavaScript Developer (React)"):
            self.assertNotEqual(CFG.skip_reason(t, "X"), "", t)

    def test_nivel_pula_mesmo_com_java(self):
        self.assertNotEqual(CFG.skip_reason("Java Developer Intern", "X"), "")


if __name__ == "__main__":
    unittest.main()
