"""Verify the email sending domain's DNS (SPF, DMARC, optional DKIM).

Uses DNS-over-HTTPS (dns.google), so it works from any machine without a
local resolver or extra dependencies. Read-only and safe to run in CI or on
the production host.

Usage (from services/api, venv active):
    python scripts/check_email_dns.py
    python scripts/check_email_dns.py sayvors.com
    python scripts/check_email_dns.py --dkim-selector resend

Exit code 1 when SPF or DMARC is missing (DKIM is reported as a warning
unless a selector is supplied).
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DOH_URL = "https://dns.google/resolve"


async def _txt(client: httpx.AsyncClient, name: str) -> list[str]:
    resp = await client.get(DOH_URL, params={"name": name, "type": "TXT"})
    resp.raise_for_status()
    answers = resp.json().get("Answer") or []
    # DoH returns quoted, possibly chunked strings ("v=spf1 ..." "more").
    return [
        "".join(part.strip('"') for part in str(a.get("data", "")).split('" "'))
        for a in answers
    ]


def _domain_from_from_address(from_address: str) -> str:
    return (from_address or "").rsplit("@", 1)[-1].strip().strip(">").lower()


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", nargs="?", default="", help="domain to check")
    parser.add_argument(
        "--dkim-selector",
        default="",
        help="DKIM selector to query (e.g. 'resend'); skipped when empty",
    )
    args = parser.parse_args()

    domain = args.domain
    if not domain:
        from app.config import settings  # noqa: E402

        domain = _domain_from_from_address(settings.RESEND_FROM) or "sayvors.com"

    failures: list[str] = []
    warnings: list[str] = []
    async with httpx.AsyncClient(timeout=10.0) as client:
        root = await _txt(client, domain)
        dmarc = await _txt(client, f"_dmarc.{domain}")
        dkim: list[str] = (
            await _txt(client, f"{args.dkim_selector}._domainkey.{domain}")
            if args.dkim_selector
            else []
        )

    spf = next((r for r in root if r.lower().startswith("v=spf1")), "")
    dmarc_record = next((r for r in dmarc if r.lower().startswith("v=dmarc1")), "")

    print(json.dumps({
        "domain": domain,
        "spf": spf or None,
        "dmarc": dmarc_record or None,
        "dkim_selector": args.dkim_selector or None,
        "dkim": dkim or None,
    }, indent=2))

    if not spf:
        failures.append(f"missing SPF TXT record on {domain}")
    if not dmarc_record:
        failures.append(f"missing DMARC TXT record on _dmarc.{domain}")
    elif "p=none" in dmarc_record.replace(" ", "").lower():
        warnings.append("DMARC policy is p=none (monitor only; no rejection)")
    if args.dkim_selector and not dkim:
        warnings.append(
            f"no DKIM key at {args.dkim_selector}._domainkey.{domain} "
            "(confirm the selector in the Resend dashboard)"
        )

    for warning in warnings:
        print(f"WARN: {warning}")
    for failure in failures:
        print(f"FAIL: {failure}")
    if not failures:
        print("OK: SPF and DMARC records are present")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
