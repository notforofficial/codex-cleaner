from pathlib import Path
import unittest


class SkillBundleTest(unittest.TestCase):
    def test_every_installed_module_matches_the_cli_copy(self) -> None:
        root = Path(__file__).resolve().parents[1]
        bundled = root / "skills" / "codex-cleaner" / "scripts"
        modules = {p.name for p in bundled.glob("*.py")}
        self.assertEqual(modules, {"codex_cleaner.py", "archives.py", "workspaces.py",
                                   "disposal.py", "native_threads.py"})
        for name in modules:
            with self.subTest(module=name):
                self.assertEqual((root / "scripts" / name).read_bytes(), (bundled / name).read_bytes())


if __name__ == "__main__":
    unittest.main()
