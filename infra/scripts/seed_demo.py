"""Seed a local development stack with a demo clinic, one account per role, and synthetic patients.

    python infra/scripts/seed_demo.py                       # API on http://127.0.0.1:8010, Mailpit on :8035
    python infra/scripts/seed_demo.py --super-admin         # also a platform super admin (runs the CLI in apps/api)

Standard library only. Goes through the public API (register, verify, invite, accept) so every account is made the
same way a real one is, with audit entries. Idempotent: accounts and patients that already exist are left alone.
Refuses anything other than a local address: demo accounts with a shared password must never reach a real system.
All names, numbers and addresses are synthetic; emails use the reserved example.com domain.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

# The API asks for 12 characters at least. DEMO_PASSWORD overrides it, for example for the public demo
# (clinic.wamigo.cloud, seeded through an SSH tunnel; its shared logins are listed in the README on purpose).
PASSWORD = os.environ.get("DEMO_PASSWORD") or "demo12345678"
CLINIC = "Demo Clinic (synthetic)"
ADMIN = {"email": "admin@example.com", "full_name": "Dr Asha Rao"}
STAFF = [
    {"email": "doctor@example.com", "full_name": "Dr Vikram Shetty", "roles": ["doctor"], "dept": "General Medicine", "registration_number": "DEMO-KMC-0002"},
    {"email": "paeds@example.com", "full_name": "Dr Nisha Kamath", "roles": ["doctor"], "dept": "Paediatrics", "registration_number": "DEMO-KMC-0003"},
    {"email": "nurse@example.com", "full_name": "Rekha Pai", "roles": ["nurse"], "dept": "General Medicine"},
    {"email": "reception@example.com", "full_name": "Suresh Gowda", "roles": ["receptionist"], "dept": None},
]  # fmt: skip
DEPARTMENTS = [("General Medicine", "GM"), ("Paediatrics", "PAED")]
SUPER_ADMIN = {"email": "platform@example.com", "name": "Demo Platform Operator"}
PATIENTS = [
    {"given_name": "Meenakshi", "family_name": "Demo", "date_of_birth": "1968-04-15", "gender": "female", "preferred_language": "kn",
     "phone": "+91 90000 00001", "allergies": [("Penicillin", "Rash")]},
    {"given_name": "Ramesh", "family_name": "Sample", "date_of_birth": "1957-11-02", "gender": "male", "preferred_language": "kn",
     "phone": "+91 90000 00002", "allergies": []},
    {"given_name": "Priya", "family_name": "Testcase", "date_of_birth": "1991-07-21", "gender": "female", "preferred_language": "hi",
     "phone": "+91 90000 00003", "allergies": [("Sulfonamides", "Hives")]},
    {"given_name": "Arav", "family_name": "Example", "date_of_birth": "2018-02-09", "gender": "male", "preferred_language": "en",
     "phone": "+91 90000 00004", "allergies": []},
    {"given_name": "Fatima", "family_name": "Placeholder", "date_of_birth": "1983-09-30", "gender": "female", "preferred_language": "hi",
     "phone": "+91 90000 00005", "allergies": []},
]  # fmt: skip

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class Api:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.token: str | None = None

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.base}/api/v1{path}", data=data, method=method)  # noqa: S310 (local only)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        for attempt in range(8):
            try:
                with urllib.request.urlopen(req, timeout=30) as res:  # noqa: S310
                    raw = res.read()
                    return res.status, json.loads(raw) if raw else None
            except urllib.error.HTTPError as err:
                raw = err.read()
                if err.code == 429 and attempt < 7:  # rate limited: wait as asked, then retry
                    wait = int(err.headers.get("Retry-After") or 15)
                    print(f"         rate limited, waiting {wait}s")
                    time.sleep(min(wait, 120))
                    continue
                try:
                    return err.code, json.loads(raw) if raw else None
                except ValueError:
                    return err.code, None
        return 429, None


def _local(url: str) -> None:
    host = urllib.parse.urlparse(url).hostname or ""
    if host not in LOCAL_HOSTS:
        sys.exit(f"Refusing {url}: the demo seed runs against a local stack only.")


def mail_token(mailpit: str, to: str, path: str, after: float) -> str:
    """The newest token link of the given kind (/verify-email or /accept-invite) sent to `to` after `after`."""
    for _ in range(40):
        q = urllib.parse.urlencode({"query": f'to:"{to}"'})
        with urllib.request.urlopen(f"{mailpit}/api/v1/search?{q}", timeout=10) as res:  # noqa: S310
            messages = json.loads(res.read())["messages"]
        for msg in messages:  # newest first
            created = time.mktime(time.strptime(msg["Created"][:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
            if created + 2 < after:
                continue
            with urllib.request.urlopen(f"{mailpit}/api/v1/message/{msg['ID']}", timeout=10) as res:  # noqa: S310
                text = json.loads(res.read())["Text"]
            match = re.search(re.escape(path) + r"\?token=([A-Za-z0-9_-]+)", text)
            if match:
                return match.group(1)
        time.sleep(0.5)
    sys.exit(f"No {path} email for {to} in Mailpit.")


def sign_in(api: Api, email: str) -> bool:
    status, body = api.call("POST", "/auth/login", {"email": email, "password": PASSWORD})
    if status == 200 and body and "access_token" in body:
        api.token = body["access_token"]
        return True
    if status == 200:
        sys.exit(f"{email} asks for MFA; sign in by hand or reset the demo database.")
    return False


def seed(api_url: str, mailpit: str, super_admin: bool) -> None:
    api = Api(api_url)
    status, health = api.call("GET", "/health/ready")
    if status != 200:
        sys.exit(f"API not ready at {api_url}: {health}")

    # 1. The clinic and its administrator (who is also a doctor)
    if sign_in(api, ADMIN["email"]):
        print(f"exists   {ADMIN['email']}")
    else:
        started = time.time()
        status, body = api.call("POST", "/auth/register", {**ADMIN, "password": PASSWORD, "organization_name": CLINIC,
                                                           "registration_number": "DEMO-KMC-0001", "specialization": "General Medicine"})  # fmt: skip
        if status != 202:
            sys.exit(f"Register failed ({status}): {body}")
        token = mail_token(mailpit, ADMIN["email"], "/verify-email", started)
        status, body = api.call("POST", "/auth/verify-email", {"token": token})
        if status != 200 or not sign_in(api, ADMIN["email"]):
            sys.exit(f"Verify or sign-in failed for {ADMIN['email']} ({status}): {body}")
        print(f"created  {ADMIN['email']}  (clinic admin + doctor)")

    # 2. Departments
    _, existing = api.call("GET", "/departments")
    items = existing if isinstance(existing, list) else (existing or {}).get("items", [])
    depts = {d["name"]: d["id"] for d in items}
    for name, code in DEPARTMENTS:
        if name not in depts:
            status, body = api.call("POST", "/departments", {"name": name, "code": code})
            if status not in (200, 201):
                sys.exit(f"Department {name} failed ({status}): {body}")
            depts[name] = body["id"]

    # 3. Staff: invite, then accept the invitation from Mailpit
    _, users = api.call("GET", "/users?limit=200")
    listed = users if isinstance(users, list) else (users or {}).get("items", [])
    known = {u["email"]: u for u in listed}
    for person in STAFF:
        if person["email"] in known and known[person["email"]].get("status") == "active":
            print(f"exists   {person['email']}")
            continue
        started = time.time()
        if person["email"] not in known:
            invite = {"email": person["email"], "full_name": person["full_name"], "roles": person["roles"],
                      "department_id": depts.get(person["dept"]) if person["dept"] else None,
                      "registration_number": person.get("registration_number")}  # fmt: skip
            status, body = api.call("POST", "/users", invite)
            if status not in (200, 201, 202):
                sys.exit(f"Invite failed for {person['email']} ({status}): {body}")
        token = mail_token(mailpit, person["email"], "/accept-invite", started - 3600)
        status, body = Api(api_url).call("POST", "/auth/accept-invite", {"token": token, "password": PASSWORD})
        if status not in (200, 201, 204):
            sys.exit(f"Accept invite failed for {person['email']} ({status}): {body}")
        print(f"created  {person['email']}  ({', '.join(person['roles'])})")

    # 4. Synthetic patients. The API's duplicate check answers 409 for one already registered: leave it alone.
    for p in PATIENTS:
        body_in = {k: v for k, v in p.items() if k != "allergies"}
        status, body = api.call("POST", "/patients", body_in)
        if status == 409 and (body or {}).get("code") == "possible_duplicate":
            name = f"{p['given_name']} {p['family_name']}"
            same = [c for c in body["extra"]["candidates"] if c["full_name"] == name and c["date_of_birth"] == p["date_of_birth"]]
            if same:
                print(f"exists   patient {name}")
                continue
        if status not in (200, 201):
            sys.exit(f"Patient {p['given_name']} failed ({status}): {body}")
        for substance, reaction in p["allergies"]:
            api.call("POST", f"/patients/{body['id']}/allergies",
                     {"substance_text": substance, "reaction": reaction, "source": "patient_reported"})  # fmt: skip
        print(f"created  patient {p['given_name']} {p['family_name']}")

    # 5. Optional platform super admin (no clinic), made by the CLI, which emails an invitation
    if super_admin:
        started = time.time()
        api_dir = Path(__file__).resolve().parents[2] / "apps" / "api"
        result = subprocess.run(  # noqa: S603
            ["uv", "run", "python", "-m", "app.cli.create_super_admin", "--email", SUPER_ADMIN["email"], "--name", SUPER_ADMIN["name"]],
            cwd=api_dir, capture_output=True, text=True, check=False,
        )  # fmt: skip
        if result.returncode == 0:
            token = mail_token(mailpit, SUPER_ADMIN["email"], "/accept-invite", started)
            status, body = Api(api_url).call("POST", "/auth/accept-invite", {"token": token, "password": PASSWORD})
            if status not in (200, 201, 204):
                sys.exit(f"Accept invite failed for {SUPER_ADMIN['email']} ({status}): {body}")
            print(f"created  {SUPER_ADMIN['email']}  (platform super admin)")
        elif "already exists" in (result.stdout + result.stderr):
            if sign_in(Api(api_url), SUPER_ADMIN["email"]):
                print(f"exists   {SUPER_ADMIN['email']}")
            else:  # invited on an earlier run but never accepted: finish it
                token = mail_token(mailpit, SUPER_ADMIN["email"], "/accept-invite", 0)
                status, body = Api(api_url).call("POST", "/auth/accept-invite", {"token": token, "password": PASSWORD})
                if status not in (200, 201, 204):
                    sys.exit(f"Accept invite failed for {SUPER_ADMIN['email']} ({status}): {body}")
                print(f"created  {SUPER_ADMIN['email']}  (platform super admin)")
        else:
            sys.exit(f"Super admin CLI failed: {result.stderr.strip()[-500:]}")

    print(f"\nPassword for every demo account: {PASSWORD}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--api", default="http://127.0.0.1:8010")
    parser.add_argument("--mailpit", default="http://127.0.0.1:8035")
    parser.add_argument("--super-admin", action="store_true", help="also create a platform super admin")
    args = parser.parse_args()
    _local(args.api)
    _local(args.mailpit)
    seed(args.api, args.mailpit.rstrip("/"), args.super_admin)


if __name__ == "__main__":
    main()
