import unittest

from pdr_import.fetch import discover_pdf_urls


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


if __name__ == "__main__":
    unittest.main()
