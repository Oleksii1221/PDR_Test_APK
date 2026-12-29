"""Manage manual access to practice exams without a public admin endpoint."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys

from .accounts import create_user, initialize_accounts, list_users, reset_password, set_access


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path(os.environ.get("PDR_DATABASE_PATH", "data/exams.sqlite3")))
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create", help="Create a login and print a generated password")
    create.add_argument("username")
    create.add_argument("--days", type=int, default=0)
    grant = subparsers.add_parser("grant", help="Set access duration from now")
    grant.add_argument("username")
    grant.add_argument("--days", type=int, required=True)
    revoke = subparsers.add_parser("revoke", help="End access immediately")
    revoke.add_argument("username")
    reset = subparsers.add_parser("reset-password", help="Replace password and end existing sessions")
    reset.add_argument("username")
    subparsers.add_parser("list", help="List logins and expiry times")
    args = parser.parse_args(argv)
    try:
        initialize_accounts(args.database)
        if args.command == "create":
            password = create_user(args.database, args.username, args.days)
            print(f"Login: {args.username.strip().lower()}\nPassword: {password}")
        elif args.command == "grant":
            until = set_access(args.database, args.username, args.days)
            print(f"Access until: {datetime.fromtimestamp(until, timezone.utc).isoformat()}")
        elif args.command == "revoke":
            set_access(args.database, args.username, 0)
            print("Access revoked")
        elif args.command == "reset-password":
            print(f"New password: {reset_password(args.database, args.username)}")
        else:
            for user in list_users(args.database):
                until = user["access_until"]
                expiry = datetime.fromtimestamp(until, timezone.utc).isoformat() if until else "no access"
                print(f"{user['username']}\t{expiry}")
    except (ValueError, sqlite3.Error) as error:
        print(f"Account update failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
