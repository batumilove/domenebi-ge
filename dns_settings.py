#!/usr/bin/env python3
"""Preview or apply DNS additions for one verified registrar account and zone."""
import argparse
from dataclasses import dataclass, replace
import ipaddress
import json
import re
import sys
from urllib.parse import urljoin, urlsplit

from portal_safety import (ACCOUNT_MARKER, BASE_URL, BoundaryError, RegistrarParser, account, account_email, diagnostics, domain_name,
                           one, read_secret, require_origin)


@dataclass(frozen=True)
class Record:
    type: str
    name: str
    value: str
    ttl: int | None = None


def record_fields(fields):
    if not isinstance(fields, dict) or set(fields) - {"type", "name", "value", "ttl"}:
        raise BoundaryError("invalid record fields")
    if not all(isinstance(fields.get(k), str) for k in ("type", "name", "value")):
        raise BoundaryError("type, name and value are required")
    kind, name, value = fields["type"].upper(), fields["name"].lower(), fields["value"]
    if kind not in {"A", "NS", "CNAME", "TXT"}:
        raise BoundaryError("unsupported record type")
    label = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
    if name != "@" and (len(name) > 253 or not re.fullmatch(fr"(?:\*\.)?{label}(?:\.{label})*|\*", name)):
        raise BoundaryError("expected a relative record name or @")
    if kind == "A":
        try:
            value = str(ipaddress.IPv4Address(value))
        except ValueError:
            raise BoundaryError("invalid IPv4 value") from None
    elif kind in {"NS", "CNAME"}:
        value = domain_name(value)
    elif not value or any(ord(c) < 32 or c == "\x7f" for c in value):
        raise BoundaryError("invalid TXT value")
    ttl = fields.get("ttl")
    if ttl is not None:
        if not re.fullmatch(r"[0-9]{1,10}", str(ttl)) or int(ttl) > 2147483647:
            raise BoundaryError("invalid TTL")
        ttl = int(ttl)
    return Record(kind, name, value, ttl)


def parse_record(value):
    parts = value.split(":")
    if not 3 <= len(parts) <= 4 or parts[0].upper() == "TXT" and len(parts) != 3:
        raise BoundaryError("ambiguous record; use --record-json for TXT values or TTLs")
    return record_fields(dict(zip(("type", "name", "value", "ttl"), parts)))


def login(page, email, password):
    page.goto(BASE_URL)
    require_origin(page.url)
    trigger = page.locator('#header-cart + div:visible, [data-testid="auth-button"]:visible')
    one(trigger, "login trigger").click()
    form = one(page.locator("form:visible").filter(has=page.locator("input#username")), "login form")
    require_origin(page.url)
    one(form.locator("input#username"), "username field").fill(email)
    one(form.locator("input#password"), "password field").fill(password)
    one(form.locator('button[type="submit"]'), "login submit control").click()
    page.locator(ACCOUNT_MARKER).first.wait_for()
    account(page, email)


def open_domain_zone(page, email, zone):
    page.goto(BASE_URL + "/profile/domains")
    account(page, email)
    rows = page.locator('tr, [data-testid="domain-row"]')
    matches = []
    for row in rows.all():
        names = row.locator('td, [data-domain-name]').all()
        if any((cell.get_attribute("data-domain-name") or cell.inner_text()).strip()
               .lower().removesuffix(".") == zone for cell in names):
            matches.append(row)
    if len(matches) != 1:
        raise BoundaryError("expected one exact domain row")
    action = one(matches[0].get_by_role("link", name=re.compile(r"^(Manage|მართვა)$", re.I)), "zone management link")
    href = action.get_attribute("href")
    if not href:
        raise BoundaryError("missing zone management destination")
    target = urljoin(page.url, href)
    require_origin(target)
    if not urlsplit(target).path.startswith("/profile/"):
        raise BoundaryError("unexpected management path")
    page.goto(target)
    verify_zone(page, email, zone)


def verify_zone(page, email, zone):
    account(page, email)
    marker = one(page.locator('[data-zone-name], [data-testid="zone-name"], h1[aria-label="DNS zone"]'), "active DNS zone")
    if domain_name(marker.get_attribute("data-zone-name") or marker.inner_text()) != zone:
        raise BoundaryError("active DNS zone mismatch")


def relative_owner(value, zone):
    name = value.strip().lower()
    absolute = name.removesuffix(".")
    if absolute == zone:
        return "@"
    if absolute.endswith("." + zone):
        return absolute[:-(len(zone) + 1)]
    if name.endswith(".") or not name:
        raise BoundaryError("unexpected record owner in DNS inventory")
    return name


def read_records(page, email, zone):
    verify_zone(page, email, zone)
    table = one(page.locator('table[aria-label="DNS records"], table[data-testid="dns-records"]'), "DNS records table")
    headers = [text.strip().lower() for text in table.locator("thead th").all_inner_texts()]
    if not {"type", "name", "value", "ttl"} <= set(headers) or len(headers) != len(set(headers)):
        raise BoundaryError("unrecognized DNS table columns")
    rows = table.locator("tbody tr").all()
    if table.get_attribute("data-total") != str(len(rows)):
        raise BoundaryError("complete DNS inventory could not be verified")
    records = []
    for row in rows:
        values = row.locator("td").all_inner_texts()
        if len(values) != len(headers):
            raise BoundaryError("incomplete DNS row")
        fields = dict(zip(headers, values))
        fields["name"] = relative_owner(fields["name"], zone)
        # Other RR types can still conflict with a CNAME at the same owner.
        if fields["type"].upper() not in {"A", "NS", "CNAME", "TXT"}:
            records.append(Record(fields["type"].upper(), fields["name"].lower(), fields["value"]))
        else:
            records.append(record_fields({k: fields[k] for k in ("type", "name", "value", "ttl")}))
    return records


def needs_add(existing, desired):
    owner = [r for r in existing if r.name == desired.name]
    same = [r for r in owner if r.type == desired.type and r.value == desired.value]
    if len(same) > 1 or any(r.type != desired.type and "CNAME" in (r.type, desired.type) for r in owner):
        raise BoundaryError("conflicting or duplicate DNS records")
    if any(r.type == desired.type and r.ttl is not None and desired.ttl not in (None, r.ttl) for r in owner):
        raise BoundaryError("record set TTL conflict")
    if desired.type == "CNAME" and any(r.value != desired.value for r in owner):
        raise BoundaryError("CNAME target conflict")
    return not same


def add_record(page, email, zone, record, result, idx):
    verify_zone(page, email, zone)
    forms = page.locator("form:visible").filter(has=page.locator('select[name="type"]'))
    if forms.count():
        raise BoundaryError("a record editor is already open")
    one(page.get_by_role("button", name=re.compile(r"^(Add new record|ახალი ჩანაწერის დამატება)$", re.I)),
        "add-record control").click()
    forms.first.wait_for(state="visible")
    form = one(forms, "record form")
    kind = one(form.locator('select[name="type"]'), "record type")
    kind.select_option(record.type)
    controls = {"type": kind}
    values = {"type": record.type, "name": record.name, "value": record.value}
    for key in ("name", "value", "ttl"):
        field = one(form.locator(f'[name="{key}"]'), f"record {key}")
        controls[key] = field
        if key == "ttl":
            ttl = record_fields(dict(type=record.type, name=record.name, value=record.value,
                                     ttl=field.input_value() if record.ttl is None else record.ttl)).ttl
            values[key] = str(ttl)
        field.fill(values[key])
    verify_zone(page, email, zone)
    if any(field.input_value() != values[key] for key, field in controls.items()):
        raise BoundaryError("DNS form readback mismatch")
    button = one(form.get_by_role("button", name=re.compile(r"^(Save|Add|შენახვა|დამატება)$", re.I)), "DNS save control")
    if not button.is_enabled():
        raise BoundaryError("DNS save control is disabled")
    result.update(status="unknown", pending=idx)
    button.click()
    form.wait_for(state="hidden")
    page.reload()
    persisted = read_records(page, email, zone)
    if persisted.count(replace(record, ttl=int(values["ttl"]))) != 1:
        raise BoundaryError("DNS save outcome unknown")


def reconcile(page, email, zone, records, apply, result):
    existing = read_records(page, email, zone)
    planned = existing.copy()
    for idx, record in enumerate(records, 1):
        action = needs_add(planned, record)
        if action:
            planned.append(record)
        # The tuple value may be an ownership token. Identify it by input position.
        print(f"{zone} #{idx} {record.type} {record.name}: {'add' if action else 'present'}")
    if not apply:
        result["status"] = "preview"
        return
    for idx, record in enumerate(records, 1):
        if needs_add(read_records(page, email, zone), record):
            add_record(page, email, zone, record, result, idx)
        result["verified"].append(idx)
        result.update(status="failed", pending=None)
    result["status"] = "confirmed"


class RecordArgument(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        arguments = getattr(namespace, self.dest) or []
        setattr(namespace, self.dest, [*arguments, (option_string, values)])


def main(argv=None):
    parser = RegistrarParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--email", required=True)
    parser.add_argument("--password-stdin", action="store_true")
    parser.add_argument("--domain", required=True)
    parser.add_argument("--record", "--record-json", dest="records", action=RecordArgument)
    parser.add_argument("--apply", action="store_true", help="apply the displayed additions to the verified zone")
    parser.add_argument("--artifact-dir", help="opt in to a private status-only summary")
    parser.add_argument("--no-headless", action="store_true")
    args = parser.parse_args(argv)
    result = dict(status="failed", verified=[], pending=None)
    try:
        account_email(args.email)
        zone = domain_name(args.domain)
        records = [record_fields(json.loads(value)) if option == "--record-json" else parse_record(value)
                   for option, value in args.records or []]
        if not records:
            raise BoundaryError("specify one or more DNS records")
        password = read_secret("Password", args.password_stdin)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=not args.no_headless)
            page = browser.new_page()
            login(page, args.email, password)
            open_domain_zone(page, args.email, zone)
            reconcile(page, args.email, zone, records, args.apply, result)
    except BoundaryError as error:
        print(error, file=sys.stderr)
    except Exception:
        print("DNS input, browser, or provider verification failed", file=sys.stderr)
    print(f"{result['status']}; verified input indices {result['verified']}; pending {result['pending']}")
    diagnostics(args.artifact_dir, result["status"], result["verified"], result["pending"])
    return 0 if result["status"] in {"confirmed", "preview"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
