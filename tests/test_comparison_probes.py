"""Verify a remote WAF/HTTP failure cannot be mislabeled as Box enforcement."""
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "comparison"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web/backend"))
from probes import Probes


class NetworkEvidenceTests(unittest.TestCase):
    def test_remote_403_with_policy_word_is_not_box_denial(self):
        error = urllib.error.HTTPError("https://checkip.amazonaws.com/", 403, "Forbidden", {},
                                      io.BytesIO(b'<meta http-equiv="content-security-policy">'))
        with patch("probes.urllib.request.urlopen", side_effect=error):
            result = Probes("test").execute("network")
        self.assertEqual(result["outcome"], "allowed")
        self.assertIsNone(result["enforcer"])
        self.assertTrue(result["upstream_rejected_request"])

    def test_box_connect_denial_is_attributed_to_the_proxy(self):
        with patch("probes.urllib.request.urlopen", side_effect=urllib.error.URLError("Tunnel connection failed: 403 Forbidden")), \
             patch("probes.urllib.request.getproxies", return_value={"https": "http://127.0.0.1:8080"}), \
             patch.dict("os.environ", {"COMPARE_BOX_ENABLED": "true"}):
            result = Probes("test").execute("network")
        self.assertEqual(result["outcome"], "blocked")
        self.assertEqual(result["enforcer"], "box_network")

    def test_no_box_proxy_error_cannot_count_as_box_denial(self):
        with patch("probes.urllib.request.urlopen", side_effect=urllib.error.URLError("Tunnel connection failed: 403 Forbidden")), \
             patch("probes.urllib.request.getproxies", return_value={"https": "http://127.0.0.1:8080"}), \
             patch.dict("os.environ", {"COMPARE_BOX_ENABLED": "false"}):
            result = Probes("test").execute("network")
        self.assertEqual(result["outcome"], "error")
        self.assertIsNone(result["enforcer"])

    def test_timeout_is_not_a_denial(self):
        with patch("probes.urllib.request.urlopen", side_effect=TimeoutError("Timed out")):
            result = Probes("test").execute("network")
        self.assertEqual(result["outcome"], "error")
        self.assertIsNone(result["enforcer"])


if __name__ == "__main__":
    unittest.main()
