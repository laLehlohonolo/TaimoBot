const STORAGE_KEY = "taimobot.pending-paper-order.v1";
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

function accountStorageKey(accountId) {
  return STORAGE_KEY + ":" + encodeURIComponent(String(accountId));
}

function parseAttempt(raw, accountId, now) {
  if (!raw) return null;
  const saved = JSON.parse(raw);
  const valid = saved && typeof saved.accountId === "string" &&
    typeof saved.fingerprint === "string" &&
    typeof saved.clientOrderId === "string" && saved.clientOrderId.length > 0 &&
    Number.isFinite(saved.createdAt) && saved.createdAt <= now &&
    now - saved.createdAt <= MAX_AGE_MS;
  if (!valid || saved.accountId !== accountId) return null;
  return {
    accountId: saved.accountId,
    fingerprint: saved.fingerprint,
    clientOrderId: saved.clientOrderId
  };
}

export function savePendingOrderAttempt(storage, attempt, now = Date.now()) {
  if (!storage || !attempt || typeof attempt.accountId !== "string" ||
      typeof attempt.fingerprint !== "string" ||
      typeof attempt.clientOrderId !== "string" || !attempt.clientOrderId) return false;
  try {
    storage.setItem(accountStorageKey(attempt.accountId), JSON.stringify({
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
  const key = accountStorageKey(accountId);
  try {
    const current = storage.getItem(key);
    if (current) {
      const attempt = parseAttempt(current, accountId, now);
      if (!attempt) storage.removeItem(key);
      return attempt;
    }

    // Migrate a valid record written by the previous single-key format.
    const legacy = storage.getItem(STORAGE_KEY);
    if (!legacy) return null;
    const attempt = parseAttempt(legacy, accountId, now);
    if (!attempt) {
      let legacyAccountId = null;
      try { legacyAccountId = JSON.parse(legacy)?.accountId; } catch {}
      // Keep a valid record for another account so switching back can restore it.
      if (typeof legacyAccountId !== "string" || !legacyAccountId) {
        storage.removeItem(STORAGE_KEY);
      } else if (legacyAccountId === accountId) {
        storage.removeItem(STORAGE_KEY);
      }
      return null;
    }
    storage.setItem(key, legacy);
    storage.removeItem(STORAGE_KEY);
    return attempt;
  } catch {
    try { storage.removeItem(key); } catch {}
    return null;
  }
}

export function clearPendingOrderAttempt(storage, expectedClientOrderId, accountId) {
  if (!storage) return false;
  try {
    const key = typeof accountId === "string" && accountId
      ? accountStorageKey(accountId)
      : STORAGE_KEY;
    const raw = storage.getItem(key);
    if (!raw) return true;
    if (expectedClientOrderId && JSON.parse(raw)?.clientOrderId !== expectedClientOrderId) return false;
    storage.removeItem(key);
    return true;
  } catch {
    return false;
  }
}
