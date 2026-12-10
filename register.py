#!/usr/bin/env python3
"""Preview registrar operations or authorize one registration, cart addition, or payment."""
from dataclasses import dataclass
from decimal import Decimal
import re
import sys
from urllib.parse import urlsplit

from dns_settings import login
from portal_safety import (ACCOUNT_MARKER, BASE_URL, BoundaryError, RegistrarParser, account, account_email, diagnostics, domain_name,
                           one, read_secret, require_origin)


def amount(text):
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?", text):
        raise BoundaryError("invalid monetary amount")
    return Decimal(text)


@dataclass(frozen=True)
class Order:
    domain: str
    total: Decimal
    currency: str
    months: int

    def check_item(self, row):
        if (domain_name(row.get_attribute("data-domain") or "") != self.domain
                or row.get_attribute("data-quantity") != "1"
                or row.get_attribute("data-term-months") != str(self.months)
                or row.get_attribute("data-currency") != self.currency
                or amount(row.get_attribute("data-total")) != self.total):
            raise BoundaryError("order item differs from the approved terms")


def order_summary(page, email, order, checkout_id, receipt=False):
    account(page, email)
    kind = "receipt" if receipt else "cart"
    panel = one(page.locator(f'[data-testid="{kind}"]'), kind)
    if (panel.get_attribute("data-checkout-id") != checkout_id
            or panel.get_attribute("data-account-email") is None
            or panel.get_attribute("data-account-email").strip().casefold() != email.casefold()
            or panel.get_attribute("data-item-count") != "1"
            or panel.get_attribute("data-status") != ("paid" if receipt else "open")
            or panel.get_attribute("data-currency") != order.currency
            or amount(panel.get_attribute("data-total")) != order.total):
        raise BoundaryError(f"{kind} does not match the approved order")
    order.check_item(one(panel.locator('[data-testid="order-item"]'), f"{kind} item"))
    if receipt and not (panel.get_attribute("data-receipt-id") or "").strip():
        raise BoundaryError("receipt has no identifier")
    return panel


def cart_action(page, email, order, checkout_id, pay, result):
    page.goto(BASE_URL + "/cart")
    account(page, email)
    if pay:
        cart = order_summary(page, email, order, checkout_id)
        button = one(cart.locator('button[data-testid="pay"]'), "payment control")
        if button.get_attribute("data-checkout-id") != checkout_id or not button.is_enabled():
            raise BoundaryError("payment control does not identify the approved checkout")
        if page.locator('[data-testid="receipt"]').count():
            raise BoundaryError("a receipt was already present")
        result["status"] = "unknown"
        button.click()
        page.locator('[data-testid="receipt"]').wait_for(state="visible")
        order_summary(page, email, order, checkout_id, receipt=True)
    else:
        cart = one(page.locator('[data-testid="cart"]'), "cart")
        if (cart.get_attribute("data-item-count") != "0"
                or cart.get_attribute("data-status") != "open"
                or cart.locator('[data-testid="order-item"]').count() != 0):
            raise BoundaryError("cart must be open and empty")
        page.goto(BASE_URL)
        account(page, email)
        search = one(page.locator('input[placeholder="შეიყვანეთ სასურველი სიტყვა"]'), "domain search")
        search.fill(order.domain)
        one(search.locator("xpath=..").get_by_role("button"), "domain search control").click()
        page.wait_for_url("**/domain/search?**")
        account(page, email)
        rows = page.locator('[data-testid="domain-result"]').all()
        matches = [row for row in rows if domain_name(row.get_attribute("data-domain") or "") == order.domain]
        if len(matches) != 1:
            raise BoundaryError("expected one exact domain result")
        row = matches[0]
        order.check_item(row)
        button = one(row.locator("button#main-add-to-cart"), "add-to-cart control")
        if not button.is_enabled():
            raise BoundaryError("cart control is disabled")
        result["status"] = "unknown"
        button.click()
        page.locator('[data-testid="cart-count"][data-count="1"]').wait_for(state="visible")
        page.goto(BASE_URL + "/cart")
        account(page, email)
        cart = one(page.locator('[data-testid="cart"]'), "cart")
        actual_id = cart.get_attribute("data-checkout-id")
        if not actual_id:
            raise BoundaryError("missing checkout identifier")
        order_summary(page, email, order, actual_id)
    result["status"] = "confirmed"


def signup_response(response):
    url = urlsplit(response.url)
    return (url.scheme == "https" and url.netloc.lower() in {"domenebi.ge", "domenebi.ge:443"}
            and url.path == "/v1/accounts/signupv2" and response.request.method == "POST")


def register_account(page, args, password, result):
    page.goto(BASE_URL)
    require_origin(page.url)
    one(page.locator('#header-cart + div:visible, [data-testid="auth-button"]:visible'), "account menu").click()
    one(page.get_by_text("რეგისტრაცია", exact=True), "registration tab").click()
    one(page.get_by_text("იურიდიული პირი", exact=True), "legal entity option").click()
    form = one(page.locator("form:visible").filter(has=page.locator("input#repeat-password")), "registration form")
    fields = [("input#username", args.email), ("input#password", password),
              ("input#repeat-password", password), ('input[name*="company" i]', args.company),
              ('input[name*="business" i], input[name*="ident" i]', args.business_id),
              ('input[type="tel"]', args.phone)]
    if args.first_name:
        fields.append(('input[name*="first" i]', args.first_name))
    if args.last_name:
        fields.append(('input[name*="last" i]', args.last_name))
    require_origin(page.url)
    for selector, value in fields:
        one(form.locator(selector), "registration field").fill(value)
    require_origin(page.url)
    if any(one(form.locator(sel), "registration field").input_value() != val for sel, val in fields):
        raise BoundaryError("registration form readback mismatch")
    button = one(form.locator('button[type="submit"]'), "registration submit control")
    if not button.is_enabled():
        raise BoundaryError("registration submit control disabled")
    with page.expect_response(signup_response) as event:
        result["status"] = "unknown"
        button.click()
    response = event.value
    if not response.ok:
        raise BoundaryError("registration was not confirmed")
    result["status"] = "submitted"
    if response.status != 201:
        evidence = response.json()
        if (not isinstance(evidence, dict) or evidence.get("created") is not True
                or str(evidence.get("email", "")).casefold() != args.email.casefold()):
            raise BoundaryError("registrar did not confirm account creation")
    page.locator(ACCOUNT_MARKER + ', input[autocomplete="one-time-code"]:visible').first.wait_for(state="visible")
    if page.locator('input[autocomplete="one-time-code"]:visible').count():
        raise BoundaryError("registration challenge pending; complete verification at the registrar")
    account(page, args.email)
    result["status"] = "confirmed"


def main(argv=None):
    parser = RegistrarParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--email", required=True)
    parser.add_argument("--company")
    parser.add_argument("--business-id")
    parser.add_argument("--phone")
    parser.add_argument("--first-name")
    parser.add_argument("--last-name")
    parser.add_argument("--password-stdin", action="store_true")
    parser.add_argument("--no-headless", action="store_true")
    parser.add_argument("--artifact-dir", help="write a private status-only summary")
    parser.add_argument("--domain", help="exact fully qualified domain")
    parser.add_argument("--total", help="approved order total including fees")
    parser.add_argument("--currency", help="three-letter uppercase currency")
    parser.add_argument("--months", type=int, help="approved registration term in months")
    parser.add_argument("--checkout-id", help="exact open checkout to pay")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--submit-registration", action="store_true")
    mode.add_argument("--add-to-cart", action="store_true")
    mode.add_argument("--pay", action="store_true")
    mode.add_argument("--dry-run", "--domain-dry-run", action="store_true", help="local preview (default)")
    args = parser.parse_args(argv)
    result = {"status": "failed"}
    try:
        account_email(args.email)
        if args.domain:
            args.domain = domain_name(args.domain)
        if args.submit_registration and (args.domain or args.checkout_id):
            raise BoundaryError("registration requires its own invocation")
        if args.pay or args.add_to_cart:
            if (not args.domain or not re.fullmatch(r"[A-Z]{3}", args.currency or "")
                    or not args.months or args.months <= 0):
                raise BoundaryError("specify the exact domain, total, currency and term")
            if args.pay and not (args.checkout_id or "").strip():
                raise BoundaryError("specify the approved checkout identifier")
            order = Order(args.domain, amount(args.total), args.currency, args.months)
        elif args.submit_registration:
            if not all(v and v.strip() for v in (args.company, args.business_id, args.phone)):
                raise BoundaryError("company, business identifier and phone are required")
        else:
            if args.domain:
                print(f"Domain {args.domain}. Cart additions and payments require separate approvals.")
            else:
                print("Registration preview. Submission requires --submit-registration.")
            result["status"] = "preview"
        if result["status"] != "preview":
            password = read_secret("Password", args.password_stdin)
            from playwright.sync_api import sync_playwright
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=not args.no_headless)
                page = browser.new_page()
                if args.submit_registration:
                    register_account(page, args, password, result)
                else:
                    login(page, args.email, password)
                    cart_action(page, args.email, order, args.checkout_id, args.pay, result)
    except BoundaryError as error:
        print(error, file=sys.stderr)
    except Exception:
        print("registrar request or verification failed", file=sys.stderr)
    print(result["status"])
    diagnostics(args.artifact_dir, result["status"])
    return 0 if result["status"] in {"confirmed", "preview"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
