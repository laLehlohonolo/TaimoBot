import test from "node:test";
import assert from "node:assert/strict";
import {
  clearPendingOrderAttempt,
  loadPendingOrderAttempt,
  loadPendingOrderAttempts,
  savePendingOrderAttempt
} from "../src/pendingOrderStorage.js";

function createStorage() {
  const values = new Map();
  return {
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); },
    values
  };
}

const attempt = {
  accountId: "TEST-001",
  fingerprint: '{"account_id":"TEST-001","symbol":"XAUUSD"}',
  clientOrderId: "WEB-RETRY-ONE"
};
const key = accountId => "taimobot.pending-paper-order.v1:" + encodeURIComponent(accountId);

test("restores the same account-scoped pending key after a simulated page reload", () => {
  const storage = createStorage();
  assert.equal(savePendingOrderAttempt(storage, attempt, 1000), true);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-001", 2000), attempt);
});

test("switching accounts preserves each account's pending retry key", () => {
  const storage = createStorage();
  const other = { ...attempt, accountId: "TEST-002", clientOrderId: "WEB-RETRY-TWO" };
  savePendingOrderAttempt(storage, attempt, 1000);
  savePendingOrderAttempt(storage, other, 1000);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-002", 2000), other);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-001", 2000), attempt);
});

test("rejects and clears only the expired or malformed record for the selected account", () => {
  const storage = createStorage();
  storage.setItem(key("TEST-001"), "{not-json");
  savePendingOrderAttempt(storage, { ...attempt, accountId: "TEST-002" }, 1000);
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 2000), null);
  assert.equal(storage.getItem(key("TEST-001")), null);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-002", 2000), {
    ...attempt, accountId: "TEST-002"
  });
});

test("rejects expired account-scoped attempts", () => {
  const storage = createStorage();
  savePendingOrderAttempt(storage, attempt, 1000);
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 1000 + 24 * 60 * 60 * 1000 + 1), null);
});

test("migrates a valid legacy pending key without losing its account identity", () => {
  const storage = createStorage();
  storage.setItem("taimobot.pending-paper-order.v1", JSON.stringify({ ...attempt, createdAt: 1000 }));
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-001", 2000), attempt);
  assert.equal(storage.getItem("taimobot.pending-paper-order.v1"), null);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-001", 2000), attempt);
});

test("legacy key for another account remains recoverable after switching back", () => {
  const storage = createStorage();
  storage.setItem("taimobot.pending-paper-order.v1", JSON.stringify({ ...attempt, createdAt: 1000 }));
  assert.equal(loadPendingOrderAttempt(storage, "TEST-002", 2000), null);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-001", 2000), attempt);
});

test("clears only the successful account's pending key", () => {
  const storage = createStorage();
  const other = { ...attempt, accountId: "TEST-002", clientOrderId: "WEB-RETRY-TWO" };
  savePendingOrderAttempt(storage, attempt, 1000);
  savePendingOrderAttempt(storage, other, 1000);
  assert.equal(clearPendingOrderAttempt(storage, attempt.clientOrderId, attempt.accountId, 2000), true);
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 2000), null);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-002", 2000), other);
});

test("an older in-flight success cannot clear a newer retry key for the same account", () => {
  const storage = createStorage();
  savePendingOrderAttempt(storage, attempt, 1000);
  const newer = { ...attempt, clientOrderId: "WEB-RETRY-TWO" };
  savePendingOrderAttempt(storage, newer, 2000);
  assert.equal(clearPendingOrderAttempt(storage, attempt.clientOrderId, attempt.accountId, 3000), false);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-001", 3000), newer);
});

test("storage failures do not crash order submission", () => {
  const brokenStorage = {
    getItem() { throw new Error("blocked"); },
    setItem() { throw new Error("blocked"); },
    removeItem() { throw new Error("blocked"); }
  };
  assert.equal(savePendingOrderAttempt(brokenStorage, attempt, 1000), false);
  assert.equal(loadPendingOrderAttempt(brokenStorage, "TEST-001", 2000), null);
  assert.equal(clearPendingOrderAttempt(brokenStorage, attempt.clientOrderId, attempt.accountId), false);
});

test("keeps separate unresolved attempts when the participant changes order details", () => {
  const storage = createStorage();
  const changed = {
    ...attempt,
    fingerprint: '{"account_id":"TEST-001","symbol":"EURUSD"}',
    clientOrderId: "WEB-RETRY-TWO"
  };
  assert.equal(savePendingOrderAttempt(storage, attempt, 1000), true);
  assert.equal(savePendingOrderAttempt(storage, changed, 2000), true);
  assert.deepEqual(loadPendingOrderAttempts(storage, "TEST-001", 3000), [
    attempt,
    changed
  ]);
});

test("clearing one successful attempt preserves another unresolved attempt for that account", () => {
  const storage = createStorage();
  const changed = {
    ...attempt,
    fingerprint: '{"account_id":"TEST-001","symbol":"EURUSD"}',
    clientOrderId: "WEB-RETRY-TWO"
  };
  savePendingOrderAttempt(storage, attempt, 1000);
  savePendingOrderAttempt(storage, changed, 2000);
  assert.equal(clearPendingOrderAttempt(storage, attempt.clientOrderId, "TEST-001", 3000), true);
  assert.deepEqual(loadPendingOrderAttempts(storage, "TEST-001", 3000), [changed]);
});

test("saving a new key for the same order fingerprint replaces only that order's old key", () => {
  const storage = createStorage();
  const replacement = { ...attempt, clientOrderId: "WEB-RETRY-REPLACEMENT" };
  const other = {
    ...attempt,
    fingerprint: '{"account_id":"TEST-001","symbol":"EURUSD"}',
    clientOrderId: "WEB-RETRY-OTHER"
  };
  savePendingOrderAttempt(storage, attempt, 1000);
  savePendingOrderAttempt(storage, other, 1000);
  savePendingOrderAttempt(storage, replacement, 2000);
  assert.deepEqual(loadPendingOrderAttempts(storage, "TEST-001", 3000), [
    other,
    replacement
  ]);
});

test("migrates a previous account-scoped single-record key to the multi-attempt format", () => {
  const storage = createStorage();
  storage.setItem(key("TEST-001"), JSON.stringify({ ...attempt, createdAt: 1000 }));
  assert.deepEqual(loadPendingOrderAttempts(storage, "TEST-001", 2000), [attempt]);
  assert.ok(Array.isArray(JSON.parse(storage.getItem(key("TEST-001")))));
});
