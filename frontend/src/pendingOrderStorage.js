const STORAGE_KEY = "taimobot.pending-paper-order.v1";
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

export function savePendingOrderAttempt(storage, attempt, now = Date.now()) {
  if (!storage || !attempt || typeof attempt.accountId !== "string" ||
      typeof attempt.fingerprint !== "string" ||
      typeof attempt.clientOrderId !== "string" || !attempt.clientOrderId) return false;
  try {
    storage.setItem(STORAGE_KEY, JSON.stringify({
      accountId: attempt.accountId,
      fingerprint: attempt.fingerprint,
      clientOrderId: attempt.clientOrderId,
      createdAt: now
    }));
    return true;
  } catch {
    return false;
  }
}

export function loadPendingOrderAttempt(storage, accountId, now = Date.now()) {
  if (!storage || typeof accountId !== "string" || !accountId) return null;
  try {
    const raw = storage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const saved = JSON.parse(raw);
    const valid = saved && typeof saved.accountId === "string" &&
      typeof saved.fingerprint === "string" &&
      typeof saved.clientOrderId === "string" && saved.clientOrderId.length > 0 &&
      Number.isFinite(saved.createdAt) && saved.createdAt <= now &&
      now - saved.createdAt <= MAX_AGE_MS;
    if (!valid || saved.accountId !== accountId) {
      storage.removeItem(STORAGE_KEY);
      return null;
    }
    return {
      accountId: saved.accountId,
      fingerprint: saved.fingerprint,
      clientOrderId: saved.clientOrderId
    };
  } catch {
    try { storage.removeItem(STORAGE_KEY); } catch {}
    return null;
  }
}

export function clearPendingOrderAttempt(storage, expectedClientOrderId) {
  if (!storage) return false;
  try {
    if (expectedClientOrderId) {
      const raw = storage.getItem(STORAGE_KEY);
      if (!raw) return true;
      const saved = JSON.parse(raw);
      if (saved?.clientOrderId !== expectedClientOrderId) return false;
    }
    storage.removeItem(STORAGE_KEY);
    return true;
  } catch {
    return false;
  }
}
