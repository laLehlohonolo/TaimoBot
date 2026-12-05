/**
 * Only render account-scoped controls and data for the currently selected account.
 * This prevents the previous account remaining actionable while a new account loads.
 */
export function isSelectedAccount(account, selectedAccountId) {
  return Boolean(
    account &&
    typeof selectedAccountId === "string" &&
    selectedAccountId.length > 0 &&
    account.account_id === selectedAccountId
  );
}
