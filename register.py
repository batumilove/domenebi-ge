#!/usr/bin/env python3
"""
Domenebi.ge Business Account Registration Automation

This script automates business account registration on domenebi.ge
(.GE domain registrar for Georgia).

Usage:
    python3 register.py --email "user@example.com" --company "COMPANY" \
        --business-id "445527948" --phone "575750420" \
        --first-name "Name" --last-name "Surname"
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from datetime import datetime

# Try to import playwright, provide helpful error if not installed
try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
except ImportError:
    print("Error: playwright is not installed.")
    print("Install with: pip3 install playwright && playwright install chromium")
    sys.exit(1)

# Configuration
BASE_URL = "https://domenebi.ge"
DEFAULT_TIMEOUT = 30000  # 30 seconds


def log(message: str):
    """Print timestamped log message."""
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")


def save_credentials(email: str, password: str, company: str, business_id: str, 
                     phone: str, first_name: str, last_name: str, output_dir: str = None):
    """Save account credentials to file."""
    if output_dir is None:
        output_dir = Path.home() / "clawd" / "memory"
    else:
        output_dir = Path(output_dir)
    
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # Clean email for filename
    safe_email = email.replace("@", "_at_").replace(".", "_")
    output_file = output_dir / f"domenebi-ge_{safe_email}.json"
    
    data = {
        "service": "domenebi.ge",
        "email": email,
        "password": password,
        "company": company,
        "business_id": business_id,
        "phone": phone,
        "first_name": first_name,
        "last_name": last_name,
        "created_at": datetime.now().isoformat(),
        "notes": "Business account for .GE domain registration"
    }
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    
    log(f"Credentials saved to: {output_file}")
    return output_file


def wait_for_sms_code() -> str:
    """Prompt user for SMS verification code."""
    print("\n" + "="*60)
    print("SMS VERIFICATION REQUIRED")
    print("="*60)
    print("Please check your phone for the SMS verification code from domenebi.ge")
    print("Enter the code below:")
    code = input("> ").strip()
    return code


def _make_artifact_dir(base: str = None) -> Path:
    root = Path(base) if base else (Path.home() / "clawd" / "memory" / "domenebi-ge-artifacts")
    run_dir = root / datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def _save_step(page, artifact_dir: Path, step: str, details: dict = None):
    ts = int(time.time() * 1000)
    shot = artifact_dir / f"{ts}_{step}.png"
    html = artifact_dir / f"{ts}_{step}.html"
    try:
        page.screenshot(path=str(shot), full_page=True)
    except Exception as e:
        log(f"Artifact screenshot failed for {step}: {e}")
    try:
        html.write_text(page.content(), encoding='utf-8')
    except Exception as e:
        log(f"Artifact html dump failed for {step}: {e}")

    if details:
        trace_file = artifact_dir / "trace.jsonl"
        row = {
            "ts": datetime.now().isoformat(),
            "step": step,
            "url": page.url,
            **details,
        }
        with open(trace_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def automate_domain_purchase(page, domain: str, artifact_dir: Path, dry_run: bool = False) -> dict:
    """Run domain search -> add to cart -> checkout sequence on already authenticated session."""
    result = {
        "ok": False,
        "domain": domain,
        "failure": None,
        "steps": [],
        "artifact_dir": str(artifact_dir),
    }

    def step(name, fn):
        try:
            fn()
            result["steps"].append(name)
            _save_step(page, artifact_dir, name, {"ok": True})
            return True
        except Exception as e:
            result["failure"] = f"{name}: {e}"
            _save_step(page, artifact_dir, f"{name}_failed", {"ok": False, "error": str(e)})
            return False

    def open_home():
        page.goto(BASE_URL, timeout=60000)
        page.wait_for_load_state('networkidle')

    if not step("00_home", open_home):
        return result

    # 1) Search domain from hero input
    search_input = page.locator('input[placeholder="შეიყვანეთ სასურველი სიტყვა"]').first
    if search_input.count() == 0:
        search_input = page.locator('input[placeholder*="სასურველი სიტყვა" i], input[placeholder*="domain" i]').first

    def do_search():
        if not search_input.is_visible(timeout=5000):
            raise Exception("search input not visible")
        search_input.fill(domain)
        # Prefer button in same container
        parent = search_input.locator('xpath=..')
        btn = parent.locator('button').first
        if btn.count() == 0:
            btn = page.locator('button:has(i.icon-Search1), button:has-text("ძებნა"), button:has-text("Search")').first
        if not _safe_click(page, btn, "domain search button"):
            raise Exception("could not click search button")
        page.wait_for_url('**/domain/search?**', timeout=20000)
        page.wait_for_timeout(1500)

    if not step("01_search_domain", do_search):
        return result

    # 2) Add available domain to cart
    def add_to_cart():
        add_btn = page.locator('#main-add-to-cart').first
        if add_btn.count() == 0:
            add_btn = page.locator('button:has-text("დამატება"), button:has-text("Add")').first
        if not add_btn.is_visible(timeout=7000):
            raise Exception("add-to-cart button not visible (domain may be unavailable)")
        if not _safe_click(page, add_btn, "add to cart"):
            raise Exception("failed to click add to cart")
        page.wait_for_timeout(1200)
        txt = add_btn.inner_text().strip().lower()
        if ("კალათ" not in txt) and ("added" not in txt):
            log(f"add button text after click: {txt}")

    if not step("02_add_to_cart", add_to_cart):
        return result

    # 3) Go to cart / checkout entry
    def go_cart():
        continue_btn = page.locator('button:has-text("გაგრძელება"), button:has-text("Continue")').first
        if not continue_btn.is_visible(timeout=5000):
            raise Exception("continue button not visible after add")
        if not _safe_click(page, continue_btn, "continue to cart"):
            raise Exception("failed to click continue")
        page.wait_for_url('**/cart**', timeout=20000)
        page.wait_for_timeout(1000)

    if not step("03_open_cart", go_cart):
        return result

    # 4) Verify auth state / attempt to continue checkout
    def checkout_or_auth_gate():
        login_user = page.locator('input[name="username"], input[placeholder="Username"]').first
        login_pass = page.locator('input[name="password"], input[type="password"]').first
        if login_user.count() > 0 and login_user.is_visible(timeout=1500) and login_pass.is_visible(timeout=1500):
            raise Exception("auth required at /cart (session not logged in)")

        proceed = page.locator('a:has-text("გაგრძელება"), button:has-text("გაგრძელება"), div:has-text("გაგრძელება"), [role="link"][name*="გაგრძელება" i], button:has-text("გადახდა"), button:has-text("Checkout"), button:has-text("Continue"), button:has-text("Pay")').first
        if proceed.count() == 0 or not proceed.is_visible(timeout=5000):
            # fallback: role or any text match near total block
            proceed = page.locator('a:has-text("Checkout"), :has-text("გაგრძელება")').first
            if proceed.count() == 0 or not proceed.is_visible(timeout=5000):
                raise Exception("checkout proceed button not found on cart")

        cls = (proceed.get_attribute('class') or '')
        if 'pointer-events-none' in cls or 'opacity-60' in cls:
            log("Checkout button looks disabled; trying click anyway")

        if dry_run:
            return

        _safe_click(page, proceed, "proceed checkout")
        page.wait_for_timeout(2500)

    if not step("04_checkout_gate", checkout_or_auth_gate):
        return result

    # 5) Best-effort payment/confirm step detection
    def payment_confirm_probe():
        pay_selectors = [
            'button:has-text("გადახდა")',
            'button:has-text("Pay")',
            'button:has-text("დადასტურება")',
            'button:has-text("Confirm")',
            'button:has-text("შეკვეთის დასრულება")',
        ]
        for sel in pay_selectors:
            try:
                b = page.locator(sel).first
                if b.count() > 0 and b.is_visible(timeout=800):
                    if not dry_run:
                        _safe_click(page, b, f"payment confirm via {sel}")
                        page.wait_for_timeout(2000)
                    return
            except Exception:
                continue
        log("No payment/confirm button detected in probe step")

    if not step("05_payment_confirm_probe", payment_confirm_probe):
        return result

    result["ok"] = True
    return result


def _dismiss_blocking_overlays(page):
    """Best-effort removal/closing of cookie/modals that block clicks."""
    # Try close/accept buttons first
    close_selectors = [
        'button:has-text("Accept")',
        'button:has-text("I agree")',
        'button:has-text("OK")',
        'button:has-text("გასაგებია")',
        'button:has-text("დახურვა")',
        '[aria-label="Close"]',
        '.modal .close',
    ]
    for sel in close_selectors:
        try:
            btn = page.locator(sel).first
            if btn.is_visible(timeout=300):
                btn.click(timeout=1000)
                page.wait_for_timeout(150)
        except Exception:
            pass

    # Hide known overlay/backdrop elements if still present
    for sel in ['.modal-backdrop', '.overlay', '.v-overlay__scrim', '[data-testid="overlay"]']:
        try:
            page.eval_on_selector_all(
                sel,
                "els => els.forEach(el => { el.style.pointerEvents='none'; el.style.display='none'; })",
            )
        except Exception:
            pass


def _safe_click(page, locator, label: str) -> bool:
    """Click with overlay-aware retries."""
    try:
        locator.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass

    for attempt in range(1, 4):
        try:
            locator.click(timeout=2500)
            return True
        except Exception as e:
            msg = str(e).lower()
            if "intercepts pointer events" in msg or "not receiv" in msg or "timeout" in msg:
                log(f"Click blocked for {label} (attempt {attempt}), trying overlay cleanup...")
                _dismiss_blocking_overlays(page)
                try:
                    locator.click(timeout=2500, force=True)
                    return True
                except Exception:
                    pass
            if attempt == 3:
                log(f"Failed to click {label}: {e}")
                return False
            page.wait_for_timeout(250)
    return False


def register_account(args: argparse.Namespace) -> bool:
    """
    Register a business account on domenebi.ge.
    
    Args:
        args: Parsed command line arguments
        
    Returns:
        True if registration successful, False otherwise
    """
    email = args.email
    company = args.company
    business_id = args.business_id
    phone = args.phone
    first_name = args.first_name
    last_name = args.last_name
    password = args.password or f"Domenebi{int(time.time())}!"
    headless = not args.no_headless
    
    log(f"Starting registration for: {email}")
    log(f"Company: {company}")
    log(f"Business ID: {business_id}")
    
    with sync_playwright() as p:
        # Launch browser
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            viewport={'width': 1280, 'height': 720},
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
        )
        
        page = context.new_page()
        network_events = {
            'signupv2': None,
            'signin': None,
            'profile': None,
        }

        def _capture_response(resp):
            try:
                url = resp.url
                if '/v1/accounts/signupv2' in url:
                    network_events['signupv2'] = {'status': resp.status, 'url': url}
                    log(f"API signupv2 status={resp.status}")
                elif '/v1/accounts/signin' in url:
                    network_events['signin'] = {'status': resp.status, 'url': url}
                    log(f"API signin status={resp.status}")
                elif '/v1/accounts/profile' in url:
                    network_events['profile'] = {'status': resp.status, 'url': url}
                    log(f"API profile status={resp.status}")
            except Exception:
                pass

        page.on('response', _capture_response)
        
        try:
            # Navigate to domenebi.ge
            log("Opening domenebi.ge...")
            page.goto(BASE_URL, timeout=60000)
            page.wait_for_load_state('networkidle')
            
            # Take initial screenshot
            screenshot_path = f"/tmp/domenebi-ge_initial_{int(time.time())}.png"
            page.screenshot(path=screenshot_path)
            log(f"Initial screenshot saved: {screenshot_path}")
            
            # Look for login/register button
            log("Looking for login/register button...")
            
            # Try different selectors for the auth button
            auth_selectors = [
                '#header-cart + div',  # user/profile icon next to cart
                'text=შესვლა',
                'text=Login',
                'text=Sign in',
                'text=ავტორიზაცია',
                '[data-testid="auth-button"]',
                'button:has-text("შესვლა")',
                'a:has-text("შესვლა")',
            ]
            
            auth_button = None
            for selector in auth_selectors:
                try:
                    candidate = page.locator(selector).first
                    if candidate.is_visible(timeout=2000):
                        auth_button = candidate
                        log(f"Found auth button with selector: {selector}")
                        break
                except:
                    continue
            
            if auth_button is None:
                log("Could not find auth button, taking screenshot for debugging...")
                page.screenshot(path=f"/tmp/domenebi-ge_no_auth_button_{int(time.time())}.png")
                raise Exception("Auth button not found")
            
            # Click auth button to open modal
            log("Clicking auth button...")
            if not _safe_click(page, auth_button, "auth button"):
                raise Exception("Failed to click auth button")
            page.wait_for_timeout(2000)  # Wait for modal animation
            
            # Look for registration tab/link
            log("Switching to registration tab...")
            reg_selectors = [
                'span.cursor-pointer:has-text("რეგისტრაცია")',
                'text=რეგისტრაცია',
                'text=Registration',
                'text=Sign up',
                'text=Register',
                '[data-testid="register-tab"]',
                'button:has-text("რეგისტრაცია")',
            ]
            
            reg_tab = None
            for selector in reg_selectors:
                try:
                    candidate = page.locator(selector).first
                    if candidate.is_visible(timeout=2000):
                        reg_tab = candidate
                        log(f"Found registration tab with selector: {selector}")
                        break
                except:
                    continue
            
            if reg_tab is not None:
                _safe_click(page, reg_tab, "registration tab")
                page.wait_for_timeout(1000)
            
            # Look for "Legal Entity" option
            log("Selecting 'Legal Entity' account type...")
            legal_entity_selectors = [
                'text=იურიდიული პირი',  # Georgian "Legal Entity"
                'text=Legal Entity',
                'text=Business',
                'text=Company',
                'input[value="legal"]',
                'input[value="company"]',
                '[data-testid="legal-entity"]',
            ]
            
            for selector in legal_entity_selectors:
                try:
                    legal_option = page.locator(selector).first
                    if legal_option.is_visible(timeout=2000):
                        log(f"Found legal entity option: {selector}")
                        _safe_click(page, legal_option, "legal entity option")
                        break
                except:
                    continue
            
            # Fill in registration form
            log("Filling registration form...")
            
            filled_fields = []

            def _force_fill_field(field, selector, value):
                # robust fill: clear + explicit programmatic set to avoid browser autofill side effects
                field.click(timeout=1000)
                field.press('Control+A')
                field.press('Backspace')
                field.fill('')
                field.fill(value)
                # dispatch event through JS too for any framework-bound controls
                page.evaluate("([selector,val]) => { const el=document.querySelector(selector); if (!el) return; el.value = val; el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true })); }", [selector, value])

            def try_fill(field_name, value, selectors):
                for sel in selectors:
                    try:
                        field = page.locator(sel).first
                        if field.is_visible(timeout=800) and field.is_enabled():
                            _force_fill_field(field, sel, value)
                            log(f"Filled field: {field_name} via {sel}")
                            filled_fields.append(field_name)
                            page.wait_for_timeout(150)
                            return True
                    except:
                        continue
                return False

            # Known live selectors from domenebi.ge modal
            try_fill('email', email, [
                'input#username',
                'input[placeholder="Email"]',
                'input[type="email"]',
            ])

            try_fill('password', password, [
                'input#password',
                'input[type="password"]:not(#repeat-password)',
            ])

            try_fill('repeat-password', password, [
                'input#repeat-password',
            ])

            # Hard validation: ensure password fields are identical before submit
            try:
                pw_field = page.locator('input#password').first
                rp_field = page.locator('input#repeat-password').first
                if pw_field.is_visible(timeout=500) and rp_field.is_visible(timeout=500):
                    pw_val = pw_field.input_value()
                    rp_val = rp_field.input_value()
                    if pw_val != rp_val:
                        log(f"Password mismatch detected before submit (len {len(pw_val)} vs {len(rp_val)}), refilling...")
                        pw_field.fill(password)
                        page.wait_for_timeout(100)
                        rp_field.fill(password)
                        page.wait_for_timeout(100)
                        pw_val2 = pw_field.input_value()
                        rp_val2 = rp_field.input_value()
                        log(f"Password recheck: len {len(pw_val2)} vs {len(rp_val2)}, equal={pw_val2 == rp_val2}")
            except Exception as e:
                log(f"Password pre-submit validation skipped: {e}")

            # Optional fields (if legal-entity form appears)
            try_fill('company', company, [
                'input[name*="company" i]',
                'input[id*="company" i]',
                'input[placeholder*="კომპ" i]',
            ])
            try_fill('business-id', business_id, [
                'input[name*="business" i]',
                'input[name*="ident" i]',
                'input[id*="business" i]',
                'input[placeholder*="საიდენტ" i]',
            ])
            try_fill('phone', phone, [
                'input[type="tel"]',
                'input[name*="phone" i]',
                'input[id*="phone" i]',
                'input[placeholder*="ტელ" i]',
            ])
            try_fill('first-name', first_name, [
                'input[name*="first" i]',
                'input[id*="first" i]',
                'input[placeholder*="სახელი" i]',
            ])
            try_fill('last-name', last_name, [
                'input[name*="last" i]',
                'input[id*="last" i]',
                'input[placeholder*="გვარი" i]',
            ])

            log(f"Filled {len(filled_fields)} fields: {', '.join(filled_fields)}")
            
            # Look for submit button
            log("Looking for submit button...")
            submit_selectors = [
                'button[type="submit"]',
                'input[type="submit"]',
                'button:has-text("რეგისტრაცია")',
                'button:has-text("Register")',
                'button:has-text("Sign up")',
                'button:has-text("შექმნა")',
                '[data-testid="submit"]',
                '.submit-btn',
            ]
            
            submit_button = None
            for selector in submit_selectors:
                try:
                    candidate = page.locator(selector).first
                    if candidate.is_visible(timeout=2000) and candidate.is_enabled():
                        submit_button = candidate
                        log(f"Found submit button: {selector}")
                        break
                except:
                    continue
            
            if submit_button is None:
                log("Could not find submit button")
                page.screenshot(path=f"/tmp/domenebi-ge_no_submit_{int(time.time())}.png")
                raise Exception("Submit button not found")
            
            # Take screenshot before submitting
            page.screenshot(path=f"/tmp/domenebi-ge_before_submit_{int(time.time())}.png")
            
            # Click submit
            if not args.dry_run:
                log("Submitting registration form...")
                if not _safe_click(page, submit_button, "submit button"):
                    raise Exception("Failed to click submit button")
                
                # Wait for response
                page.wait_for_timeout(3000)

                # Handle SMS verification only after submit (actual trigger point)
                if args.wait_for_sms:
                    # Detect real SMS code step via code input fields only
                    sms_selectors = [
                        'input[placeholder*="code" i]',
                        'input[name*="code" i]',
                        'input[id*="code" i]',
                        'input[placeholder*="კოდ" i]',
                        'input[name*="კოდ" i]',
                        'input[id*="კოდ" i]',
                    ]

                    sms_required = False
                    for selector in sms_selectors:
                        try:
                            if page.locator(selector).first.is_visible(timeout=2500):
                                sms_required = True
                                break
                        except:
                            continue

                    if sms_required:
                        log("SMS verification appears to be required")
                        sms_code = wait_for_sms_code()

                        for selector in ['input[name*="code"]', 'input[placeholder*="code"]', 'input[type="text"]', 'input#code']:
                            try:
                                code_field = page.locator(selector).first
                                if code_field.is_visible(timeout=1000):
                                    code_field.fill(sms_code)
                                    log("Filled SMS code")
                                    break
                            except:
                                continue
                    else:
                        log("--wait-for-sms requested, but no SMS input visible after submit; trying profile phone verification flow")
                        try:
                            # Best-effort: open profile/settings and set phone to trigger SMS verification
                            settings_selectors = [
                                'a:has-text("ანგარიშის პარამეტრები")',
                                'text=ანგარიშის პარამეტრები',
                                'a[href*="profile"]',
                                'a[href*="settings"]',
                            ]
                            for s in settings_selectors:
                                try:
                                    el = page.locator(s).first
                                    if el.is_visible(timeout=1200):
                                        _safe_click(page, el, "profile/settings")
                                        page.wait_for_timeout(1200)
                                        break
                                except Exception:
                                    continue

                            phone_selectors = [
                                'input[placeholder*="+995" i]',
                                'input[name*="mobile" i]',
                                'input[id*="mobile" i]',
                                'input[name*="phone" i]',
                                'input[id*="phone" i]',
                                'input[type="tel"]',
                            ]
                            phone_filled = False
                            for s in phone_selectors:
                                try:
                                    f = page.locator(s).first
                                    if f.is_visible(timeout=1000) and f.is_enabled():
                                        f.fill(phone)
                                        log(f"Filled profile phone via {s}")
                                        phone_filled = True
                                        break
                                except Exception:
                                    continue

                            if phone_filled:
                                trigger_selectors = [
                                    'button:has-text("SMS")',
                                    'button:has-text("კოდის გაგზავნა")',
                                    'button:has-text("დადასტურება")',
                                    'button:has-text("Verify")',
                                    'button:has-text("Save")',
                                ]
                                for s in trigger_selectors:
                                    try:
                                        b = page.locator(s).first
                                        if b.is_visible(timeout=900) and b.is_enabled():
                                            _safe_click(page, b, "phone verify trigger")
                                            page.wait_for_timeout(1800)
                                            break
                                    except Exception:
                                        continue

                                for selector in sms_selectors:
                                    try:
                                        if page.locator(selector).first.is_visible(timeout=1200):
                                            sms_required = True
                                            break
                                    except Exception:
                                        continue

                            if sms_required:
                                log("SMS code input became visible in profile flow")
                                sms_code = wait_for_sms_code()
                                for selector in ['input[name*="code"]', 'input[placeholder*="code"]', 'input[type="text"]', 'input#code']:
                                    try:
                                        code_field = page.locator(selector).first
                                        if code_field.is_visible(timeout=1000):
                                            code_field.fill(sms_code)
                                            log("Filled SMS code")
                                            break
                                    except Exception:
                                        continue
                            else:
                                log("Profile verification flow did not expose SMS code input")
                        except Exception as e:
                            log(f"Profile phone verification flow failed: {e}")

                # Check for success indicators
                success_selectors = [
                    'text=წარმატება',  # Georgian "Success"
                    'text=Success',
                    'text=Welcome',
                    'text=Dashboard',
                    'text=My Domains',
                    'text=ჩემი დომენები',
                ]

                ui_success = False
                for selector in success_selectors:
                    try:
                        if page.locator(selector).first.is_visible(timeout=3000):
                            log(f"Success indicator found: {selector}")
                            ui_success = True
                            break
                    except:
                        continue

                api_success = False
                if network_events['signupv2'] and network_events['signupv2'].get('status') == 200:
                    api_success = True
                if network_events['signin'] and network_events['signin'].get('status') == 200:
                    api_success = True

                success = ui_success or api_success or ('/profile/' in page.url)
                log(f"Success evaluation: ui={ui_success} api={api_success} url={page.url}")
                
                if not success:
                    # Check for error messages
                    error_selectors = [
                        'text=შეცდომა',  # Georgian "Error"
                        'text=Error',
                        'text=invalid',
                        'text=already exists',
                        'text=taken',
                        '.error',
                        '[role="alert"]',
                    ]
                    
                    errors = []
                    for selector in error_selectors:
                        try:
                            error_elem = page.locator(selector).first
                            if error_elem.is_visible(timeout=1000):
                                error_text = error_elem.text_content()
                                errors.append(error_text)
                        except:
                            continue
                    
                    if errors:
                        log(f"Errors found: {'; '.join(errors)}")
                
                # Take final screenshot
                final_screenshot = f"/tmp/domenebi-ge_final_{int(time.time())}.png"
                page.screenshot(path=final_screenshot)
                log(f"Final screenshot saved: {final_screenshot}")
                
                if success:
                    # Save credentials
                    creds_file = save_credentials(
                        email, password, company, business_id, phone,
                        first_name, last_name, args.output_dir
                    )
                    log(f"Registration appears successful!")
                    log(f"Credentials saved to: {creds_file}")

                    # Optional: run post-signup domain registration flow in same session
                    if args.domain:
                        artifact_dir = _make_artifact_dir(args.artifact_dir)
                        log(f"Starting post-login domain flow for: {args.domain}")
                        flow_result = automate_domain_purchase(
                            page=page,
                            domain=args.domain,
                            artifact_dir=artifact_dir,
                            dry_run=args.domain_dry_run,
                        )
                        summary_file = artifact_dir / "domain-flow-summary.json"
                        summary_file.write_text(json.dumps(flow_result, indent=2, ensure_ascii=False), encoding='utf-8')
                        log(f"Domain flow summary: {summary_file}")
                        if not flow_result.get("ok"):
                            log(f"Domain flow failed: {flow_result.get('failure')}")
                            return False

                    return True
                else:
                    log("Registration status unclear - please check screenshot")
                    return False
            else:
                log("Dry run - form filled but not submitted")
                page.screenshot(path=f"/tmp/domenebi-ge_dry_run_{int(time.time())}.png")
                return True
            
        except PlaywrightTimeout as e:
            log(f"Timeout error: {e}")
            page.screenshot(path=f"/tmp/domenebi-ge_timeout_{int(time.time())}.png")
            return False
        except Exception as e:
            log(f"Error during registration: {e}")
            try:
                page.screenshot(path=f"/tmp/domenebi-ge_error_{int(time.time())}.png")
            except:
                pass
            return False
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(
        description='Automate business account registration on domenebi.ge',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Examples:
  %(prog)s --email "user@example.com" --company "My Company" --business-id "123456789" --phone "599123456" --first-name "John" --last-name "Doe"
  %(prog)s --email "user@example.com" --company "My Company" --business-id "123456789" --phone "599123456" --first-name "John" --last-name "Doe" --no-headless
  %(prog)s --email "user@example.com" --company "My Company" --business-id "123456789" --phone "599123456" --first-name "John" --last-name "Doe" --dry-run
        '''
    )
    
    parser.add_argument('--email', required=True, help='Email address for the account')
    parser.add_argument('--company', required=True, help='Company name (as registered)')
    parser.add_argument('--business-id', required=True, help='Georgian business identification number (საიდენტიფიკაციო კოდი)')
    parser.add_argument('--phone', required=True, help='Georgian mobile number (9 digits, starting with 5)')
    parser.add_argument('--first-name', default='', help='First name')
    parser.add_argument('--last-name', default='', help='Last name')
    parser.add_argument('--password', help='Password (auto-generated if not provided)')
    parser.add_argument('--output-dir', help='Directory to save credentials (default: ~/clawd/memory)')
    parser.add_argument('--no-headless', action='store_true', help='Show browser window (non-headless mode)')
    parser.add_argument('--dry-run', action='store_true', help='Fill form but do not submit')
    parser.add_argument('--wait-for-sms', action='store_true', help='Wait for SMS verification code input')
    parser.add_argument('--domain', help='Optional domain keyword to run post-login purchase flow (e.g. mybrand2026)')
    parser.add_argument('--domain-dry-run', action='store_true', help='Run domain flow without clicking payment/confirm actions')
    parser.add_argument('--artifact-dir', help='Directory for domain flow proof artifacts (default: ~/clawd/memory/domenebi-ge-artifacts)')
    
    args = parser.parse_args()
    
    # Validate phone number format
    phone = args.phone.replace(' ', '').replace('-', '')
    if not phone.startswith('5') or len(phone) != 9 or not phone.isdigit():
        print(f"Warning: Phone number '{args.phone}' doesn't match Georgian mobile format (5XX XXX XXX)")
        response = input("Continue anyway? (y/n): ")
        if response.lower() != 'y':
            sys.exit(1)
    
    # Run registration
    success = register_account(args)
    
    if success:
        print("\n" + "="*60)
        print("REGISTRATION COMPLETE")
        print("="*60)
        sys.exit(0)
    else:
        print("\n" + "="*60)
        print("REGISTRATION FAILED OR INCOMPLETE")
        print("="*60)
        print("Check screenshots in /tmp/ for debugging")
        sys.exit(1)


if __name__ == '__main__':
    main()
