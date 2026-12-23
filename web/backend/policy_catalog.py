"""Read-only policy evidence shipped with the web backend."""
from functools import lru_cache
import json
import os
from pathlib import Path


@lru_cache(maxsize=1)
def load_bundle():
    return json.loads(Path(__file__).with_name("policy_bundle.json").read_text())


def public_policy():
    bundle = load_bundle()
    return {**bundle, "active_image_matches":
            os.environ.get("COMPARE_IMAGE_URI") == bundle["provenance"]["image_uri"]}
