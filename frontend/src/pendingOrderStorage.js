const STORAGE_KEY = "taimobot.pending-paper-order.v1";
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

function accountStorageKey(accountId) {
  return STORAGE_KEY + ":" + encodeURIComponent(String(accountId));
}

function validAttempt(saved, accountId, now) {
  return Boolean(
    saved &&
    saved.accountId === accountId &&
    typeof saved.fingerprint === "string" &&
    typeof saved.clientOrderId === "string" &&
    saved.clientOrderId.length > 0 &&
    Number.isFinite(saved.createdAt) &&
    saved.createdAt <= now &&
    now - saved.createdAt <= MAX_AGE_MS
  );
}

function parseAttempts(raw, accountId, now) {
  if (!raw) return { attempts: [], valid: true };
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { attempts: [], valid: false };
  }

  // Accept the previous single-record format and migrate it on the next write.
  const candidates = Array.isArray(parsed) ? parsed : [parsed];
  const seen = new Set();
  const attempts = [];
  for (const saved of candidates) {
    if (!validAttempt(saved, accountId, now) || seen.has(saved.clientOrderId)) continue;
    seen.add(saved.clientOrderId);
    attempts.push({
      accountId: saved.accountId,
      fingerprint: saved.fingerprint,
      clientOrderId: saved.clientOrderId,
      createdAt: saved.createdAt
    });
  }
  return { attempts, valid: true };
}

function writeAttempts(storage, accountId, attempts) {
  const key = accountStorageKey(accountId);
  if (!attempts.length) {
    storage.removeItem(key);
    return true;
  }
  storage.setItem(key, JSON.stringify(attempts));
  return true;
}

function readPendingOrderAttempts(storage, accountId, now) {
  if (!storage || typeof accountId !== "string" || !accountId) return [];
  const key = accountStorageKey(accountId);
  try {
    const current = storage.getItem(key);
    if (current) {
      const parsed = parseAttempts(current, accountId, now);
      if (!parsed.valid || parsed.attempts.length === 0) {
        storage.removeItem(key);
        return [];
      }
      const original = JSON.parse(current);
      if (!Array.isArray(original) || parsed.attempts.length !== original.length) {
        writeAttempts(storage, accountId, parsed.attempts);
      }
      return parsed.attempts;
    }

    // Migrate a valid record from the previous global single-key format.
    const legacyRaw = storage.getItem(STORAGE_KEY);
    if (!legacyRaw) return [];
    let legacyAccountId = null;
    try { legacyAccountId = JSON.parse(legacyRaw)?.accountId; } catch {}
    if (legacyAccountId !== accountId) {
      // Preserve another account's record until that account is selected.
      if (typeof legacyAccountId !== "string" || !legacyAccountId) {
        storage.removeItem(STORAGE_KEY);
      }
      return [];
    }
    const legacy = parseAttempts(legacyRaw, accountId, now);
    if (!legacy.valid || legacy.attempts.length === 0) {
      storage.removeItem(STORAGE_KEY);
      return [];
    }
    writeAttempts(storage, accountId, legacy.attempts);
    storage.removeItem(STORAGE_KEY);
    return legacy.attempts;
  } catch {
    return [];
  }
}

export function loadPendingOrderAttempts(storage, accountId, now = Date.now()) {
  return readPendingOrderAttempts(storage, accountId, now)
    .map(({ createdAt, ...attempt }) => attempt);
}

export function loadPendingOrderAttempt(storage, accountId, now = Date.now()) {
  return loadPendingOrderAttempts(storage, accountId, now)[0] || null;
}

export function savePendingOrderAttempt(storage, attempt, now = Date.now()) {
  if (!storage || !attempt || typeof attempt.accountId !== "string" ||
      typeof attempt.fingerprint !== "string" ||
      typeof attempt.clientOrderId !== "string" || !attempt.clientOrderId) return false;
  try {
    const existing = readPendingOrderAttempts(storage, attempt.accountId, now);
    const next = existing.filter(item =>
      item.clientOrderId !== attempt.clientOrderId &&
      item.fingerprint !== attempt.fingerprint
    );
    next.push({
      accountId: attempt.accountId,
      fingerprint: attempt.fingerprint,
      clientOrderId: attempt.clientOrderId,
      createdAt: now
    });
    return writeAttempts(storage, attempt.accountId, next);
  } catch {
    return false;
  }
}

export function clearPendingOrderAttempt(storage, expectedClientOrderId, accountId, now = Date.now()) {
  if (!storage || typeof accountId !== "string" || !accountId) return false;
  try {
    const key = accountStorageKey(accountId);
    const raw = storage.getItem(key);
    if (!raw) return true;
    const parsed = parseAttempts(raw, accountId, now);
    if (!parsed.valid) {
      storage.removeItem(key);
      return false;
    }
    const next = parsed.attempts.filter(item => item.clientOrderId !== expectedClientOrderId);
    if (next.length === parsed.attempts.length) return false;
    return writeAttempts(storage, accountId, next);
  } catch {
    return false;
  }
}
