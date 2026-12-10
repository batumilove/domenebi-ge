# Domenebi.ge registrar tools

Use Python 3.10+ and install the browser dependency for a portal session.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
```

## Registration and orders

`register.py` defaults to a local preview. `--dry-run` and `--domain-dry-run` also finish before reading a password or opening a browser. Registration, adding one domain to an empty cart, and paying one approved checkout each require a separate invocation.

| Operation | Required inputs |
| --- | --- |
| `--submit-registration` | Account email, company, business ID, phone and an operator-supplied password |
| `--add-to-cart` | Existing account email, exact domain, total including fees, three-letter currency and term in months |
| `--pay` | The same order inputs and the exact open checkout ID reviewed at the registrar |

Use `--help` for the arguments. Both scripts prompt for the password without echo, or accept one line through `--password-stdin` from a protected credential source. Keep the password in your credential manager. Registration requires a matching authenticated identity after the signup response. Complete outstanding SMS verification directly with the registrar.

Payment requires a single-item cart matching every approved field, a payment control bound to that checkout, and a new paid receipt identifying the same account, checkout, item, term, quantity, currency and total. The commands stop if the provider does not expose the required evidence. Check the account or order at the registrar before retrying a submitted or unknown operation.

## DNS

```bash
.venv/bin/python dns_settings.py \
  --email 'operator@example.invalid' --domain 'example.invalid' \
  --record 'A:@:192.0.2.1:3600' \
  --record-json '{"type":"TXT","name":"@","value":"v=spf1 include:mail.example.invalid ~all","ttl":3600}'
```

DNS preview signs in, verifies the account and zone, and prints which input records are already present or would be added. Pass `--apply` to authorize additions. Structured JSON preserves literal colons and supports TTLs for TXT records. Each addition requires an exact form readback and verification in the reloaded inventory. Verified and uncertain records are identified by their positions in the input. A retry reads the inventory again.

## Output and recovery

Both commands exit successfully for preview and confirmed outcomes. Submitted, failed and unknown outcomes return a nonzero exit status. By default the scripts produce terminal status only. `--artifact-dir DIR` opts in to a unique owner-only directory containing a status summary. Remove it after reconciling the operation. Passwords, phone numbers, record values, screenshots, HTML and request URLs are excluded from these files.

Earlier versions wrote plaintext credentials and screenshots and could generate timestamp-based passwords. Rotate affected passwords through the registrar and remove or restrict historical exports according to your retention requirements.

Run the offline synthetic suite with `python3 -B -m unittest discover -s tests`.

The browser fixture runs with `python3 -B -m unittest discover -s tests -p browser_fixture.py` after Playwright and a browser are installed. It serves synthetic pages from memory in an offline browser context. Set `REGISTRAR_TEST_BROWSER` to an explicit executable to use another local Chromium installation. The tested combination was Playwright 1.59.0 and Chrome 148.0.7778.216.
