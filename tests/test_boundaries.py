import contextlib
from decimal import Decimal
import io
import json
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import dns_settings as dns
import portal_safety as safety
import register


EMAIL = "operator@example.invalid"
ZONE = "demo.invalid"


def node(text="", count=1, attrs=None):
    item = Mock()
    item.inner_text.return_value = text
    item.count.return_value = count
    item.is_visible.return_value = count > 0
    item.is_enabled.return_value = True
    item.get_attribute.side_effect = (attrs or {}).get
    item.first = item
    return item


def page_fixture():
    page = node()
    page.url = safety.BASE_URL
    page.goto.side_effect = lambda url: setattr(page, "url", url)
    return page


class RegistrarTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stdout = self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stderr = self.stack.enter_context(contextlib.redirect_stderr(io.StringIO()))

    def test_preview_stays_local_and_writes_no_secrets(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(register, "read_secret") as secret, \
             patch.object(register, "register_account") as signup, patch.object(register, "cart_action") as cart:
            for flag in [[], ["--dry-run"], ["--domain-dry-run"]]:
                self.assertEqual(register.main(["--email", EMAIL, "--domain", ZONE, "--artifact-dir", tmp, *flag]), 0)
            secret.assert_not_called()
            signup.assert_not_called()
            cart.assert_not_called()
            for run in Path(tmp).iterdir():
                self.assertEqual(stat.S_IMODE(run.stat().st_mode), 0o700)
                result = run / "result.json"
                self.assertEqual(list(run.iterdir()), [result])
                self.assertEqual(stat.S_IMODE(result.stat().st_mode), 0o600)
                self.assertEqual(json.loads(result.read_text())["status"], "preview")
                self.assertNotIn(EMAIL, result.read_text())
            self.assertNotIn(EMAIL, self.stdout.getvalue() + self.stderr.getvalue())

    def test_explicit_write_authorizations_are_independent(self):
        with patch.object(register, "read_secret") as secret:
            for args in [("--submit-registration", "--pay"), ("--dry-run", "--add-to-cart"), ("--wait-for-sms",)]:
                with self.assertRaises(SystemExit):
                    register.main(["--email", EMAIL, *args])
            self.assertEqual(register.main(["--email", EMAIL, "--submit-registration", "--domain", ZONE]), 1)
            self.assertEqual(register.main(["--email", EMAIL, "--pay", "--domain", ZONE, "--months", "12",
                                            "--currency", "GEL", "--total", "10.50"]), 1)
            secret.assert_not_called()

    def test_password_has_no_generated_default_or_export(self):
        with tempfile.TemporaryDirectory() as tmp, patch("sys.stdin", io.StringIO("")):
            self.assertEqual(register.main(["--email", EMAIL, "--submit-registration", "--company", "Fixture",
                "--business-id", "000", "--phone", "000", "--password-stdin", "--artifact-dir", tmp]), 1)
            self.assertEqual([p.name for p in Path(tmp).rglob("*") if p.is_file()], ["result.json"])
            self.assertNotIn(EMAIL, self.stderr.getvalue() + self.stdout.getvalue())

    def signup_fixture(self, challenge=False, account_email=EMAIL):
        page = page_fixture()
        form = node()
        fields = {}
        def select(selector):
            if selector not in fields:
                item = node()
                item.fill.side_effect = lambda v: setattr(item, "value", v)
                item.input_value.side_effect = lambda: item.value
                fields[selector] = item
            return fields[selector]
        form.locator.side_effect = select
        def locate(selector):
            if selector == "form:visible":
                return SimpleNamespace(filter=lambda **kwargs: form)
            if selector == safety.ACCOUNT_MARKER:
                return node(account_email)
            if selector == 'input[autocomplete="one-time-code"]:visible':
                return node(count=int(challenge))
            return node()
        page.locator.side_effect = locate
        page.get_by_text.side_effect = lambda *a, **kw: node()
        page.expect_response.return_value = contextlib.nullcontext(SimpleNamespace(value=SimpleNamespace(ok=True, status=201)))
        return page, form

    def test_signup_needs_verified_account_and_never_enrolls_a_phone(self):
        args = SimpleNamespace(email=EMAIL, company="fixture", business_id="000", phone="000",
                               first_name=None, last_name=None)
        for challenge, email, expected in [(False, EMAIL, "confirmed"), (True, EMAIL, "submitted"),
                                          (False, "other@example.invalid", "submitted")]:
            with self.subTest(challenge=challenge, email=email):
                page, form = self.signup_fixture(challenge, email)
                result = {"status": "failed"}
                if expected == "confirmed":
                    register.register_account(page, args, "fixture", result)
                else:
                    with self.assertRaises(safety.BoundaryError):
                        register.register_account(page, args, "fixture", result)
                self.assertEqual(result["status"], expected)
                form.locator('button[type="submit"]').click.assert_called_once()
                page.goto.assert_called_once_with(safety.BASE_URL)
                page.screenshot.assert_not_called()
        response = SimpleNamespace(url=safety.BASE_URL + "/v1/accounts/signupv2", request=SimpleNamespace(method="POST"))
        self.assertTrue(register.signup_response(response))
        response.url = safety.BASE_URL + "/v1/accounts/signin"
        self.assertFalse(register.signup_response(response))

    def test_signup_http_success_without_creation_evidence_is_unconfirmed(self):
        page, _ = self.signup_fixture()
        response = Mock(ok=True, status=200)
        response.json.return_value = {"created": False}
        page.expect_response.return_value = contextlib.nullcontext(SimpleNamespace(value=response))
        args = SimpleNamespace(email=EMAIL, company="fixture", business_id="000", phone="000",
                               first_name=None, last_name=None)
        result = {"status": "failed"}
        with self.assertRaises(safety.BoundaryError):
            register.register_account(page, args, "fixture", result)
        self.assertEqual(result["status"], "submitted")

    def test_cli_returns_nonzero_for_uncertain_writes(self):
        def uncertain(*args):
            args[-1]["status"] = "unknown"
            raise TimeoutError("private-sentinel")
        playwright = MagicMock()
        module = SimpleNamespace(sync_playwright=lambda: playwright)
        with patch.dict("sys.modules", {"playwright.sync_api": module}), patch.object(register, "login"), \
             patch.object(register, "read_secret", return_value="fixture"), patch.object(register, "cart_action", uncertain):
            self.assertEqual(register.main(["--pay", "--email", EMAIL, "--domain", ZONE, "--total", "10",
                "--currency", "GEL", "--months", "12", "--checkout-id", "fixture"]), 1)
        with patch.dict("sys.modules", {"playwright.sync_api": module}), patch.object(dns, "login"), \
             patch.object(dns, "read_secret", return_value="fixture"), patch.object(dns, "open_domain_zone"), \
             patch.object(dns, "reconcile", uncertain):
            self.assertEqual(dns.main(["--email", EMAIL, "--domain", ZONE, "--apply", "--record", "A:@:192.0.2.1"]), 1)
        self.assertIn("unknown", self.stdout.getvalue())
        self.assertNotIn("private-sentinel", self.stderr.getvalue() + self.stdout.getvalue())

    def checkout_fixture(self):
        page = page_fixture()
        order = register.Order(ZONE, Decimal("10.50"), "GEL", 12)
        attrs = {"data-account-email": EMAIL, "data-checkout-id": "checkout-1", "data-total": "10.50",
                 "data-currency": "GEL", "data-status": "open", "data-item-count": "1"}
        item_attrs = {"data-total": "10.5", "data-currency": "GEL", "data-domain": ZONE,
                      "data-term-months": "12", "data-quantity": "1"}
        receipt_attrs = dict(attrs, **{"data-status": "paid", "data-receipt-id": "receipt-1"})
        cart, receipt = node(attrs=attrs), node(attrs=receipt_attrs)
        row = node(attrs=item_attrs)
        pay = node(attrs={"data-checkout-id": "checkout-1"})
        def locate(selector):
            if selector == safety.ACCOUNT_MARKER:
                return node(EMAIL)
            if selector == '[data-testid="cart"]':
                return cart
            if selector == '[data-testid="receipt"]':
                return receipt if pay.click.called else node(count=0)
            raise AssertionError("unexpected selector")
        page.locator.side_effect = locate
        cart.locator.side_effect = {'[data-testid="order-item"]': row, 'button[data-testid="pay"]': pay}.__getitem__
        receipt.locator.side_effect = {'[data-testid="order-item"]': row}.__getitem__
        return page, order, attrs, item_attrs, receipt_attrs, row, pay

    def test_pay_requires_exact_single_order(self):
        for in_item, key, value in [(False, "data-account-email", "other@example.invalid"),
                                   (False, "data-item-count", "2"), (False, "data-total", "10.51"),
                                   (False, "data-checkout-id", "different"), (False, "data-currency", "USD"),
                                   (True, "data-domain", "similar-demo.invalid"), (True, "data-term-months", "24"),
                                   (True, "data-quantity", "2")]:
            with self.subTest(key=key):
                page, order, attrs, item_attrs, _, _, pay = self.checkout_fixture()
                (item_attrs if in_item else attrs)[key] = value
                result = {"status": "failed"}
                with self.assertRaises(safety.BoundaryError):
                    register.cart_action(page, EMAIL, order, "checkout-1", True, result)
                pay.click.assert_not_called()
                self.assertEqual(result["status"], "failed")

    def test_receipt_must_confirm_same_checkout(self):
        for key, value in [(None, None), ("data-status", "pending"), ("data-receipt-id", ""), ("data-checkout-id", "old")]:
            page, order, _, _, receipt_attrs, _, pay = self.checkout_fixture()
            result = {"status": "failed"}
            if key:
                receipt_attrs[key] = value
                with self.assertRaises(safety.BoundaryError):
                    register.cart_action(page, EMAIL, order, "checkout-1", True, result)
                self.assertEqual(result["status"], "unknown")
            else:
                register.cart_action(page, EMAIL, order, "checkout-1", True, result)
                self.assertEqual(result["status"], "confirmed")
            pay.click.assert_called_once()

    def test_cart_addition_reconciles_without_paying(self):
        page, order, attrs, item_attrs, _, row, pay = self.checkout_fixture()
        cart = page.locator('[data-testid="cart"]')
        attrs["data-item-count"] = "0"
        row.count.return_value = 0
        offer = node(attrs=item_attrs)
        add = node()
        offer.locator.return_value = add
        def add_item():
            attrs["data-item-count"] = "1"
            row.count.return_value = 1
        add.click.side_effect = add_item
        original = page.locator.side_effect
        def locate(selector):
            if selector == '[data-testid="domain-result"]':
                return SimpleNamespace(all=lambda: [offer])
            if selector.startswith('[data-testid="cart-count"]'):
                return node("1")
            if selector.startswith('input[placeholder='):
                search = node()
                search.locator.return_value.get_by_role.return_value = node()
                return search
            return original(selector)
        page.locator.side_effect = locate
        result = {"status": "failed"}
        register.cart_action(page, EMAIL, order, None, False, result)
        self.assertEqual(result["status"], "confirmed")
        with self.assertRaises(safety.BoundaryError):
            register.cart_action(page, EMAIL, order, None, False, result)
        add.click.assert_called_once()
        pay.click.assert_not_called()


class DnsTests(unittest.TestCase):
    def test_parse_colons_and_ttl(self):
        data = {"type": "TXT", "name": "@", "value": "v=spf1 include:mail.invalid ~all", "ttl": 600}
        self.assertEqual(dns.record_fields(data).value, data["value"])
        for value in ["TXT:@:v=spf1 include:mail.invalid:600", "A:@:192.0.2.1:-1", "A:@:192.0.2.1:60:0"]:
            with self.assertRaises(safety.BoundaryError):
                dns.parse_record(value)
        self.assertFalse(dns.needs_add([dns.record_fields(data)], dns.record_fields(data)))

    def test_unique_row_and_independent_account_and_zone(self):
        for marker, duplicate, email in [(ZONE, False, EMAIL), ("other.invalid", False, EMAIL),
                                         (ZONE, True, EMAIL), (ZONE, False, "different@example.invalid")]:
            page = page_fixture()
            action = node(attrs={"href": "/profile/manage/1"})
            rows = []
            for name in ["similar-" + ZONE, ZONE, *([ZONE] if duplicate else [])]:
                row = node()
                row.locator.return_value.all.return_value = [node(name)]
                row.get_by_role.return_value = action
                rows.append(row)
            def locate(selector):
                if selector == safety.ACCOUNT_MARKER:
                    return node(email)
                if selector.startswith("tr,"):
                    return SimpleNamespace(all=lambda: rows)
                return node(marker)
            page.locator.side_effect = locate
            if marker == ZONE and not duplicate and email == EMAIL:
                dns.open_domain_zone(page, EMAIL, ZONE)
                self.assertTrue(page.url.endswith("/profile/manage/1"))
                rows[0].get_by_role.assert_not_called()
            else:
                with self.assertRaises(safety.BoundaryError):
                    dns.open_domain_zone(page, EMAIL, ZONE)
                if duplicate or email != EMAIL:
                    page.goto.assert_called_once()

    def test_save_checks_form_and_persisted_tuple(self):
        record = dns.parse_record("A:@:192.0.2.10:60")
        for field_ok, persisted in [(False, False), (True, False), (True, True)]:
            page = page_fixture()
            form, button = node(), node()
            form.count.side_effect = [0, 1]
            page.locator.return_value.filter.return_value = form
            page.get_by_role.return_value = node()
            form.get_by_role.return_value = button
            fields = {}
            for key in ("type", "name", "value", "ttl"):
                field = node()
                field.input_value.return_value = str(getattr(record, key)) if field_ok or key != "value" else "wrong"
                fields['select[name="type"]' if key == "type" else f'[name="{key}"]'] = field
            form.locator.side_effect = fields.__getitem__
            result = {"status": "failed"}
            with patch.object(dns, "verify_zone"), patch.object(dns, "read_records", return_value=[record] if persisted else []):
                if not persisted:
                    with self.assertRaises(safety.BoundaryError):
                        dns.add_record(page, EMAIL, ZONE, record, result, 2)
                else:
                    dns.add_record(page, EMAIL, ZONE, record, result, 2)
            self.assertEqual(button.click.call_count, int(field_ok))
            self.assertEqual(result["status"], "unknown" if field_ok else "failed")

    def test_partial_and_retry_reconcile_from_inventory(self):
        records = [dns.parse_record(f"A:@:192.0.2.{i}:60") for i in (1, 2)]
        existing = []
        def save(page, email, zone, record, result, idx):
            result.update(status="unknown", pending=idx)
            existing.append(record)
            if idx == 2:
                raise safety.BoundaryError("unknown")
        def result():
            return {"status": "failed", "verified": [], "pending": None}
        with contextlib.redirect_stdout(io.StringIO()) as buf, patch.object(dns, "read_records", side_effect=lambda *a: existing.copy()), \
             patch.object(dns, "add_record", side_effect=save) as add:
            preview = result()
            dns.reconcile(None, EMAIL, ZONE, records, False, preview)
            add.assert_not_called()
            first = result()
            with self.assertRaises(safety.BoundaryError):
                dns.reconcile(None, EMAIL, ZONE, records, True, first)
            self.assertEqual(first, {"status": "unknown", "verified": [1], "pending": 2})
            retry = result()
            dns.reconcile(None, EMAIL, ZONE, records, True, retry)
            self.assertEqual(retry, {"status": "confirmed", "verified": [1, 2], "pending": None})
            self.assertEqual(add.call_count, 2)
            self.assertNotIn("192.0.2", buf.getvalue())
