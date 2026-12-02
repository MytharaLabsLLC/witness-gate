"""The token generator: strong tokens, a usable bootstrap token,
and named keys created through the same store as the admin CLI."""
import re

from soul_cradle import token_gen
from soul_cradle.api_keys import KeyAuthenticator, LegacyAuthenticator


def _printed_token(out):
    match = re.search(r"^token: (\S+)$", out, re.MULTILINE)
    assert match, out
    return match.group(1)


def test_generate_token_is_strong_and_unique():
    one, two = token_gen.generate_token(), token_gen.generate_token()
    assert one != two
    assert len(one) >= 40


def test_cli_bootstrap_token_authorizes_as_legacy(capsys):
    assert token_gen.main([]) == 0
    token = _printed_token(capsys.readouterr().out)
    identity = LegacyAuthenticator(token).authorize(token)
    assert identity is not None and identity.id == "primary-service"


def test_cli_keys_file_creates_a_usable_named_key(tmp_path, capsys):
    path = str(tmp_path / "keys.json")
    code = token_gen.main(["--keys-file", path, "--id", "gen",
                           "--name", "Generated caller",
                           "--scopes", "read"])
    assert code == 0
    token = _printed_token(capsys.readouterr().out)
    identity = KeyAuthenticator.from_file(path).authorize(token)
    assert identity is not None
    assert identity.id == "gen" and identity.scopes == ("read",)


def test_cli_keys_file_requires_id_and_name(tmp_path, capsys):
    path = str(tmp_path / "keys.json")
    assert token_gen.main(["--keys-file", path]) == 2
    assert "error" in capsys.readouterr().err
