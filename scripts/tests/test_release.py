import tempfile
import unittest
from pathlib import Path

from scripts import release

PROJECT = "MARKETING_VERSION = 1.0;\n\tOTHER = 1;\nMARKETING_VERSION = 0.1.0;\n"


class MarketingVersionTests(unittest.TestCase):
    def test_every_configuration_gets_the_version(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "project.pbxproj"
            path.write_text(PROJECT)
            release.set_marketing_version(path, "0.3.0")
            self.assertEqual(
                path.read_text(),
                "MARKETING_VERSION = 0.3.0;\n\tOTHER = 1;\nMARKETING_VERSION = 0.3.0;\n",
            )

    def test_project_without_a_version_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "project.pbxproj"
            path.write_text("OTHER = 1;\n")
            with self.assertRaises(SystemExit):
                release.set_marketing_version(path, "0.3.0")

    def test_ios_version_matches_the_backend_version(self):
        from backend.app.version import __version__

        versions = set(release.re.findall(r"MARKETING_VERSION = ([^;]+);", release.IOS_PROJECT.read_text()))
        self.assertEqual(versions, {__version__})

    def test_cli_version_matches_the_backend_version(self):
        from backend.app.version import __version__

        self.assertIn(f'\nversion = "{__version__}"\n', release.CLI_PYPROJECT.read_text())


if __name__ == "__main__":
    unittest.main()
