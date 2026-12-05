import test from "node:test";
import assert from "node:assert/strict";
import { isSelectedAccount } from "../src/accountSelection.js";

test("renders account data when it matches the selected account", () => {
  assert.equal(isSelectedAccount({ account_id: "PAPER-001" }, "PAPER-001"), true);
});

test("hides account data when the selected account changes", () => {
  assert.equal(isSelectedAccount({ account_id: "PAPER-001" }, "PAPER-002"), false);
});

test("hides account data when no account is selected", () => {
  assert.equal(isSelectedAccount({ account_id: "PAPER-001" }, ""), false);
});

test("hides account data when account data has not loaded", () => {
  assert.equal(isSelectedAccount(null, "PAPER-001"), false);
});

test("fails closed for malformed selected account identifiers", () => {
  assert.equal(isSelectedAccount({ account_id: "PAPER-001" }, null), false);
  assert.equal(isSelectedAccount({ account_id: "PAPER-001" }, 123), false);
});
