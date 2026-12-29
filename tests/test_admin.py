from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest

from pdr_web.accounts import list_users
from pdr_web.admin import main


class AdminTests(unittest.TestCase):
    def test_manual_grant_and_revoke(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "accounts.sqlite3"
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--database", str(database), "create", "student", "--days", "30"]), 0)
            self.assertIn("Password:", output.getvalue())
            self.assertGreater(list_users(database)[0]["access_until"], 0)
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--database", str(database), "revoke", "student"]), 0)
            self.assertEqual(list_users(database)[0]["access_until"], 0)


if __name__ == "__main__":
    unittest.main()
