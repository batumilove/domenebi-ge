# Domenebi.ge registration and DNS

Use the registrar commands for one operator-authorized operation at a time. The README lists installation, input formats and exit statuses.

- Preview registration or an order locally with `register.py --email EMAIL --dry-run`.
- Use `--submit-registration` only for the specified account. Supply the password with the hidden prompt or a protected pipe. If the registrar requests SMS verification, the operator completes it directly with the provider.
- Treat `--add-to-cart` and `--pay` as separate approvals. Both bind to the account, exact domain, total, currency and registration term. Payment also requires the reviewed checkout ID.
- Preview DNS with `dns_settings.py --email EMAIL --domain DOMAIN --record-json JSON`. Pass `--apply` for authorized additions. For TXT values containing colons use structured JSON.
- Reconcile a submitted or unknown outcome at the registrar before retrying. DNS reports verified and pending input indices. Credentials belong in the operator's password manager. Optional private diagnostics contain status only and can be deleted after reconciliation.

[Command reference](README.md)
