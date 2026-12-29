import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch
from urllib.error import HTTPError

from pdr_import.fetch import _download, _store_sources, discover_pdf_urls, fetch_current_sources, snapshot_local_sources


class Document:
    def __init__(self, _data):
        pass

    def __len__(self):
        return 1

    def close(self):
        pass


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

    def test_changed_official_page_discards_downloaded_pair(self):
        first = '<a href="/q1.pdf">Екзаменаційні питання</a><a href="/a.pdf">відповіді</a>'
        changed = '<a href="/q2.pdf">Екзаменаційні питання</a><a href="/a.pdf">відповіді</a>'
        with tempfile.TemporaryDirectory() as temporary, patch(
            "pdr_import.fetch._download", side_effect=[first.encode(), b"%PDF-question", b"%PDF-answer", changed.encode()]
        ):
            destination = Path(temporary) / "sources"
            with self.assertRaisesRegex(ValueError, "changed during download"):
                fetch_current_sources(destination)
            self.assertFalse(destination.exists())

    def test_complete_download_publishes_matching_snapshot(self):
        page = '<a href="/q.pdf">Екзаменаційні питання</a><a href="/a.pdf">відповіді</a>'
        with tempfile.TemporaryDirectory() as temporary, patch("pdr_import.fetch.pdfium.PdfDocument", Document), patch(
            "pdr_import.fetch._download", side_effect=[page.encode(), b"%PDF-question", b"%PDF-answer", page.encode()]
        ):
            destination = Path(temporary) / "sources"
            manifest = fetch_current_sources(destination)
            snapshot = destination / manifest["version"]
            self.assertEqual((snapshot / "questions.pdf").read_bytes(), b"%PDF-question")
            self.assertEqual((snapshot / "answers.pdf").read_bytes(), b"%PDF-answer")
            self.assertEqual((snapshot / "manifest.json").read_text(encoding="utf-8"),
                             (destination / "current.json").read_text(encoding="utf-8"))

    def test_failed_snapshot_write_leaves_no_partial_version_or_pointer(self):
        with tempfile.TemporaryDirectory() as temporary, patch("pdr_import.fetch.pdfium.PdfDocument", Document):
            destination = Path(temporary) / "sources"
            original_write = Path.write_bytes

            def fail_answer_write(path, data):
                if path.name == "answers.pdf":
                    raise OSError("disk write failed")
                return original_write(path, data)

            with patch.object(Path, "write_bytes", fail_answer_write):
                with self.assertRaisesRegex(OSError, "disk write failed"):
                    _store_sources(destination, {
                        "questions": ("https://hsc.gov.ua/q.pdf", b"%PDF-question"),
                        "answers": ("https://hsc.gov.ua/a.pdf", b"%PDF-answer"),
                    }, "29.10.2025 № 225", "https://hsc.gov.ua/page", local=False)
            self.assertFalse((destination / "current.json").exists())
            self.assertEqual(list(destination.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
