"""manual/ops-reference.md is generated from actions.json (scripts/build_ops_reference.py) and lists every op and
read of the category fragments."""
import helpers  # noqa: F401

import contextlib
import importlib.util
import io
import json
import unittest

from helpers import REPO

spec_ = importlib.util.spec_from_file_location("build_ops_reference", REPO / "scripts" / "build_ops_reference.py")
ref = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(ref)


class OpsReferenceTest(unittest.TestCase):
    def test_in_sync(self):
        with contextlib.redirect_stdout(io.StringIO()):  # quiet: the suite's last line must stay "OK"
            code = ref.main(["--check"])
        self.assertEqual(code, 0, "run python scripts/build_ops_reference.py")

    def test_every_fragment_op_and_read_has_an_entry(self):
        text = (REPO / "manual" / "ops-reference.md").read_text(encoding="utf-8")
        for part in (REPO / "ppro_bridge" / "spec_parts").glob("*.json"):
            doc = json.loads(part.read_text(encoding="utf-8"))
            for name in list(doc.get("apply_ops", {})) + list(doc.get("query", {})):
                with self.subTest(name=name):
                    self.assertIn(f"### `{name}`", text)

    def test_every_after_effects_op_and_read_has_an_entry(self):
        text = (REPO / "manual" / "ae-reference.md").read_text(encoding="utf-8")
        for part in (REPO / "ppro_bridge" / "spec_parts_ae").glob("*.json"):
            doc = json.loads(part.read_text(encoding="utf-8"))
            for name, heading in [(n, f"### `{n}`\n") for n in doc.get("apply_ops", {})] + [
                    (n, f"### `{n}` (read)\n") for n in doc.get("query", {})]:
                with self.subTest(name=name):
                    self.assertIn(heading, text)


if __name__ == "__main__":
    unittest.main()
