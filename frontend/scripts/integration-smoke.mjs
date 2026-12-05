const API = "http://127.0.0.1:4173/api";

async function waitForApi() {
  for (let attempt = 0; attempt < 30; attempt += 1) {
    try {
      const response = await fetch(API + "/health");
      if (response.ok) return;
    } catch {
      // The backend or Vite proxy may still be starting.
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  throw new Error("API did not become ready through the Vite proxy.");
}

async function request(path, { method = "GET", body, token } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = "Bearer " + token;
  const response = await fetch(API + path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store"
  });
  const payload = await response.json().catch(() => ({}));
  return { response, payload };
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

await waitForApi();

const health = await request("/health");
assert(health.response.status === 200 && health.payload.status === "healthy", "Health check failed.");
console.log("PASS: Vite proxy reaches the live FastAPI health endpoint.");

const anonymous = await request("/accounts");
assert(anonymous.response.status === 401, "Private account list was not protected.");
console.log("PASS: Anonymous account access is rejected.");

const unique = Date.now().toString(36);
const email = "integration-" + unique + "@taimobot.test";
const password = "TaimoBot-Integration-2026";

const registration = await request("/auth/register", {
  method: "POST",
  body: { email, password }
});
assert(registration.response.status === 200, "Registration failed: " + JSON.stringify(registration.payload));
console.log("PASS: User registration works over HTTP.");

const login = await request("/auth/login", {
  method: "POST",
  body: { email, password }
});
assert(login.response.status === 200 && login.payload.access_token, "Login did not return a session token.");
const token = login.payload.access_token;
console.log("PASS: Login returns a bearer session.");

const me = await request("/auth/me", { token });
assert(me.response.status === 200 && me.payload.email === email, "Authenticated identity check failed.");
console.log("PASS: Bearer token authenticates the current user.");

const strategyLibrary = await request("/strategies", { token });
assert(strategyLibrary.response.status === 200, "Strategy knowledge library could not be loaded.");
assert(strategyLibrary.payload.count >= 10, "Built-in reference strategies were not seeded.");
assert(strategyLibrary.payload.strategies.every(item => item.evidence_status === "UNVALIDATED"), "Reference techniques must not be treated as validated strategies.");
console.log("PASS: Authenticated user can read the unvalidated strategy reference library.");

const strategyContribution = await request("/strategies", {
  method: "POST",
  token,
  body: {
    name: "Integration test pullback",
    category: "TESTING",
    description: "A test-only strategy note for the integration smoke test.",
    entry_logic: "Wait for a defined trend and a confirmed pullback before considering an entry.",
    exit_logic: "Exit at the predefined target or when the trade thesis is invalidated.",
    risk_notes: "This is unvalidated test data and must remain within the one percent risk ceiling."
  }
});
assert(strategyContribution.response.status === 200, "Strategy contribution failed: " + JSON.stringify(strategyContribution.payload));
assert(strategyContribution.payload.evidence_status === "UNVALIDATED", "New strategy must default to unvalidated.");
console.log("PASS: Strategy knowledge can be contributed and remains unvalidated.");

const accountId = "INT-" + unique;
const created = await request("/accounts", {
  method: "POST",
  token,
  body: { account_id: accountId, starting_balance: 10000 }
});
assert(created.response.status === 200, "Paper account creation failed: " + JSON.stringify(created.payload));
console.log("PASS: Authenticated user can create a paper account.");

const accounts = await request("/accounts", { token });
assert(accounts.response.status === 200 && accounts.payload.count === 1, "Account list did not return the user's account.");
assert(accounts.payload.accounts[0].account_id === accountId, "Account ownership/list response mismatch.");
console.log("PASS: Account list returns the signed-in user's account.");

const account = await request("/accounts/" + encodeURIComponent(accountId), { token });
assert(account.response.status === 200 && account.payload.account_id === accountId, "Account detail retrieval failed.");
console.log("PASS: Account overview endpoint works.");

const risk = await request("/accounts/" + encodeURIComponent(accountId) + "/risk", { token });
assert(risk.response.status === 200 && risk.payload.maximum_risk_percent === 1, "Risk endpoint did not report the enforced 1% cap.");
console.log("PASS: Account risk endpoint reports the 1% maximum.");

const firstOrderId = "INT-ORDER-1-" + unique;
const secondOrderId = "INT-ORDER-2-" + unique;
let firstTrade;
let secondTrade;

const sequentialOrderChecks = [
  ["01 valid risk preview", async () => {
    const preview = await request("/risk/preview", {
      method: "POST",
      body: { account_balance: 10000, entry_price: 2000, stop_loss: 1990, risk_percent: 0.5, side: "BUY" }
    });
    assert(preview.response.status === 200 && preview.payload.approved === true, "Valid risk preview failed.");
    assert(Math.abs(preview.payload.risk_amount - 50) < 1e-8, "Risk preview did not calculate the expected R50 reservation.");
  }],
  ["02 open first paper order", async () => {
    const opened = await request("/trades", {
      method: "POST",
      token,
      body: { account_id: accountId, client_order_id: firstOrderId, symbol: "XAUUSD", side: "BUY", entry_price: 2000, stop_loss: 1990 }
    });
    assert(opened.response.status === 200 && opened.payload.trade_id, "First paper order failed: " + JSON.stringify(opened.payload));
    firstTrade = opened.payload;
  }],
  ["03 replay duplicate order ID safely", async () => {
    const duplicate = await request("/trades", {
      method: "POST",
      token,
      body: { account_id: accountId, client_order_id: firstOrderId, symbol: "XAUUSD", side: "BUY", entry_price: 2000, stop_loss: 1990 }
    });
    assert(duplicate.response.status === 200, "Identical order retry did not return the original result.");
    assert(duplicate.payload.trade_id === firstTrade.trade_id && duplicate.payload.idempotent_replay === true, "Identical order retry did not replay the original trade.");
  }],
  ["04 reject invalid BUY stop loss", async () => {
    const invalid = await request("/trades", {
      method: "POST",
      token,
      body: { account_id: accountId, client_order_id: "INT-BAD-" + unique, symbol: "XAUUSD", side: "BUY", entry_price: 2000, stop_loss: 2005 }
    });
    assert(invalid.response.status === 400, "Invalid BUY stop loss was not rejected.");
  }],
  ["05 reserve first position risk", async () => {
    const current = await request("/accounts/" + encodeURIComponent(accountId) + "/risk", { token });
    assert(current.response.status === 200 && Math.abs(current.payload.current_open_risk - 50) < 1e-8, "First position risk reservation was not recorded.");
  }],
  ["06 open second paper order within remaining risk", async () => {
    const opened = await request("/trades", {
      method: "POST",
      token,
      body: { account_id: accountId, client_order_id: secondOrderId, symbol: "XAUUSD", side: "BUY", entry_price: 2000, stop_loss: 1990 }
    });
    assert(opened.response.status === 200 && opened.payload.trade_id, "Second position within the 1% cap was rejected.");
    secondTrade = opened.payload;
  }],
  ["07 reject order beyond combined 1% cap", async () => {
    const excess = await request("/trades", {
      method: "POST",
      token,
      body: { account_id: accountId, client_order_id: "INT-OVER-" + unique, symbol: "XAUUSD", side: "BUY", entry_price: 2000, stop_loss: 1990 }
    });
    assert(excess.response.status === 400, "Order exceeding the combined 1% risk cap was not rejected.");
  }],
  ["08 close first paper position", async () => {
    const closed = await request("/trades/" + encodeURIComponent(firstTrade.trade_id) + "/close", {
      method: "POST",
      token,
      body: { exit_price: 2010 }
    });
    assert(closed.response.status === 200 && closed.payload.status === "CLOSED", "First paper position did not close.");
  }],
  ["09 reconcile balance and remaining open risk", async () => {
    const [overview, current] = await Promise.all([
      request("/accounts/" + encodeURIComponent(accountId), { token }),
      request("/accounts/" + encodeURIComponent(accountId) + "/risk", { token })
    ]);
    assert(overview.response.status === 200 && Math.abs(overview.payload.current_balance - 10050) < 1e-8, "Realized P&L was not reconciled into account balance.");
    assert(current.response.status === 200 && Math.abs(current.payload.current_open_risk - 50) < 1e-8, "Closing first position did not release its risk reservation.");
  }],
  ["10 close final position and verify ledger", async () => {
    const closed = await request("/trades/" + encodeURIComponent(secondTrade.trade_id) + "/close", {
      method: "POST",
      token,
      body: { exit_price: 2010 }
    });
    assert(closed.response.status === 200 && closed.payload.status === "CLOSED", "Second paper position did not close.");
    const [overview, current, history] = await Promise.all([
      request("/accounts/" + encodeURIComponent(accountId), { token }),
      request("/accounts/" + encodeURIComponent(accountId) + "/risk", { token }),
      request("/accounts/" + encodeURIComponent(accountId) + "/trades", { token })
    ]);
    assert(overview.response.status === 200 && Math.abs(overview.payload.current_balance - 10100) < 1e-8, "Final balance does not reconcile with both realized closes.");
    assert(current.response.status === 200 && Math.abs(current.payload.current_open_risk) < 1e-8, "Open risk was not fully released.");
    assert(history.response.status === 200 && history.payload.trades.filter(item => item.status === "CLOSED").length === 2, "Closed trade ledger does not contain both positions.");
  }]
];

for (const [name, check] of sequentialOrderChecks) {
  await check();
  console.log("PASS: Sequential order check " + name + ".");
}
console.log("TAIMOBOT PAPER ORDER CHECKS: 10/10 PASSED SEQUENTIALLY.");

// Simulate a transport failure after the server commits an order. The first
// response is deliberately discarded; the retry must replay the committed
// result without opening a second position or appending duplicate events.
const retryAccountId = "RETRY-" + unique;
const retryAccountCreated = await request("/accounts", {
  method: "POST",
  token,
  body: { account_id: retryAccountId, starting_balance: 10000 }
});
assert(retryAccountCreated.response.status === 200, "Retry test account creation failed.");

const uncertainOrderId = "INT-LOST-RESPONSE-" + unique;
const uncertainOrderPayload = {
  account_id: retryAccountId,
  client_order_id: uncertainOrderId,
  symbol: "XAUUSD",
  side: "BUY",
  entry_price: 2000,
  stop_loss: 1990
};
let simulatedTransportFailure = false;
try {
  const committed = await request("/trades", {
    method: "POST",
    token,
    body: uncertainOrderPayload
  });
  assert(committed.response.status === 200, "Initial uncertain-outcome order did not commit.");
  // Drop the result locally to model a lost response after server commit.
  throw new Error("Simulated client disconnect after server commit.");
} catch {
  simulatedTransportFailure = true;
}
assert(simulatedTransportFailure, "The uncertain-response scenario was not exercised.");

const recoveredRetry = await request("/trades", {
  method: "POST",
  token,
  body: uncertainOrderPayload
});
assert(recoveredRetry.response.status === 200, "Retry after simulated lost response failed.");
assert(recoveredRetry.payload.idempotent_replay === true, "Retry did not replay the committed order.");
assert(recoveredRetry.payload.client_order_id === uncertainOrderId, "Retry returned a different order identity.");

const [retryHistory, retryEvents, retryRisk] = await Promise.all([
  request("/accounts/" + encodeURIComponent(retryAccountId) + "/trades", { token }),
  request("/accounts/" + encodeURIComponent(retryAccountId) + "/execution-events?limit=100", { token }),
  request("/accounts/" + encodeURIComponent(retryAccountId) + "/risk", { token })
]);
assert(retryHistory.response.status === 200, "Retry account trade history could not be read.");
assert(retryHistory.payload.trades.filter(item => item.client_order_id === uncertainOrderId).length === 1, "Lost-response retry created more than one trade.");
assert(retryEvents.response.status === 200, "Retry account execution events could not be read.");
assert(retryEvents.payload.events.filter(item => item.client_order_id === uncertainOrderId).length === 3, "Lost-response retry appended duplicate execution events.");
assert(retryRisk.response.status === 200 && Math.abs(retryRisk.payload.current_open_risk - 50) < 1e-8, "Lost-response retry reserved risk more than once.");
const recoveredClose = await request("/trades/" + encodeURIComponent(recoveredRetry.payload.trade_id) + "/close", {
  method: "POST",
  token,
  body: { exit_price: 2000 }
});
assert(recoveredClose.response.status === 200 && recoveredClose.payload.status === "CLOSED", "Recovered retry test position did not close.");
console.log("PASS: A retry after a simulated lost response replays one committed order without duplicate trades, events or risk.");

const followerAccountId = "COPY-FOLLOWER-" + unique;
let copyRelationshipId;
let copiedSourceTrade;
let copiedFollowerTrade;

const sequentialCopyChecks = [
  ["01 create follower paper account", async () => {
    const createdFollower = await request("/accounts", {
      method: "POST",
      token,
      body: { account_id: followerAccountId, starting_balance: 5000 }
    });
    assert(createdFollower.response.status === 200, "Follower paper account creation failed: " + JSON.stringify(createdFollower.payload));
  }],
  ["02 create source-to-follower relationship", async () => {
    const createdRelationship = await request("/accounts/" + encodeURIComponent(followerAccountId) + "/copy-relationships", {
      method: "POST",
      token,
      body: { source_account_id: accountId }
    });
    assert(createdRelationship.response.status === 200 && createdRelationship.payload.status === "ACTIVE", "Copy relationship creation failed.");
    copyRelationshipId = createdRelationship.payload.relationship_id;
  }],
  ["03 persist and list relationship", async () => {
    const listed = await request("/accounts/" + encodeURIComponent(followerAccountId) + "/copy-relationships", { token });
    assert(listed.response.status === 200 && listed.payload.count === 1, "Follower relationship was not persisted.");
    assert(listed.payload.relationships[0].relationship_id === copyRelationshipId, "Listed relationship ID did not match.");
  }],
  ["04 pause copy relationship", async () => {
    const paused = await request("/copy-relationships/" + encodeURIComponent(copyRelationshipId) + "/pause", { method: "POST", token });
    assert(paused.response.status === 200 && paused.payload.status === "PAUSED", "Copy relationship did not pause.");
  }],
  ["05 source trade while paused remains source-only", async () => {
    const sourceOnly = await request("/trades", {
      method: "POST",
      token,
      body: { account_id: accountId, client_order_id: "COPY-PAUSED-" + unique, symbol: "XAUUSD", side: "BUY", entry_price: 4000, stop_loss: 3990 }
    });
    assert(sourceOnly.response.status === 200, "Source trade failed while follower was paused.");
    assert(sourceOnly.payload.copy_summary && sourceOnly.payload.copy_summary.eligible_followers === 0, "Paused follower was incorrectly eligible for a copy.");
  }],
  ["06 verify paused follower received no position", async () => {
    const history = await request("/accounts/" + encodeURIComponent(followerAccountId) + "/trades", { token });
    assert(history.response.status === 200 && history.payload.trades.length === 0, "Paused follower unexpectedly received a trade.");
  }],
  ["07 resume copy relationship", async () => {
    const resumed = await request("/copy-relationships/" + encodeURIComponent(copyRelationshipId) + "/resume", { method: "POST", token });
    assert(resumed.response.status === 200 && resumed.payload.status === "ACTIVE", "Copy relationship did not resume.");
  }],
  ["08 replicate a new source position", async () => {
    const source = await request("/trades", {
      method: "POST",
      token,
      body: { account_id: accountId, client_order_id: "COPY-ACTIVE-" + unique, symbol: "XAUUSD", side: "BUY", entry_price: 4000, stop_loss: 3990 }
    });
    assert(source.response.status === 200 && source.payload.copy_summary && source.payload.copy_summary.successful_copies === 1, "Active follower did not receive exactly one copy.");
    copiedSourceTrade = source.payload;
  }],
  ["09 verify follower trade linkage and independent risk", async () => {
    const [history, followerRisk] = await Promise.all([
      request("/accounts/" + encodeURIComponent(followerAccountId) + "/trades", { token }),
      request("/accounts/" + encodeURIComponent(followerAccountId) + "/risk", { token })
    ]);
    assert(history.response.status === 200 && history.payload.trades.length === 1, "Follower trade ledger does not contain exactly one copied position.");
    copiedFollowerTrade = history.payload.trades[0];
    assert(copiedFollowerTrade.copied_from_trade_id === copiedSourceTrade.trade_id, "Follower trade is not linked to its source.");
    assert(copiedFollowerTrade.symbol === copiedSourceTrade.symbol && copiedFollowerTrade.side === copiedSourceTrade.side, "Copied instrument or direction differs from source.");
    assert(Math.abs(copiedFollowerTrade.entry_price - copiedSourceTrade.entry_price) < 1e-8 && Math.abs(copiedFollowerTrade.stop_loss - copiedSourceTrade.stop_loss) < 1e-8, "Copied entry or stop loss differs from source.");
    assert(followerRisk.response.status === 200 && followerRisk.payload.current_open_risk <= followerRisk.payload.maximum_risk_amount + 1e-8, "Follower exceeded its own aggregate risk allowance.");
  }],
  ["10 close source and reconcile copied lifecycle", async () => {
    const closed = await request("/trades/" + encodeURIComponent(copiedSourceTrade.trade_id) + "/close", {
      method: "POST",
      token,
      body: { exit_price: 4010 }
    });
    assert(closed.response.status === 200 && closed.payload.status === "CLOSED" && closed.payload.closed_copies === 1, "Source close did not close its follower copy.");
    const [sourceAccount, followerAccount, followerHistory, followerRisk] = await Promise.all([
      request("/accounts/" + encodeURIComponent(accountId), { token }),
      request("/accounts/" + encodeURIComponent(followerAccountId), { token }),
      request("/accounts/" + encodeURIComponent(followerAccountId) + "/trades", { token }),
      request("/accounts/" + encodeURIComponent(followerAccountId) + "/risk", { token })
    ]);
    assert(sourceAccount.response.status === 200 && followerAccount.response.status === 200, "Account balance reconciliation request failed.");
    assert(followerHistory.response.status === 200 && followerHistory.payload.trades.find(item => item.trade_id === copiedFollowerTrade.trade_id).status === "CLOSED", "Follower trade ledger did not record the copied close.");
    assert(followerRisk.response.status === 200 && Math.abs(followerRisk.payload.current_open_risk) < 1e-8, "Follower close did not release reserved risk.");
    assert(followerAccount.payload.current_balance > 5000, "Follower realized paper P&L was not applied to its own balance.");
    assert(sourceAccount.payload.current_balance > 10100, "Source account balance did not retain its earlier reconciled closes and new close.");
  }]
];

for (const [name, check] of sequentialCopyChecks) {
  await check();
  console.log("PASS: Sequential copy check " + name + ".");
}
console.log("TAIMOBOT COPY LIFECYCLE CHECKS: 10/10 PASSED SEQUENTIALLY.");


const trades = await request("/accounts/" + encodeURIComponent(accountId) + "/trades", { token });
assert(trades.response.status === 200 && Array.isArray(trades.payload.trades), "Trade history endpoint failed.");
console.log("PASS: Trade history endpoint returns a list.");

const executionEvents = await request("/accounts/" + encodeURIComponent(accountId) + "/execution-events?limit=100", { token });
assert(executionEvents.response.status === 200 && Array.isArray(executionEvents.payload.events), "Execution event history endpoint failed.");
assert(executionEvents.payload.events.length > 0, "Execution event history did not return the account's lifecycle records.");
assert(executionEvents.payload.events.every(item => item.account_id === accountId), "Execution event history included another account's records.");
assert(executionEvents.payload.events.some(item => item.event_type === "POSITION_CLOSED"), "Execution event history omitted closed-position evidence.");
assert(typeof executionEvents.payload.has_more === "boolean", "Execution event history omitted pagination state.");
assert(executionEvents.payload.has_more ? Number.isInteger(executionEvents.payload.next_before_sequence) : executionEvents.payload.next_before_sequence === null, "Execution event history returned an invalid pagination cursor.");
console.log("PASS: Participant execution history returns account-scoped lifecycle evidence.");

const logout = await request("/auth/logout", { method: "POST", token });
assert(logout.response.status === 200, "Logout failed.");
const afterLogout = await request("/auth/me", { token });
assert(afterLogout.response.status === 401, "Revoked session remained usable.");
console.log("PASS: Logout revokes the session.");

console.log("TAIMOBOT HTTP INTEGRATION: ALL CHECKS PASSED");
