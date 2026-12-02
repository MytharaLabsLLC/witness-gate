"""The Witness Gate token generator.

One command that makes the credential a gate server needs, so
nobody has to invent one, reuse one, or run the server open for
lack of one:

    witness-gate-token

prints a fresh bootstrap token for WITNESS_GATE_TOKEN, the single
shared identity the server accepts when no key file is configured.

    witness-gate-token --keys-file keys.json --id billing \
        --name "Billing service" --scopes read,assess

creates a named API key in a key file instead: the production
path, where each caller is its own revocable identity. The token
is printed exactly once; only its SHA-256 hash is stored, through
the same code the api_keys administration CLI uses.

Tokens come from the secrets module (32 random bytes, URL-safe).
Standard library only, like the rest of the package.
"""

from __future__ import annotations

import argparse
import secrets
import sys

from . import api_keys
from .api_keys import ApiKeysError


def generate_token() -> str:
    """A fresh bearer token: 32 random bytes, URL-safe."""
    return secrets.token_urlsafe(32)


def _generate_into_key_file(args) -> int:
    if not args.id:
        raise ApiKeysError("--keys-file mode needs --id")
    if not args.name or not args.name.strip():
        raise ApiKeysError("--keys-file mode needs --name")
    api_keys.validate_id(args.id)
    scopes = api_keys.validate_scopes(args.scopes)
    expires_at = api_keys._normalize_expiry(args.expires)
    records = api_keys._load_for_admin(args.keys_file, missing_ok=True)
    if any(r["id"] == args.id for r in records):
        raise ApiKeysError(f"a key with id {args.id!r} already exists "
                           f"in {args.keys_file}; revoke it or choose "
                           f"another id")
    token = generate_token()
    records.append({
        "id": args.id,
        "name": args.name.strip(),
        "token_hash": api_keys.hash_token(token),
        "scopes": scopes,
        "status": "active",
        "created_at": api_keys.iso_z(api_keys.utc_now()),
        "expires_at": expires_at,
    })
    api_keys.write_api_keys(args.keys_file, records)
    print(f"Created API key {args.id!r} ({args.name.strip()}) in "
          f"{args.keys_file}.")
    print("The token below is shown exactly once. It is not stored "
          "anywhere; only its hash is in the key file.")
    print()
    print(f"token: {token}")
    print()
    print("Start the server with it:")
    print(f"  WITNESS_GATE_API_KEYS_FILE={args.keys_file} "
          f"python -m soul_cradle.gate_server --port 8765")
    return 0


def _generate_bootstrap() -> int:
    token = generate_token()
    print("Your Witness Gate token (shown once; save it like a "
          "password):")
    print()
    print(f"token: {token}")
    print()
    print("Start the server with it:")
    print(f"  WITNESS_GATE_TOKEN={token} "
          f"python -m soul_cradle.gate_server --port 8765")
    print("Callers send it as: Authorization: Bearer <token>")
    print("For more than one caller, generate named keys instead "
          "with --keys-file.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="witness-gate-token",
        description="Generate a Witness Gate credential: a bootstrap "
                    "token, or a named API key with --keys-file.")
    parser.add_argument("--keys-file",
                        help="create a named key in this key file "
                             "instead of a bootstrap token")
    parser.add_argument("--id", help="key id (with --keys-file)")
    parser.add_argument("--name", help="key name (with --keys-file)")
    parser.add_argument("--scopes", default="read,assess",
                        help="comma-separated scopes for the named "
                             "key (default: read,assess)")
    parser.add_argument("--expires",
                        help="expiry for the named key: YYYY-MM-DD "
                             "(end of that day, UTC) or a full "
                             "ISO timestamp")
    args = parser.parse_args(argv)
    try:
        if args.keys_file:
            return _generate_into_key_file(args)
        return _generate_bootstrap()
    except ApiKeysError as exc:
        print(f"witness-gate-token: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
