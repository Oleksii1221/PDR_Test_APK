import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch
from urllib.error import HTTPError

from pdr_import.fetch import _download, discover_pdf_urls, snapshot_local_sources


class SourceDiscoveryTests(unittest.TestCase):
    def test_finds_current_question_and_answer_links(self):
        html = """
        <p>Затверджені наказом від 29.10.2025 № 225</p>
        <a href="/wp-content/uploads/questions.pdf">Екзаменаційні питання</a>
        <a href="/wp-content/uploads/answers.pdf">відповіді</a>
        """
        questions, answers, order = discover_pdf_urls(html)
        self.assertEqual(questions, "https://hsc.gov.ua/wp-content/uploads/questions.pdf")
        self.assertEqual(answers, "https://hsc.gov.ua/wp-content/uploads/answers.pdf")
        self.assertEqual(order, "29.10.2025 № 225")

    def test_rejects_unexpected_file_host(self):
        html = """
        <a href="https://example.com/questions.pdf">Екзаменаційні питання</a>
        <a href="/answers.pdf">відповіді</a>
        """
        with self.assertRaisesRegex(ValueError, "Unexpected PDF host"):
            discover_pdf_urls(html)

    def test_http_error_identifies_blocked_source_url(self):
        url = "https://hsc.gov.ua/questions.pdf"
        with patch("pdr_import.fetch.urlopen", side_effect=HTTPError(url, 403, "Forbidden", {}, None)):
            with self.assertRaisesRegex(OSError, "HTTP 403 while downloading https://hsc.gov.ua/questions.pdf"):
                _download(url)

    def test_local_pdf_snapshot_does_not_claim_a_live_download(self):
        class Document:
            def __init__(self, _data):
                pass

            def __len__(self):
                return 1

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as temporary, patch("pdr_import.fetch.pdfium.PdfDocument", Document):
            root = Path(temporary)
            questions = root / "questions.pdf"
            answers = root / "answers.pdf"
            questions.write_bytes(b"%PDF-question")
            answers.write_bytes(b"%PDF-answer")
            destination = root / "sources"
            manifest = snapshot_local_sources(destination, questions, answers)
            self.assertTrue(manifest["version"].endswith("-local"))
            self.assertIn("freshness_unverified", manifest["provenance"])
            self.assertIsNone(manifest["source_page"])
            self.assertFalse((destination / "current.json").exists())
            self.assertEqual((destination / manifest["version"] / "questions.pdf").read_bytes(), questions.read_bytes())


if __name__ == "__main__":
    unittest.main()
