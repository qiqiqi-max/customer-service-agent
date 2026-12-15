"""Initialize or recover an environment-defined staff login on the server."""

import argparse
import getpass
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    parser.add_argument("--local", action="store_true", help="Load .env.local from this checkout")
    args = parser.parse_args()
    if args.local:
        path = Path(__file__).resolve().parents[2] / ".env.local"
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ[key.strip()] = value.strip()
    from backend.database import write_transaction
    from backend.staff_access import parse_staff_access
    from backend.staff_login import password_hash, set_password

    staff = parse_staff_access(os.getenv("STAFF_ACCESS_JSON", "")) or {}
    identity = next((digest for digest, person in staff.items() if person.id == args.username), None)
    if identity is None:
        raise SystemExit("Unknown environment staff account. Check STAFF_ACCESS_JSON.")
    password = getpass.getpass("New password (12+ characters): ")
    if len(password.strip()) < 12 or len(password) > 256 or password != getpass.getpass("Repeat password: "):
        raise SystemExit("Invalid or mismatched password.")
    with write_transaction() as conn:
        set_password(conn, args.username, identity.hex(), password_hash(password), temporary=False)
    print("Password updated. Previous sessions revoked.")


if __name__ == "__main__":
    main()
