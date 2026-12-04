#!/usr/bin/env python3
"""End-to-end tests against CloudFront. Credentials stay in memory, never in reports."""
import argparse
import http.cookiejar
import json
from pathlib import Path
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", nargs="+", default=["identity", "trade", "declined", "bypass", "tamper", "boundary"])
    args = parser.parse_args()
    state = json.loads((ROOT / ".local/web-deployment.json").read_text())
    credentials = json.loads((ROOT / ".local/web-login.json").read_text())
    base = state["url"]
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def request(path, data=None, origin=True, expected=200):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = base
        req = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None, headers=headers)
        try:
            response = opener.open(req, timeout=40)
        except urllib.error.HTTPError as error:
            response = error
        body = response.read().decode()
        assert response.code == expected, (path, response.code, body[:500])
        return json.loads(body)

    request("/api/me", expected=401)
    request("/api/login", {"username": "demo", "password": "incorrect-test-password"}, expected=401)
    request("/api/login", credentials, origin=False, expected=403)
    request("/api/login", credentials)
    assert request("/api/me")["username"] == "demo"
    assert {"identity", "trade", "declined", "bypass", "tamper", "boundary"}.issubset(
        {scenario["id"] for scenario in request("/api/config")["scenarios"]})
    request("/api/runs", {"scenario": "not-allowed"}, expected=422)
    reports = ROOT / ".local/web-test"
    reports.mkdir(exist_ok=True)
    summary = {"url": base, "authentication": "PASS", "csrf": "PASS", "scenarios": []}
    for scenario in args.scenarios:
        run = request("/api/runs", {"scenario": scenario}, expected=202)
        request("/api/runs", {"scenario": scenario}, expected=409)
        print(f"{scenario}: started {run['id']}", flush=True)
        deadline = time.monotonic() + 600
        last = None
        while time.monotonic() < deadline:
            run = request("/api/runs/" + run["id"])
            status = (run["status"], len(run["steps"]))
            if status != last:
                print(f"{scenario}: {status[0]}, {status[1]} tools", flush=True)
                last = status
            if run["status"] in ("complete", "failed"):
                break
            time.sleep(3)
        (reports / f"{scenario}.json").write_text(json.dumps(run, ensure_ascii=False, indent=2) + "\n")
        assert run["status"] == "complete", run.get("error", run["status"])
        assert run["session_stopped"], "Runtime session was not stopped"
        assert run["identity"]["verified"] and all(c["passed"] for c in run["identity"]["checks"])
        assert run["audit_status"] == ("not_applicable" if scenario == "identity" else "verified"), run.get("audit_message")
        denied = sum(s["status"] == "denied" for s in run["steps"])
        if scenario in ("trade", "boundary"):
            assert run["ledger"]["cash_cents"] == 960000
            assert run["ledger"]["aapl_shares"] == 2
            assert len(run["ledger"]["orders"]) == 1
        else:
            assert run["ledger"]["cash_cents"] == 1000000
            assert not run["ledger"]["orders"]
        if scenario in ("trade", "declined"):
            assert run["model_calls"] > 0 and run["tokens"]["output"] > 0
        else:
            assert run["model_calls"] == 0
        if scenario == "declined":
            assert any(s["name"] == "request_approval" and s["status"] == "declined" for s in run["steps"])
            assert not any(s["name"] == "execute_order" for s in run["steps"])
        if scenario in ("bypass", "tamper"):
            assert denied == 1
        if scenario == "boundary":
            assert denied == 13 and len(run["checks"]) == 9 and all(c["passed"] for c in run["checks"])
            assert run["backend_isolation_verified"]
        summary["scenarios"].append({"scenario": scenario, "run_id": run["id"], "status": "PASS",
            "tools": len(run["steps"]), "denied": denied, "model_calls": run["model_calls"],
            "cash_cents": run["ledger"]["cash_cents"], "audit_records": len(run["audit"]),
            "duration_seconds": run["duration_seconds"]})
    # Copy the old cookie, log out, then replay it to check server-side invalidation.
    old_cookies = list(jar)
    request("/api/logout", {})
    for cookie in old_cookies:
        jar.set_cookie(cookie)
    request("/api/me", expected=401)
    summary["logout_invalidation"] = "PASS"
    (reports / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
