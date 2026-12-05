import test from "node:test";
import assert from "node:assert/strict";
import { createOrderAttempt } from "../src/orderSubmission.js";

const order = {
  symbol: "xauusd",
  side: "buy",
  entry_price: 4000,
  stop_loss: 3990,
  take_profit: null
};

test("same account and unchanged order reuse the pending idempotency key", () => {
  const first = createOrderAttempt("TEST-001", order, null, () => "WEB-ONE");
  const retry = createOrderAttempt("TEST-001", { ...order }, first, () => "WEB-TWO");
  assert.equal(retry.clientOrderId, "WEB-ONE");
  assert.equal(retry, first);
});

test("changed order details receive a new idempotency key", () => {
  const first = createOrderAttempt("TEST-001", order, null, () => "WEB-ONE");
  const changed = createOrderAttempt(
    "TEST-001",
    { ...order, entry_price: 4001 },
    first,
    () => "WEB-TWO"
  );
  assert.equal(changed.clientOrderId, "WEB-TWO");
  assert.notEqual(changed.fingerprint, first.fingerprint);
});

test("switching paper accounts never reuses the previous account key", () => {
  const first = createOrderAttempt("TEST-001", order, null, () => "WEB-ONE");
  const otherAccount = createOrderAttempt("TEST-002", order, first, () => "WEB-TWO");
  assert.equal(otherAccount.clientOrderId, "WEB-TWO");
  assert.equal(otherAccount.accountId, "TEST-002");
});

test("normalized symbol and side formatting preserve the same order identity", () => {
  const first = createOrderAttempt("TEST-001", order, null, () => "WEB-ONE");
  const normalized = createOrderAttempt(
    "TEST-001",
    { ...order, symbol: "XAUUSD", side: "BUY" },
    first,
    () => "WEB-TWO"
  );
  assert.equal(normalized.clientOrderId, "WEB-ONE");
});

test("same-tab submission guard rejects a second in-flight submit", async () => {
  const { tryAcquireOrderSubmission, releaseOrderSubmission } = await import("../src/orderSubmission.js");
  const lock = { current: false };
  assert.equal(tryAcquireOrderSubmission(lock), true);
  assert.equal(tryAcquireOrderSubmission(lock), false);
  assert.equal(lock.current, true);
  assert.equal(releaseOrderSubmission(lock), true);
  assert.equal(lock.current, false);
  assert.equal(tryAcquireOrderSubmission(lock), true);
});

test("submission guard can be released after a failed request", async () => {
  const { tryAcquireOrderSubmission, releaseOrderSubmission } = await import("../src/orderSubmission.js");
  const lock = { current: false };
  assert.equal(tryAcquireOrderSubmission(lock), true);
  try {
    throw new Error("simulated network failure");
  } catch {
    releaseOrderSubmission(lock);
  }
  assert.equal(tryAcquireOrderSubmission(lock), true);
});

test("finds the matching retry key among multiple unresolved account attempts", () => {
  const first = createOrderAttempt("TEST-001", order, null, () => "WEB-ONE");
  const changedOrder = { ...order, symbol: "EURUSD" };
  const second = createOrderAttempt("TEST-001", changedOrder, [first], () => "WEB-TWO");
  const retryFirst = createOrderAttempt(
    "TEST-001",
    order,
    [first, second],
    () => "WEB-THREE"
  );
  assert.equal(retryFirst.clientOrderId, "WEB-ONE");
  assert.equal(retryFirst, first);
});
