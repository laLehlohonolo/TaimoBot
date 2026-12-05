import test from "node:test";
import assert from "node:assert/strict";
import {
  clearPendingOrderAttempt,
  loadPendingOrderAttempt,
  savePendingOrderAttempt
} from "../src/pendingOrderStorage.js";

function createStorage() {
  const values = new Map();
  return {
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); }
  };
}

const attempt = {
  accountId: "TEST-001",
  fingerprint: '{"account_id":"TEST-001","symbol":"XAUUSD"}',
  clientOrderId: "WEB-RETRY-ONE"
};

test("restores the same pending key after a simulated page reload", () => {
  const storage = createStorage();
  assert.equal(savePendingOrderAttempt(storage, attempt, 1000), true);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-001", 2000), attempt);
});

test("rejects and clears a pending key belonging to another account", () => {
  const storage = createStorage();
  savePendingOrderAttempt(storage, attempt, 1000);
  assert.equal(loadPendingOrderAttempt(storage, "TEST-002", 2000), null);
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 2000), null);
});

test("rejects and clears malformed stored data", () => {
  const storage = createStorage();
  storage.setItem("taimobot.pending-paper-order.v1", "{not-json");
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 2000), null);
  assert.equal(storage.getItem("taimobot.pending-paper-order.v1"), null);
});

test("rejects invalid schemas and expired attempts", () => {
  const storage = createStorage();
  storage.setItem("taimobot.pending-paper-order.v1", JSON.stringify({ ...attempt, createdAt: "yesterday" }));
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 2000), null);
  savePendingOrderAttempt(storage, attempt, 1000);
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 1000 + 24 * 60 * 60 * 1000 + 1), null);
});

test("clears the pending key after a successful order response", () => {
  const storage = createStorage();
  savePendingOrderAttempt(storage, attempt, 1000);
  assert.equal(clearPendingOrderAttempt(storage), true);
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 2000), null);
});

test("an older in-flight success cannot clear a newer retry key", () => {
  const storage = createStorage();
  savePendingOrderAttempt(storage, attempt, 1000);
  const newerAttempt = { ...attempt, clientOrderId: "WEB-RETRY-TWO" };
  savePendingOrderAttempt(storage, newerAttempt, 2000);
  assert.equal(clearPendingOrderAttempt(storage, attempt.clientOrderId), false);
  assert.deepEqual(loadPendingOrderAttempt(storage, "TEST-001", 3000), newerAttempt);
});

test("successful response clears only its own pending key", () => {
  const storage = createStorage();
  savePendingOrderAttempt(storage, attempt, 1000);
  assert.equal(clearPendingOrderAttempt(storage, attempt.clientOrderId), true);
  assert.equal(loadPendingOrderAttempt(storage, "TEST-001", 2000), null);
});

test("storage failures do not crash order submission", () => {
  const brokenStorage = {
    getItem() { throw new Error("blocked"); },
    setItem() { throw new Error("blocked"); },
    removeItem() { throw new Error("blocked"); }
  };
  assert.equal(savePendingOrderAttempt(brokenStorage, attempt, 1000), false);
  assert.equal(loadPendingOrderAttempt(brokenStorage, "TEST-001", 2000), null);
  assert.equal(clearPendingOrderAttempt(brokenStorage), false);
});
