"""Policy display must fail closed when its source or deployment drifts."""
import copy
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_policy_catalog", ROOT / "scripts/build_policy_catalog.py")
catalog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(catalog)


class PolicyCatalogTests(unittest.TestCase):
    def setUp(self):
        self.bundle = json.loads(catalog.DESTINATION.read_text())

    def test_saved_catalog_matches_every_source_and_rule(self):
        catalog.validate_bundle(self.bundle, self.bundle["provenance"]["image_uri"])

    def test_different_runtime_image_requires_a_new_snapshot(self):
        with self.assertRaisesRegex(ValueError, "comparison image"):
            catalog.validate_bundle(self.bundle, "repo@sha256:different")

    def test_edited_file_or_rule_cannot_be_published_as_actual_source(self):
        changed = copy.deepcopy(self.bundle)
        changed["files"][0]["content"] = changed["files"][0]["content"].replace("forbid", "permit")
        with self.assertRaisesRegex(ValueError, "differs"):
            catalog.validate_bundle(changed)
        changed = copy.deepcopy(self.bundle)
        changed["rules"][0]["source"] += "\n// changed"
        with self.assertRaisesRegex(ValueError, "rule catalog"):
            catalog.validate_bundle(changed)

    def test_missing_policy_file_is_rejected(self):
        self.bundle["files"].pop()
        with self.assertRaisesRegex(ValueError, "unexpected files"):
            catalog.validate_bundle(self.bundle)


if __name__ == "__main__":
    unittest.main()
