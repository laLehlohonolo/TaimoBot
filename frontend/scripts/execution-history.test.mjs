import test from "node:test";
import assert from "node:assert/strict";
import { mergeExecutionEventPages } from "../src/executionHistory.js";

const event = (event_id, sequence) => ({ event_id, sequence, event_type: "ORDER_ACCEPTED" });

test("prepends older events and keeps lifecycle sequence ascending", () => {
  const current = [event("e3", 3), event("e4", 4)];
  const merged = mergeExecutionEventPages([event("e1", 1), event("e2", 2)], current);
  assert.deepEqual(merged.map(item => item.sequence), [1, 2, 3, 4]);
  assert.deepEqual(current.map(item => item.sequence), [3, 4]);
});

test("deduplicates an event repeated across adjacent cursor pages", () => {
  const merged = mergeExecutionEventPages(
    [event("e1", 1), event("e2", 2)],
    [event("e2", 2), event("e3", 3)]
  );
  assert.deepEqual(merged.map(item => item.event_id), ["e1", "e2", "e3"]);
});

test("sorts by immutable sequence even when pages arrive out of order", () => {
  const merged = mergeExecutionEventPages(
    [event("e3", 3), event("e1", 1)],
    [event("e4", 4), event("e2", 2)]
  );
  assert.deepEqual(merged.map(item => item.sequence), [1, 2, 3, 4]);
});

test("ignores malformed records without an event identifier", () => {
  const merged = mergeExecutionEventPages(
    [{ sequence: 1 }, event("e2", 2)],
    [null, event("e3", 3)]
  );
  assert.deepEqual(merged.map(item => item.event_id), ["e2", "e3"]);
});
