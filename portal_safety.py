"""Verification and private-output helpers for the registrar commands."""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit

BASE_URL = "https://domenebi.ge"


class RegistrarParser(argparse.ArgumentParser):
    def error(self, message):
        if message.startswith("unrecognized arguments"):
            message = "unrecognized arguments; consult --help"
        super().error(message)


class BoundaryError(RuntimeError):
    """A message safe to show without provider data."""


def domain_name(value):
    name = value.strip().lower().removesuffix(".")
    try:
        name = name.encode("idna").decode("ascii")
    except UnicodeError:
        raise BoundaryError("invalid domain") from None
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if len(name) > 253 or not re.fullmatch(fr"{label}(?:\.{label})+", name):
        raise BoundaryError("invalid domain")
    return name


def require_origin(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in ("domenebi.ge", "domenebi.ge:443"):
        raise BoundaryError("unexpected registrar destination")


def one(locator, description):
    if locator.count() != 1 or not locator.is_visible():
        raise BoundaryError(f"could not verify one visible {description}")
    return locator


ACCOUNT_MARKER = ('header [data-account-email], [data-testid="account-email"], '
                  'header [aria-label="Account email"]')


def account_email(value):
    if not isinstance(value, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+", value):
        raise BoundaryError("valid account email is required")
    return value


def account(page, email):
    require_origin(page.url)
    node = one(page.locator(ACCOUNT_MARKER), "account identity")
    current = node.get_attribute("data-account-email") or node.inner_text()
    if account_email(current.strip()).casefold() != account_email(email).casefold():
        raise BoundaryError("account identity mismatch")


def read_secret(label, stdin=False):
    if stdin and sys.stdin.isatty():
        raise BoundaryError("pipe credentials from a protected source or use the hidden prompt")
    if not stdin and not sys.stdin.isatty():
        raise BoundaryError("use the secret stdin option when running noninteractively")
    value = sys.stdin.readline().rstrip("\r\n") if stdin else getpass.getpass(label + ": ")
    if not value:
        raise BoundaryError("empty credential")
    return value


def diagnostics(directory, status, verified=(), pending=None):
    if directory is None:
        return
    parent = Path(directory)
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    run = Path(tempfile.mkdtemp(prefix="registrar-", dir=parent))
    fd = os.open(run / "result.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump({"status": status, "verified_indices": list(verified),
                   "pending_index": pending}, stream)
    print(f"Diagnostic summary: {run / 'result.json'}", file=sys.stderr)
