/**
 * A risk preview belongs to the account whose balance and exposure were used
 * to calculate it. Never reuse it for a different selected account.
 */
export function isOrderPreviewForAccount(preview, accountId) {
  return Boolean(
    preview &&
    typeof accountId === "string" &&
    accountId.length > 0 &&
    preview.account_id === accountId
  );
}
