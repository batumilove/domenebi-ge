"""Offline Playwright integration. Run with unittest discover -s tests -p browser_fixture.py."""
from decimal import Decimal
import os
import unittest

from playwright.sync_api import sync_playwright

import dns_settings as dns
from portal_safety import BASE_URL, BoundaryError
import register


EMAIL = "operator@example.invalid"
ZONE = "fixture.invalid"

HEADER = '<header><span data-account-email="operator@example.invalid">Operator</span></header>'
DOMAINS = '''<table>
  <tr><td>similar-fixture.invalid</td><td><a href="/profile/other">Manage</a></td></tr>
  <tr><td>fixture.invalid</td><td><a href="/profile/fixture">Manage</a></td></tr>
</table>'''

DNS = '''
<h1 data-zone-name="fixture.invalid">fixture.invalid</h1>
<table aria-label="DNS records" data-total="0">
  <thead><tr><th>Type</th><th>Name</th><th>Value</th><th>TTL</th></tr></thead>
  <tbody></tbody>
</table>
<button id="add">Add new record</button>
<form hidden>
  <select name="type"><option>A</option><option>TXT</option></select>
  <input name="name"><input name="value"><input name="ttl" value="600">
  <button type="submit">Save</button>
</form>
<script>
const table = document.querySelector('table');
const records = JSON.parse(sessionStorage.getItem('fixtureRecords') || '[]');
for (const fields of records) {
  const row = table.tBodies[0].insertRow();
  for (const field of fields) row.insertCell().textContent = field;
}
table.dataset.total = String(records.length);
const form = document.querySelector('form');
document.querySelector('#add').onclick = () => { form.hidden = false; };
form.onsubmit = (event) => {
  event.preventDefault();
  records.push(['type', 'name', 'value', 'ttl'].map(key => form.elements[key].value));
  sessionStorage.setItem('fixtureRecords', JSON.stringify(records));
  form.hidden = true;
};
</script>
'''

CART = '''
<section data-testid="cart" data-account-email="operator@example.invalid" data-checkout-id="fixture-order"
         data-item-count="1" data-status="open" data-currency="GEL" data-total="20.00">
  <div data-testid="order-item" data-domain="fixture.invalid" data-quantity="1"
       data-term-months="12" data-currency="GEL" data-total="20.00">fixture.invalid</div>
  <button data-testid="pay" data-checkout-id="fixture-order">Pay</button>
</section>
<script>
const cart = document.querySelector('section');
cart.querySelector('button').onclick = () => {
  cart.dataset.testid = 'receipt';
  cart.dataset.status = 'paid';
  cart.dataset.receiptId = 'fixture-receipt';
  cart.querySelector('button').remove();
};
</script>
'''


class BrowserFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver = sync_playwright().start()
        cls.addClassCleanup(cls.driver.stop)
        cls.browser = cls.driver.chromium.launch(
            executable_path=os.environ.get("REGISTRAR_TEST_BROWSER"),
            args=["--disable-background-networking", "--disable-component-update", "--host-resolver-rules=MAP * ~NOTFOUND"],
        )
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.context = self.browser.new_context(offline=True, service_workers="block")
        self.addCleanup(self.context.close)
        self.unexpected = []
        fixtures = {BASE_URL + "/profile/domains": DOMAINS, BASE_URL + "/profile/fixture": DNS,
                    BASE_URL + "/cart": CART}
        def fixture(route):
            content = fixtures.get(route.request.url)
            if content is None or route.request.method != "GET":
                self.unexpected.append(route.request.method)
                route.abort()
                return
            route.fulfill(content_type="text/html; charset=utf-8", body=HEADER + content)
        self.context.route("**/*", fixture)
        self.page = self.context.new_page()
        self.page.set_default_timeout(3000)

    def tearDown(self):
        self.assertEqual(self.unexpected, [])

    def test_verified_dns_addition_survives_reload_and_retry(self):
        dns.open_domain_zone(self.page, EMAIL, ZONE)
        record = dns.record_fields(dict(type="TXT", name="@", value="fixture:literal", ttl=600))
        for _ in range(2):
            result = {"status": "failed", "verified": [], "pending": None}
            dns.reconcile(self.page, EMAIL, ZONE, [record], True, result)
            self.assertEqual(result, {"status": "confirmed", "verified": [1], "pending": None})
            self.assertEqual(dns.read_records(self.page, EMAIL, ZONE), [record])

    def test_payment_refuses_wrong_terms_and_confirms_matching_receipt(self):
        wrong = register.Order(ZONE, Decimal("21"), "GEL", 12)
        result = {"status": "failed"}
        with self.assertRaises(BoundaryError):
            register.cart_action(self.page, EMAIL, wrong, "fixture-order", True, result)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.page.locator('[data-testid="receipt"]').count(), 0)
        exact = register.Order(ZONE, Decimal("20"), "GEL", 12)
        register.cart_action(self.page, EMAIL, exact, "fixture-order", True, result)
        self.assertEqual(result["status"], "confirmed")
