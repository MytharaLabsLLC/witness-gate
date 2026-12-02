"""Named API identities for the HTTP gate server.

The HTTP server (soul_cradle.gate_server) can authenticate callers
with named API keys instead of one shared token. Each key is an
identity: it has an id, a human name, a set of scopes, a status
(active or revoked), a creation time, and an optional expiry. Keys
live in a JSON file the operator controls:

    {"version": 1,
     "keys": [{"id": "billing",
               "name": "Billing service",
               "token_hash": "<sha256 hex of the bearer token>",
               "scopes": ["read", "assess"],
               "status": "active",
               "created_at": "2026-11-30T00:00:00Z",
               "expires_at": null}]}

Only the SHA-256 hash of each token is stored. The plaintext token
exists once, at creation, and is shown to the operator exactly
once by the admin CLI below; it is never written to the file,
never logged, and never recoverable from the server. Presented
tokens are hashed and the hashes compared in constant time.

Scopes are coarse on purpose: "read" covers the GET routes
(/health, /rubrics, /policy) and "assess" covers the judgment
routes (POST /assess, POST /check). An authenticated key without
the route's scope gets a 403; a missing, unknown, revoked, or
expired key gets a 401.

Administer keys with:

    python -m soul_cradle.api_keys --file keys.json create \
        --id billing --name "Billing service" --scopes read,assess
    python -m soul_cradle.api_keys --file keys.json list
    python -m soul_cradle.api_keys --file keys.json revoke --id billing

The file is written owner-only (0600) on POSIX systems. Revoking
keeps the record with status "revoked", so the history of who held
access survives the revocation.

Standard library only, like the rest of the package.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

API_KEYS_ENV = "WITNESS_GATE_API_KEYS_FILE"
VALID_SCOPES = ("read", "assess")
VALID_STATUSES = ("active", "revoked")
LEGACY_ID = "primary-service"
LEGACY_NAME = "Legacy service token (WITNESS_GATE_TOKEN)"

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class ApiKeysError(Exception):
    """The key file or a key operation is invalid. Fail closed."""


def hash_token(token: str) -> str:
    """The stored form of a bearer token: its SHA-256 hex digest."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_z(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value, what: str = "timestamp") -> datetime:
    """Parse an ISO 8601 timestamp; naive values are read as UTC."""
    if not isinstance(value, str) or not value.strip():
        raise ApiKeysError(f"{what} must be an ISO 8601 string, "
                           f"got {value!r}")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ApiKeysError(f"{what} is not an ISO 8601 timestamp: "
                           f"{value!r}")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def validate_id(key_id) -> str:
    if not isinstance(key_id, str) or not _ID_RE.match(key_id):
        raise ApiKeysError(
            f"invalid key id {key_id!r}: use 1 to 64 characters of "
            f"letters, digits, dot, underscore, or hyphen, starting "
            f"with a letter or digit")
    return key_id


def validate_scopes(scopes) -> list:
    if isinstance(scopes, str):
        scopes = [part.strip() for part in scopes.split(",")
                  if part.strip()]
    if not isinstance(scopes, (list, tuple)) or not scopes:
        raise ApiKeysError("scopes must be a non-empty list drawn "
                           f"from {', '.join(VALID_SCOPES)}")
    cleaned = []
    for scope in scopes:
        if scope not in VALID_SCOPES:
            raise ApiKeysError(
                f"unknown scope {scope!r}: valid scopes are "
                f"{', '.join(VALID_SCOPES)}")
        if scope not in cleaned:
            cleaned.append(scope)
    return cleaned


def validate_record(record, where: str) -> dict:
    if not isinstance(record, dict):
        raise ApiKeysError(f"{where}: each key record must be an object")
    for field in ("id", "name", "token_hash", "scopes", "status",
                  "created_at", "expires_at"):
        if field not in record:
            raise ApiKeysError(f"{where}: key record is missing "
                               f"the {field!r} field")
    validate_id(record["id"])
    if not isinstance(record["name"], str) or not record["name"].strip():
        raise ApiKeysError(f"{where}: key {record['id']!r} needs a "
                           f"non-empty name")
    if not isinstance(record["token_hash"], str) or \
            not _HASH_RE.match(record["token_hash"]):
        raise ApiKeysError(f"{where}: key {record['id']!r} has a "
                           f"token_hash that is not a SHA-256 hex digest")
    validate_scopes(record["scopes"])
    if record["status"] not in VALID_STATUSES:
        raise ApiKeysError(f"{where}: key {record['id']!r} has status "
                           f"{record['status']!r}; valid statuses are "
                           f"{', '.join(VALID_STATUSES)}")
    parse_time(record["created_at"], f"created_at of key {record['id']!r}")
    if record["expires_at"] is not None:
        parse_time(record["expires_at"],
                   f"expires_at of key {record['id']!r}")
    return record


def load_api_keys(path: str) -> list:
    """Load and validate a key file. Every problem raises
    ApiKeysError; callers refuse to start rather than fall back."""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
    except OSError as exc:
        raise ApiKeysError(f"cannot read API key file {path}: {exc}")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ApiKeysError(f"API key file {path} is not valid JSON: {exc}")
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise ApiKeysError(f"API key file {path} must be a JSON object "
                           f"with a 'keys' list")
    records = data["keys"]
    if not records:
        raise ApiKeysError(f"API key file {path} contains no keys; "
                           f"refusing to treat an empty file as a "
                           f"configuration")
    seen_ids, seen_hashes = set(), set()
    for index, record in enumerate(records):
        validate_record(record, f"{path} key {index}")
        if record["id"] in seen_ids:
            raise ApiKeysError(f"{path}: duplicate key id "
                               f"{record['id']!r}")
        if record["token_hash"] in seen_hashes:
            raise ApiKeysError(f"{path}: two keys share one token hash; "
                               f"each identity needs its own token")
        seen_ids.add(record["id"])
        seen_hashes.add(record["token_hash"])
    return records


def write_api_keys(path: str, records: list) -> None:
    """Write the key file atomically, owner-only on POSIX."""
    data = {"version": 1, "keys": records}
    text = json.dumps(data, indent=2) + "\n"
    tmp = f"{path}.tmp"
    try:
        if os.name == "posix":
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                         0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
        else:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
        os.replace(tmp, path)
        if os.name == "posix":
            os.chmod(path, 0o600)
    except OSError as exc:
        raise ApiKeysError(f"cannot write API key file {path}: {exc}")


@dataclass(frozen=True)
class Identity:
    """An authenticated caller: who it is and what it may do."""
    id: str
    name: str
    scopes: tuple

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes


class KeyAuthenticator:
    """Authenticates bearer tokens against a validated key file.

    An authenticator built from a file watches the file's mtime and
    reloads it when it changes, so revoking or expiring a key takes
    effect on a running server without a restart. A reload that
    fails validation leaves the authenticator broken (nothing
    authenticates) until a valid file replaces it: fail closed.
    """

    def __init__(self, records: list, path: str = None):
        self._records = records
        self._path = path
        self._stamp = None
        self._broken = False
        self._lock = threading.Lock()
        if path is not None:
            try:
                self._stamp = self._file_stamp()
            except OSError:
                self._broken = True

    @classmethod
    def from_file(cls, path: str) -> "KeyAuthenticator":
        return cls(load_api_keys(path), path=path)

    def _file_stamp(self):
        info = os.stat(self._path)
        return (info.st_mtime_ns, info.st_size)

    def _reload_if_changed(self):
        if self._path is None:
            return
        try:
            stamp = self._file_stamp()
        except OSError:
            self._broken = True
            return
        if stamp == self._stamp:
            return
        with self._lock:
            if stamp == self._stamp:
                return
            self._stamp = stamp
            try:
                self._records = load_api_keys(self._path)
                self._broken = False
            except (ApiKeysError, OSError):
                self._records = []
                self._broken = True

    @property
    def total(self) -> int:
        return len(self._records)

    @property
    def active(self) -> int:
        return sum(1 for r in self._records if r["status"] == "active")

    def _match(self, presented: str) -> Optional[dict]:
        digest = hash_token(presented)
        matched = None
        for record in self._records:
            # Compare against every record, so the work done does
            # not depend on which key matched.
            if hmac.compare_digest(digest, record["token_hash"]):
                matched = record
        return matched

    def lookup(self, presented: str) -> Optional[dict]:
        """The {id, name} of the key a token belongs to, whatever
        its status, for the access log. None for an unknown token."""
        self._reload_if_changed()
        if self._broken:
            return None
        record = self._match(presented)
        if record is None:
            return None
        return {"id": record["id"], "name": record["name"]}

    def authorize(self, presented: str) -> Optional[Identity]:
        """The identity for a usable token: known, active, and not
        expired. Anything else returns None and the caller refuses."""
        self._reload_if_changed()
        if self._broken:
            return None
        record = self._match(presented)
        if record is None or record["status"] != "active":
            return None
        expires = record.get("expires_at")
        if expires is not None and parse_time(expires) <= utc_now():
            return None
        return Identity(id=record["id"], name=record["name"],
                        scopes=tuple(record["scopes"]))


class LegacyAuthenticator:
    """The bootstrap identity behind WITNESS_GATE_TOKEN.

    Used only when no key file is configured. It is one shared
    secret with full scope under the fixed id 'primary-service';
    production deployments should use named keys instead.
    """

    def __init__(self, token: str):
        self._token = token

    def _matches(self, presented: str) -> bool:
        try:
            return hmac.compare_digest(presented.encode("utf-8"),
                                       self._token.encode("utf-8"))
        except Exception:
            return False

    def lookup(self, presented: str) -> Optional[dict]:
        if self._matches(presented):
            return {"id": LEGACY_ID, "name": LEGACY_NAME}
        return None

    def authorize(self, presented: str) -> Optional[Identity]:
        if self._matches(presented):
            return Identity(id=LEGACY_ID, name=LEGACY_NAME,
                            scopes=tuple(VALID_SCOPES))
        return None


# ------------------------------------------------------------------
# Administration CLI: python -m soul_cradle.api_keys --file keys.json
# ------------------------------------------------------------------

def _load_for_admin(path: str, missing_ok: bool) -> list:
    if missing_ok and not os.path.exists(path):
        return []
    return load_api_keys(path)


def _normalize_expiry(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = value.strip()
    try:
        day = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        # A full timestamp: validate it and normalize to UTC.
        return iso_z(parse_time(text, "--expires"))
    # A bare date means the end of that day, UTC.
    return day.strftime("%Y-%m-%d") + "T23:59:59Z"


def _cmd_create(args) -> int:
    validate_id(args.id)
    if not args.name or not args.name.strip():
        raise ApiKeysError("--name must not be empty")
    scopes = validate_scopes(args.scopes)
    expires_at = _normalize_expiry(args.expires)
    records = _load_for_admin(args.file, missing_ok=True)
    if any(r["id"] == args.id for r in records):
        raise ApiKeysError(f"a key with id {args.id!r} already exists "
                           f"in {args.file}; revoke it or choose "
                           f"another id")
    token = secrets.token_urlsafe(32)
    records.append({
        "id": args.id,
        "name": args.name.strip(),
        "token_hash": hash_token(token),
        "scopes": scopes,
        "status": "active",
        "created_at": iso_z(utc_now()),
        "expires_at": expires_at,
    })
    write_api_keys(args.file, records)
    print(f"Created API key {args.id!r} ({args.name.strip()}), "
          f"scopes: {', '.join(scopes)}.")
    print("The token below is shown exactly once. It is not stored "
          "anywhere; only its hash is in the key file. Anyone "
          "holding it acts as this identity until the key is "
          "revoked or expires.")
    print(f"token: {token}")
    return 0


def _cmd_list(args) -> int:
    records = _load_for_admin(args.file, missing_ok=False)
    for record in records:
        expires = record["expires_at"] or "never"
        print(f"{record['id']}  {record['name']}  "
              f"scopes: {','.join(record['scopes'])}  "
              f"status: {record['status']}  "
              f"created: {record['created_at']}  expires: {expires}")
    return 0


def _cmd_revoke(args) -> int:
    validate_id(args.id)
    records = _load_for_admin(args.file, missing_ok=False)
    for record in records:
        if record["id"] == args.id:
            if record["status"] == "revoked":
                raise ApiKeysError(f"key {args.id!r} is already revoked")
            record["status"] = "revoked"
            record["revoked_at"] = iso_z(utc_now())
            write_api_keys(args.file, records)
            print(f"Revoked API key {args.id!r}. The record is kept "
                  f"for history. Running servers reload the key "
                  f"file when it changes, so the token stops working "
                  f"without a restart.")
            return 0
    raise ApiKeysError(f"no key with id {args.id!r} in {args.file}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="api_keys",
        description="Administer named API keys for the Witness "
                    "Gate HTTP server.")
    parser.add_argument("--file", required=True,
                        help="path to the API key file (JSON)")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create", help="create a key and print "
                                           "its token once")
    create.add_argument("--id", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--scopes", required=True,
                        help="comma-separated scopes: read, assess")
    create.add_argument("--expires", default=None,
                        help="expiry date (YYYY-MM-DD, end of day "
                             "UTC) or full ISO 8601 timestamp; "
                             "omit for no expiry")
    create.set_defaults(func=_cmd_create)
    listing = sub.add_parser("list", help="list key metadata "
                                          "(never tokens or hashes)")
    listing.set_defaults(func=_cmd_list)
    revoke = sub.add_parser("revoke", help="revoke a key, keeping "
                                           "its record")
    revoke.add_argument("--id", required=True)
    revoke.set_defaults(func=_cmd_revoke)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ApiKeysError as exc:
        print(f"api_keys: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
