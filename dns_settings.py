#!/usr/bin/env python3
"""
Domenebi.ge DNS management flow automation (existing account).

Scope:
- Login to existing account
- Open target domain zone/management page
- Add DNS records: A / NS / CNAME / TXT
- Save/apply changes
- Capture confirmation/error states and artifacts
"""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from playwright.sync_api import sync_playwright

BASE_URL = "https://domenebi.ge"


def log(msg: str):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")


def parse_record(s: str) -> dict:
    # format: TYPE:name:value[:ttl[:priority]]
    parts = s.split(":")
    if len(parts) < 3:
        raise ValueError(f"Invalid --record format: {s}")
    record_type, name, value = parts[0].upper().strip(), parts[1].strip(), parts[2].strip()
    ttl = parts[3].strip() if len(parts) >= 4 and parts[3].strip() else None
    priority = parts[4].strip() if len(parts) >= 5 and parts[4].strip() else None
    if record_type not in {"A", "NS", "CNAME", "TXT"}:
        raise ValueError(f"Unsupported record type: {record_type}")
    return {
        "type": record_type,
        "name": name,
        "value": value,
        "ttl": ttl,
        "priority": priority,
    }


def first_visible(page, selectors, timeout=1200):
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=timeout):
                return loc, sel
        except Exception:
            pass
    return None, None


def click_any(page, selectors, label: str, timeout=1200, force=False):
    loc, sel = first_visible(page, selectors, timeout=timeout)
    if not loc:
        return False, None
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    try:
        loc.click(timeout=2500, force=force)
        log(f"Clicked {label} via: {sel}")
        return True, sel
    except Exception:
        return False, sel


def fill_any(page, selectors, value: str, label: str, timeout=1200):
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=timeout) and loc.is_enabled():
                loc.fill(value)
                log(f"Filled {label} via: {sel}")
                return True, sel
        except Exception:
            pass
    return False, None


def save_shot(page, out_dir: Path, name: str):
    path = out_dir / f"{name}.png"
    page.screenshot(path=str(path), full_page=True)
    return str(path)


def open_auth_modal(page):
    selectors = [
        "#header-cart + div",
        'button:has-text("შესვლა")',
        'a:has-text("შესვლა")',
        'text=შესვლა',
        'text=Login',
        'text=Sign in',
        'text=ავტორიზაცია',
    ]
    ok, sel = click_any(page, selectors, "auth trigger", timeout=2500)
    if not ok:
        raise RuntimeError(f"Auth trigger not found. last={sel}")
    page.wait_for_timeout(1200)


def login(page, email: str, password: str):
    open_auth_modal(page)

    # Ensure login tab (not registration)
    click_any(page, [
        'span.cursor-pointer:has-text("შესვლა")',
        'button:has-text("შესვლა")',
        'text=Login',
        'text=Sign in',
    ], "login tab", timeout=900)

    ok_u, _ = fill_any(page, [
        "input#username",
        'input[type="email"]',
        'input[name*="email" i]',
    ], email, "email")
    ok_p, _ = fill_any(page, [
        "input#password",
        'input[type="password"]',
    ], password, "password")

    if not (ok_u and ok_p):
        raise RuntimeError("Login fields not found")

    ok_submit, _ = click_any(page, [
        'button[type="submit"]',
        'button:has-text("შესვლა")',
        'button:has-text("Login")',
        'button:has-text("Sign in")',
    ], "login submit", timeout=2500)
    if not ok_submit:
        raise RuntimeError("Login submit button not found")

    page.wait_for_timeout(3000)

    # Fail fast on auth errors / still unauthenticated state
    body = ""
    try:
        body = page.inner_text("body")
    except Exception:
        pass

    auth_error_markers = ["არასწორი", "შეცდომა", "invalid", "wrong", "not found"]
    if any(m in body.lower() for m in [x.lower() for x in auth_error_markers]) and page.locator("input#username").first.is_visible(timeout=500):
        raise RuntimeError("Login appears failed (auth form/error still visible)")

    authed_indicators = [
        "/profile" in page.url,
        page.locator('a[href*="/profile"]').first.count() > 0,
    ]
    if not any(authed_indicators):
        # try entering profile directly; if redirected back/home+auth then fail
        page.goto(f"{BASE_URL}/profile", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1200)
        if "/profile" not in page.url:
            raise RuntimeError("Login not confirmed (profile not reachable)")


def open_domain_zone(page, domain: str):
    # Direct profile routes first
    for route in [
        f"{BASE_URL}/profile/domains",
        f"{BASE_URL}/profile/domain",
        f"{BASE_URL}/profile",
    ]:
        try:
            page.goto(route, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500)
            if "/profile" in page.url:
                break
        except Exception:
            pass

    # Domain row/card/entry access selectors
    domain_row_selectors = [
        f'a:has-text("{domain}")',
        f'tr:has-text("{domain}")',
        f'[class*="domain" i]:has-text("{domain}")',
        f'[data-testid*="domain" i]:has-text("{domain}")',
    ]
    row, sel = first_visible(page, domain_row_selectors, timeout=3000)
    if not row:
        raise RuntimeError(f"Domain entry not found for: {domain}")
    log(f"Found domain entry via: {sel}")

    # Usually there is a Manage button near row/card
    manage_selectors = [
        f'tr:has-text("{domain}") button:has-text("მართვა")',
        f'div:has-text("{domain}") button:has-text("მართვა")',
        f'div:has-text("{domain}") a:has-text("მართვა")',
        'button:has-text("მართვა")',
        'a:has-text("მართვა")',
        'text=Manage',
    ]
    ok, _ = click_any(page, manage_selectors, "domain manage")
    if not ok:
        # fallback click domain row itself
        try:
            row.click(timeout=2500)
            ok = True
        except Exception:
            pass
    if not ok:
        raise RuntimeError("Could not open domain management page")

    page.wait_for_timeout(1800)

    # Try opening nameserver/records tab
    click_any(page, [
        'text=Nameservers',
        'text=NS-ის მართვა',
        'text=NS ჩანაწერები',
        'text=ჩანაწერები',
        'text=Records',
    ], "records tab", timeout=1200)
    page.wait_for_timeout(1000)


def ensure_records_ui(page):
    # Activate Premium DNS if needed
    click_any(page, [
        'button:has-text("Premium DNS გააქტიურება")',
        'button:has-text("Activate Premium DNS")',
        'button:has-text("გაიაქტიურე Premium DNS")',
    ], "activate premium dns", timeout=900)
    page.wait_for_timeout(1000)


def add_record(page, record: dict):
    # Open add record modal/form
    ok, _ = click_any(page, [
        'button:has-text("ახალი ჩანაწერის დამატება")',
        'button:has-text("Add new record")',
        'text=ახალი ჩანაწერის დამატება',
        'text=New records',
    ], "add new dns")
    if not ok:
        raise RuntimeError("Add-record button not found")

    page.wait_for_timeout(800)

    # Type selector (dropdown/select/chips)
    type_value = record["type"]
    click_any(page, [
        'label:has-text("Type") + *',
        'select[name*="type" i]',
        'input[name*="type" i]',
        'button:has-text("A")',
    ], "record type control", timeout=800)

    # direct select option path
    try:
        page.locator('select[name*="type" i], select[id*="type" i]').first.select_option(type_value)
        log(f"Selected record type via <select>: {type_value}")
    except Exception:
        click_any(page, [
            f'text="{type_value}"',
            f'li:has-text("{type_value}")',
            f'div[role="option"]:has-text("{type_value}")',
        ], f"record type option {type_value}", timeout=800)

    fill_any(page, [
        'input[name*="name" i]',
        'input[id*="name" i]',
        'input[placeholder*="Name" i]',
        'input[placeholder*="სახელი" i]',
    ], record["name"], "record name")

    fill_any(page, [
        'textarea[name*="value" i]',
        'input[name*="value" i]',
        'input[id*="value" i]',
        'input[placeholder*="Value" i]',
        'input[placeholder*="IP" i]',
        'input[placeholder*="Target" i]',
    ], record["value"], "record value")

    if record.get("ttl"):
        fill_any(page, [
            'input[name*="ttl" i]',
            'input[id*="ttl" i]',
            'input[placeholder*="TTL" i]',
        ], str(record["ttl"]), "record ttl")

    if record["type"] in {"NS"} and record.get("priority"):
        fill_any(page, [
            'input[name*="priority" i]',
            'input[id*="priority" i]',
            'input[placeholder*="priority" i]',
        ], str(record["priority"]), "record priority")

    ok_save, _ = click_any(page, [
        'button:has-text("შენახვა")',
        'button:has-text("Save")',
        'button[type="submit"]',
        'button:has-text("დამატება")',
        'button:has-text("Add")',
    ], "record save", timeout=2000)
    if not ok_save:
        raise RuntimeError("Save/Add button not found for record modal")

    page.wait_for_timeout(1500)


def detect_confirmation(page) -> dict:
    body = ""
    try:
        body = page.inner_text("body")
    except Exception:
        pass

    confirmations = {
        "dns_add_success": "DNS წარმატებით დაემატა" in body or "success" in body.lower(),
        "dns_change_success": "DNS წარმატებით შეიცვალა" in body,
        "ns_change_failed": "NS-ების ცვლილება ვერ მოხერხდა" in body,
        "check_valid": "გთხოვთ, გადაამოწმოთ ჩანაწერების სისწორე" in body,
    }

    # Capture toast/alert text candidates
    alert_texts = []
    for sel in ["[role='alert']", ".toast", ".notification", ".alert", ".snackbar"]:
        try:
            nodes = page.locator(sel)
            count = min(nodes.count(), 5)
            for i in range(count):
                txt = (nodes.nth(i).inner_text() or "").strip()
                if txt:
                    alert_texts.append(txt)
        except Exception:
            pass

    confirmations["alerts"] = alert_texts
    return confirmations


def main():
    parser = argparse.ArgumentParser(description="Manage DNS records on domenebi.ge for existing account")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--domain", required=True, help="Target domain (e.g., domenebi.ge)")
    parser.add_argument("--record", action="append", required=True,
                        help="Record format TYPE:name:value[:ttl[:priority]]. Can be repeated")
    parser.add_argument("--no-headless", action="store_true")
    parser.add_argument("--artifact-dir", default="/home/exedev/clawd/artifacts/domenebi")

    args = parser.parse_args()

    records = [parse_record(r) for r in args.record]
    run_dir = Path(args.artifact_dir) / f"dns-flow_{int(time.time())}"
    run_dir.mkdir(parents=True, exist_ok=True)

    network_log_path = run_dir / "network.jsonl"
    result_path = run_dir / "result.json"

    result = {
        "started_at": datetime.now().isoformat(),
        "domain": args.domain,
        "records": records,
        "artifacts": {},
        "selectors_used": {
            "zone_access": [
                "text=<domain>", "button:has-text('მართვა')", "text=NS-ის მართვა", "text=Records"
            ],
            "add_record": [
                "button:has-text('ახალი ჩანაწერის დამატება')", "button:has-text('Add new record')"
            ],
            "save_apply": [
                "button:has-text('შენახვა')", "button:has-text('Save')", "button[type='submit']"
            ],
            "confirmation": [
                "text=DNS წარმატებით დაემატა", "text=DNS წარმატებით შეიცვალა", "[role='alert']", ".toast"
            ],
        },
    }

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.no_headless)
        context = browser.new_context(viewport={"width": 1366, "height": 900})
        page = context.new_page()

        def on_response(resp):
            try:
                if "domenebi.ge" not in resp.url:
                    return
                rec = {
                    "ts": time.time(),
                    "status": resp.status,
                    "url": resp.url,
                    "method": resp.request.method,
                }
                with network_log_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except Exception:
                pass

        page.on("response", on_response)

        try:
            log("Opening domenebi.ge")
            page.goto(BASE_URL, wait_until="domcontentloaded", timeout=60000)
            result["artifacts"]["00_home"] = save_shot(page, run_dir, "00_home")

            log("Logging in")
            login(page, args.email, args.password)
            result["artifacts"]["01_after_login"] = save_shot(page, run_dir, "01_after_login")

            log(f"Opening domain zone: {args.domain}")
            open_domain_zone(page, args.domain)
            ensure_records_ui(page)
            result["artifacts"]["02_zone"] = save_shot(page, run_dir, "02_zone")

            for idx, rec in enumerate(records, start=1):
                log(f"Adding record {idx}/{len(records)}: {rec['type']} {rec['name']} -> {rec['value']}")
                add_record(page, rec)
                result["artifacts"][f"03_record_{idx}"] = save_shot(page, run_dir, f"03_record_{idx}")

            conf = detect_confirmation(page)
            result["confirmation"] = conf
            result["artifacts"]["04_final"] = save_shot(page, run_dir, "04_final")
            result["status"] = "ok" if (conf.get("dns_add_success") or not conf.get("ns_change_failed")) else "warning"

        except Exception as e:
            result["status"] = "error"
            result["error"] = str(e)
            try:
                result["artifacts"]["error"] = save_shot(page, run_dir, "error")
            except Exception:
                pass
        finally:
            result["artifacts"]["network"] = str(network_log_path)
            result["finished_at"] = datetime.now().isoformat()
            with result_path.open("w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            browser.close()

    print(str(result_path))


if __name__ == "__main__":
    main()
