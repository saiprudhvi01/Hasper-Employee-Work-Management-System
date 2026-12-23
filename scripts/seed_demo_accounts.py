"""Optional CLI helper to add 5 demo Manager + 5 demo Employee accounts to your live Render app.

Prompts securely for your Admin credentials and temporary demo password (no hardcoded secrets).
Usage:
    python scripts/seed_demo_accounts.py
"""

from __future__ import annotations

import getpass
import json
import urllib.error
import urllib.request

DEFAULT_URL = "https://hasper-employee-work-management-system.onrender.com"


def _post_json(url: str, body: dict, token: str = "") -> dict:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise SystemExit(f"Request failed ({exc.code}): {detail}")


def main() -> None:
    base = (input(f"App URL [{DEFAULT_URL}]: ").strip() or DEFAULT_URL).rstrip("/")
    admin_user = input("Admin username: ").strip()
    admin_pass = getpass.getpass("Admin password: ")
    demo_pass = getpass.getpass("Temporary password for all 10 demo accounts (min 8 chars): ")
    if len(demo_pass) < 8:
        raise SystemExit("Demo password must be at least 8 characters.")
    inc_tasks = (input("Also add 10 sample tasks? [Y/n]: ").strip().lower() or "y") != "n"

    print("\nLogging in as Admin...")
    auth = _post_json(f"{base}/api/auth/login", {"username": admin_user, "password": admin_pass})
    token = auth["access_token"]

    print("Seeding 5 manager + 5 employee demo accounts into Google Drive Excel...")
    res = _post_json(
        f"{base}/api/admin/seed-demo",
        {"demo_password": demo_pass, "include_sample_tasks": inc_tasks},
        token=token,
    )
    print(
        f"\nDONE! Added {res['added_employees']} employees, {res['added_users']} login accounts, "
        f"and {res['added_tasks']} sample tasks."
    )
    if res.get("skipped_usernames"):
        print("Skipped existing usernames:", ", ".join(res["skipped_usernames"]))
    print("\nAccounts created:")
    for a in res.get("accounts", []):
        print(f"  - {a['username']:10s} | {a['role']:8s} | {a['name']:18s} | {a['department']}")


if __name__ == "__main__":
    main()
