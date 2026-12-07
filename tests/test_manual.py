"""The manual's layout (0.7.3): SKILL.md is the index every session reads, manual/*.md holds the detail.

These checks keep the split honest: every topic file is listed in SKILL.md's "Detailed guides" table and every
listed file exists, SKILL.md stays small, CLAUDE.md does not pull the whole manual into every session again, and a
section mentioned by name points at the file it lives in.
"""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MANUAL = REPO / "manual"


def text(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


class ManualLayoutTest(unittest.TestCase):
    def test_table_lists_every_file_and_only_existing_ones(self):
        skill = text(REPO / "SKILL.md")
        table = skill[skill.index("## Detailed guides"):]
        table = table[:table.index("\n## ")]
        listed = re.findall(r"^\| `manual/([a-z0-9-]+\.md)` \|", table, re.M)
        on_disk = sorted(p.name for p in MANUAL.glob("*.md"))
        self.assertEqual(sorted(listed), on_disk)
        self.assertEqual(len(listed), len(set(listed)))

    def test_skill_stays_an_index(self):
        skill = text(REPO / "SKILL.md")
        self.assertLess(skill.count("\n"), 500, "SKILL.md is read by every Premiere session: move detail to manual/")
        self.assertLess(len(skill.encode("utf-8")), 60_000)

    def test_claude_md_does_not_import_the_manual(self):
        claude = text(REPO / "CLAUDE.md")
        self.assertIsNone(re.search(r"^@\S*SKILL\.md", claude, re.M), "an @import loads the file into every session")
        self.assertIn("manual/", claude)

    def test_topic_files_name_their_place(self):
        for path in MANUAL.glob("*.md"):
            with self.subTest(file=path.name):
                body = text(path)
                self.assertTrue(body.startswith("# "), "a topic file starts with its title")
                self.assertIn("Start at `SKILL.md`", body)
                self.assertNotIn("\r", body)
                self.assertTrue(body.endswith("\n") and not body.endswith("\n\n"))

    def test_section_mentions_point_at_their_file(self):
        """A quoted section title that lives in another file is followed by that file's name."""
        homes = {}
        for path in MANUAL.glob("*.md"):
            for h in re.findall(r"^## (.+)$", text(path), re.M):
                homes[h] = path.name
        for path in [REPO / "SKILL.md"] + sorted(MANUAL.glob("*.md")):
            body = text(path)
            for m in re.finditer(r'"([A-Z][^"\n]{3,60})"', body):
                target = next((f for h, f in homes.items() if h.startswith(m.group(1))), None)
                if target is None or target == path.name:
                    continue
                with self.subTest(file=path.name, ref=m.group(1)):
                    self.assertIn(f"manual/{target}", body[m.end():m.end() + 40])


if __name__ == "__main__":
    unittest.main()
