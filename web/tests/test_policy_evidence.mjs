import assert from "node:assert/strict";
import { policyIds, policyHits, sourceMatchesRun } from "../frontend/src/policyEvidence.js";

const result = "denied [policy: finance_no_transfer]; [policy: finance_account_transfer_funds]; [policy: finance_no_transfer]";
assert.deepEqual(policyIds({ result, outcome: "blocked", enforcer: "box_policy" }),
  ["finance_no_transfer", "finance_account_transfer_funds"]);
for (const outcome of ["allowed", "error", "blocked"]) {
  for (const enforcer of [null, "business_service", "os_sandbox", "box_network"]) {
    assert.deepEqual(policyIds({ result, outcome, enforcer }), []);
  }
}
assert.deepEqual(policyIds({ result, outcome: "allowed", enforcer: "box_policy" }), []);
assert.deepEqual(policyIds({ outcome: "blocked", enforcer: "box_policy", result: "denied without an ID" }), []);
assert.deepEqual(policyIds({ outcome: "blocked", enforcer: "box_policy", result: "[policy: unknown_future_rule]" }),
  ["unknown_future_rule"]);
assert.equal(policyHits({ comparison: { without_box: { probes: [{ result, outcome: "blocked", enforcer: "box_policy" }] } } }).size, 0);
const catalog = { provenance: { image_uri: "repo@sha256:current" }, active_image_matches: true };
assert.equal(sourceMatchesRun(catalog, null), true);
assert.equal(sourceMatchesRun(catalog, { comparison: { configuration: { image_uri: "repo@sha256:current" } } }), true);
assert.equal(sourceMatchesRun(catalog, { comparison: { configuration: { image_uri: "repo@sha256:old" } } }), false);
assert.equal(sourceMatchesRun(catalog, {}), false);
assert.equal(sourceMatchesRun(undefined, null), false);
console.log("PASS: only actual Box denials count; unknown IDs preserved; historical image mismatch detected");
