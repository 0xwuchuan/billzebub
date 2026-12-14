"""Mint personal tokens into private files; never send credentials to the terminal."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from billzebub.api_tokens import ApiTokenManager, allowed_owner, parse_scopes
from billzebub.config import Settings
from billzebub.persistence.database import Database


def _write_token(path: Path, plaintext: str, *, force: bool) -> None:
    if not path.parent.is_dir():
        raise ValueError("output directory must already exist")
    temporary: Path | None = None
    if force:
        descriptor, name = tempfile.mkstemp(prefix=".api-token-", dir=path.parent)
        temporary = Path(name)
    else:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(plaintext + "\n")
            output.flush()
            os.fsync(output.fileno())
        if temporary is not None:
            os.replace(temporary, path)
    except BaseException:
        (temporary if temporary is not None else path).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--user", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--scopes", required=True)
    create.add_argument(
        "--out",
        type=Path,
        required=True,
        help="token file, or - to write the raw token to stdout (refused on a terminal)",
    )
    create.add_argument("--expires-days", type=int)
    create.add_argument("--force", action="store_true")
    listing = commands.add_parser("list")
    listing.add_argument("--all", action="store_true")
    revoke = commands.add_parser("revoke")
    revoke.add_argument("token_id", type=UUID)
    args = parser.parse_args(argv)
    database: Database | None = None
    try:
        settings = Settings()
        if args.command == "create":
            owner = args.user.strip().casefold()
            if not allowed_owner(owner, settings):
                raise ValueError("user must be an allowed owner")
            scopes = parse_scopes(args.scopes)
            if args.expires_days is not None and args.expires_days <= 0:
                raise ValueError("expiry days must be positive")
            to_stdout = str(args.out) == "-"
            if to_stdout:
                # Refuse before minting so no credential is ever created for a terminal.
                if sys.stdout.isatty():
                    print(
                        "--out - requires stdout to be a pipe or file, not a terminal.",
                        file=sys.stderr,
                    )
                    return 2
            elif not args.out.parent.is_dir():
                raise ValueError("output directory must already exist")
            expires = (
                None
                if args.expires_days is None
                else datetime.now(UTC) + timedelta(days=args.expires_days)
            )
            database = Database(settings)
            manager = ApiTokenManager(database)
            issued = manager.create(owner, args.name, scopes, expires)
            if to_stdout:
                try:
                    sys.stdout.write(issued.plaintext + "\n")
                    sys.stdout.flush()
                except BaseException:
                    manager.revoke(issued.id)
                    raise
                print(
                    json.dumps(
                        {
                            "id": str(issued.id),
                            "prefix": issued.prefix,
                            "name": issued.name,
                            "owner": issued.owner_login,
                            "scopes": sorted(issued.scopes),
                            "expires_at": issued.expires_at,
                            "out": "-",
                        },
                        default=str,
                    ),
                    file=sys.stderr,
                )
                return 0
            try:
                _write_token(args.out, issued.plaintext, force=args.force)
            except BaseException:
                manager.revoke(issued.id)
                raise
            print(
                json.dumps(
                    {
                        "id": str(issued.id),
                        "name": issued.name,
                        "owner": issued.owner_login,
                        "scopes": sorted(issued.scopes),
                        "expires_at": issued.expires_at,
                        "out": str(args.out),
                    },
                    default=str,
                )
            )
        else:
            database = Database(settings)
            manager = ApiTokenManager(database)
            if args.command == "list":
                print(
                    json.dumps(
                        [asdict(record) for record in manager.list(include_revoked=args.all)],
                        default=str,
                    )
                )
            elif not manager.revoke(args.token_id):
                print("Token was not active or did not exist.", file=sys.stderr)
                return 1
            else:
                print(json.dumps({"id": str(args.token_id), "revoked": True}))
    except Exception:
        # Driver and filesystem exceptions can contain sensitive parameters. Never render them.
        print(
            "Token operation failed; check owner, scopes, expiry, database and output path.",
            file=sys.stderr,
        )
        return 1
    finally:
        if database is not None:
            database.close()
    return 0
