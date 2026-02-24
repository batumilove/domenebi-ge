# Domenebi.ge Registration Skill

Register business accounts on domenebi.ge (.GE domain registrar) via browser automation.

## Overview

This skill automates the creation of business accounts on domenebi.ge, the official .GE domain registrar for Georgia. It handles the registration flow including company details, contact information, and phone verification.

## Prerequisites

- Python 3.8+ with Playwright installed
- Georgian company details:
  - Company name (in Georgian or Latin)
  - Business ID (საიდენტიფიკაციო კოდი)
  - Georgian phone number (format: 5XX XXX XXX)
- Email address for account

## Installation

```bash
# Install dependencies
pip3 install -r ~/clawd/skills/public/domenebi-ge/requirements.txt

# Install Playwright browsers
playwright install chromium
```

## Usage

### Basic Registration

```bash
python3 ~/clawd/skills/public/domenebi-ge/register.py \
  --email "your@email.com" \
  --company "ENJOY BATUMI LTD" \
  --business-id "445527948" \
  --phone "575750420" \
  --first-name "Stanislav" \
  --last-name "Wolf"
```

### With Visible Browser (for debugging)

```bash
python3 ~/clawd/skills/public/domenebi-ge/register.py \
  --email "your@email.com" \
  --company "ENJOY BATUMI LTD" \
  --business-id "445527948" \
  --phone "575750420" \
  --first-name "Stanislav" \
  --last-name "Wolf" \
  --no-headless
```

### Dry Run (fill form but don't submit)

```bash
python3 ~/clawd/skills/public/domenebi-ge/register.py \
  --email "your@email.com" \
  --company "ENJOY BATUMI LTD" \
  --business-id "445527948" \
  --phone "575750420" \
  --first-name "Stanislav" \
  --last-name "Wolf" \
  --dry-run
```

## Arguments

### Required
- `--email`: Email address for the account
- `--company`: Company name (as registered)
- `--business-id`: Georgian business identification number
- `--phone`: Georgian mobile number (9 digits, starting with 5)

### Optional
- `--first-name`: First name
- `--last-name`: Last name  
- `--password`: Password (auto-generated if not provided)
- `--output-dir`: Directory to save credentials (default: ~/clawd/memory)
- `--no-headless`: Show browser window
- `--dry-run`: Fill form but don't submit
- `--wait-for-sms`: Wait for SMS verification code input

## Registration Flow

1. Opens domenebi.ge in browser
2. Clicks "Sign In/Register" (შესვლა) to open auth modal
3. Switches to "Registration" (რეგისტრაცია) tab
4. Selects "Legal Entity" (იურიდიული პირი) account type
5. Fills company details (name, business ID, phone)
6. Fills personal details (first/last name, email, password)
7. Handles SMS verification if required
8. Submits registration
9. Saves credentials to file

## Output

- **Credentials**: `~/clawd/memory/domenebi-ge_{email}.json`
- **Screenshots**: `/tmp/domenebi-ge_*.png` (for debugging)

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Playwright not installed | Run: `pip3 install playwright && playwright install chromium` |
| Auth button not found | Use `--no-headless` to see what's happening |
| SMS not received | Ensure phone number is active and in Georgian format (5XX XXX XXX) |
| Registration fails | Check screenshots in `/tmp/` for error messages |

## DNS Settings Flow (Existing Account)

Use `dns_settings.py` to manage DNS in an already-created account.

```bash
python3 ~/clawd/skills/public/domenebi-ge/dns_settings.py \
  --email "your@email.com" \
  --password "your-password" \
  --domain "example.ge" \
  --record "A:@:1.2.3.4:3600" \
  --record "CNAME:www:example.ge:3600" \
  --record "TXT:@:v=spf1 include:_spf.google.com ~all:3600" \
  --record "NS:@:ns1.provider.com"
```

Record format:
- `TYPE:name:value[:ttl[:priority]]`
- Supported `TYPE`: `A`, `NS`, `CNAME`, `TXT`

### Implemented Selector Groups
- **Zone access:** domain row/card text + `მართვა` (Manage) + `NS-ის მართვა`/`Records`
- **Add record:** `ახალი ჩანაწერის დამატება` / `Add new record`
- **Save/apply:** `შენახვა` / `Save` / submit button
- **Confirmation states:**
  - `DNS წარმატებით დაემატა` (add success)
  - `DNS წარმატებით შეიცვალა` (change success)
  - `NS-ების ცვლილება ვერ მოხერხდა` (failure)
  - `გთხოვთ, გადაამოწმოთ ჩანაწერების სისწორე` (validation)

### DNS Artifacts
Each run writes to:
- `/home/exedev/clawd/artifacts/domenebi/dns-flow_<timestamp>/`
- Includes screenshots (`00_home.png`, `01_after_login.png`, `02_zone.png`, etc.), `network.jsonl`, and `result.json`

## File Structure

```
~/clawd/skills/public/domenebi-ge/
├── SKILL.md             # This documentation
├── register.py          # Registration script
├── dns_settings.py      # DNS management flow (existing account)
└── requirements.txt     # Python dependencies
```

## References

- **Website**: https://domenebi.ge
- **Support**: info@domenebi.ge
- **Phone**: +995 32 2197979
