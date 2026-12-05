export function createOrderAttempt(accountId, order, previousAttempt, createClientOrderId) {
  const fingerprint = JSON.stringify({
    account_id: String(accountId),
    symbol: String(order.symbol || "").trim().toUpperCase(),
    side: String(order.side || "").trim().toUpperCase(),
    entry_price: Number(order.entry_price),
    stop_loss: Number(order.stop_loss),
    take_profit: order.take_profit == null ? null : Number(order.take_profit)
  });

  if (
    previousAttempt &&
    previousAttempt.accountId === String(accountId) &&
    previousAttempt.fingerprint === fingerprint &&
    typeof previousAttempt.clientOrderId === "string" &&
    previousAttempt.clientOrderId.length > 0
  ) {
    return previousAttempt;
  }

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
