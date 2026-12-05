import test from "node:test";
import assert from "node:assert/strict";
import { isOrderPreviewForAccount } from "../src/orderPreview.js";

test("accepts a preview for its originating account", () => {
  assert.equal(isOrderPreviewForAccount({ account_id: "PAPER-001" }, "PAPER-001"), true);
});

test("rejects a preview created for a different account", () => {
  assert.equal(isOrderPreviewForAccount({ account_id: "PAPER-001" }, "PAPER-002"), false);
});

test("rejects a missing preview", () => {
  assert.equal(isOrderPreviewForAccount(null, "PAPER-001"), false);
});

test("fails closed when the selected account identifier is missing or malformed", () => {
  const preview = { account_id: "PAPER-001" };
  assert.equal(isOrderPreviewForAccount(preview, ""), false);
  assert.equal(isOrderPreviewForAccount(preview, null), false);
  assert.equal(isOrderPreviewForAccount(preview, 123), false);
});
