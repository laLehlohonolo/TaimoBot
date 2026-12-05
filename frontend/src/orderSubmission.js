export function createOrderAttempt(accountId, order, previousAttempt, createClientOrderId) {
  const fingerprint = JSON.stringify({
    account_id: String(accountId),
    symbol: String(order.symbol || "").trim().toUpperCase(),
    side: String(order.side || "").trim().toUpperCase(),
    entry_price: Number(order.entry_price),
    stop_loss: Number(order.stop_loss),
    take_profit: order.take_profit == null ? null : Number(order.take_profit)
  });

  const candidates = Array.isArray(previousAttempt)
    ? previousAttempt
    : previousAttempt ? [previousAttempt] : [];
  const matchingAttempt = candidates.find(attempt =>
    attempt &&
    attempt.accountId === String(accountId) &&
    attempt.fingerprint === fingerprint &&
    typeof attempt.clientOrderId === "string" &&
    attempt.clientOrderId.length > 0
  );
  if (matchingAttempt) return matchingAttempt;

  return {
    accountId: String(accountId),
    fingerprint,
    clientOrderId: createClientOrderId()
  };
}

export function tryAcquireOrderSubmission(lock) {
  if (!lock || lock.current) return false;
  lock.current = true;
  return true;
}

export function releaseOrderSubmission(lock) {
  if (!lock) return false;
  lock.current = false;
  return true;
}
