/**
 * Merge a cursor page of older lifecycle events with the current page.
 * Keep one copy of each immutable event and render in sequence order.
 */
export function mergeExecutionEventPages(olderEvents, currentEvents) {
  const unique = new Map();
  for (const event of [...olderEvents, ...currentEvents]) {
    if (!event || typeof event.event_id !== "string" || !event.event_id) continue;
    unique.set(event.event_id, event);
  }
  return [...unique.values()].sort((left, right) => left.sequence - right.sequence);
}
