"""Credential storage for the Robinhood adapter — OS keychain only.

Robinhood has no official trading API, so the adapter logs in with your real
username, password, and TOTP seed. Those three secrets live in the OS keychain
via `keyring`; they are never written to the repo, a .env file, or the logs.

The TOTP *seed* is the dangerous one. It is the shared secret behind your
authenticator app — whoever holds it can mint valid 2FA codes forever. Storing
it at all means your "two factors" (password + code) both live on this machine,
so a single compromise of this box is a full account takeover. That is the
explicit tradeoff of headless login; see the skill's SKILL.md. If you are not
comfortable with that, run the engine in dry-run (the default) and place orders
by hand.

Seed the keychain once, interactively:

    python -m daytrader.secrets_store set      # prompts; input is hidden
    python -m daytrader.secrets_store status    # shows what is stored (not values)
    python -m daytrader.secrets_store clear      # wipe all three
"""
from __future__ import annotations

import getpass
import sys

from .config import settings

_USERNAME = "username"
_PASSWORD = "password"
_MFA_SEED = "mfa_seed"


def _keyring():
    try:
        import keyring
    except ImportError as e:  # pragma: no cover - environment dependent
        raise RuntimeError(
            "The `keyring` package is required for credential storage. "
            "Install it with: pip install keyring"
        ) from e
    return keyring


def _kr_call(fn, *args):
    """Call a keyring function, turning a missing/broken backend into a clear
    message instead of a low-level panic. Headless boxes often have no OS
    keychain — on a server, configure a keyring backend or run dry-run only."""
    try:
        return fn(*args)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:  # pyo3 PanicException is not an Exception subclass
        raise RuntimeError(
            "No usable OS keychain backend on this machine "
            f"({type(e).__name__}: {e}). The Robinhood adapter needs one to store "
            "credentials. On a headless server, configure a keyring backend "
            "(https://pypi.org/project/keyring/) or run in dry-run only."
        ) from None


def get_credentials(service: str | None = None) -> tuple[str, str, str | None]:
    """Return (username, password, mfa_seed) from the keychain.

    mfa_seed may be None if you do not use TOTP 2FA. Raises if username or
    password are missing — we never fall back to plaintext env vars for these.
    """
    service = service or settings.rh_keychain_service
    kr = _keyring()
    username = _kr_call(kr.get_password, service, _USERNAME)
    password = _kr_call(kr.get_password, service, _PASSWORD)
    seed = _kr_call(kr.get_password, service, _MFA_SEED)
    if not username or not password:
        raise RuntimeError(
            f"No Robinhood credentials in the keychain (service '{service}'). "
            "Run: python -m daytrader.secrets_store set"
        )
    return username, password, seed or None


def _cmd_set(service: str) -> None:
    kr = _keyring()
    print(f"Storing Robinhood credentials in the OS keychain (service '{service}').")
    print("Input is hidden and never echoed, logged, or written to disk in plaintext.\n")
    username = input("Robinhood email/username: ").strip()
    password = getpass.getpass("Robinhood password: ")
    print(
        "\nTOTP seed = the base32 secret your authenticator app was set up with "
        "(NOT a 6-digit code). Leave blank to skip and approve 2FA by hand each run."
    )
    seed = getpass.getpass("TOTP seed (hidden, optional): ").strip()
    _kr_call(kr.set_password, service, _USERNAME, username)
    _kr_call(kr.set_password, service, _PASSWORD, password)
    if seed:
        _kr_call(kr.set_password, service, _MFA_SEED, seed)
    print("\nStored. Re-run `set` any time to overwrite.")
    if seed:
        print(
            "WARNING: the TOTP seed is now on this machine. Anyone who reads the "
            "keychain can fully control this account. Treat this box accordingly."
        )


def _cmd_status(service: str) -> None:
    kr = _keyring()
    have = {
        "username": bool(_kr_call(kr.get_password, service, _USERNAME)),
        "password": bool(_kr_call(kr.get_password, service, _PASSWORD)),
        "mfa_seed": bool(_kr_call(kr.get_password, service, _MFA_SEED)),
    }
    print(f"Keychain service '{service}':")
    for k, v in have.items():
        print(f"  {k:10s}: {'stored' if v else 'missing'}")


def _cmd_clear(service: str) -> None:
    kr = _keyring()
    for key in (_USERNAME, _PASSWORD, _MFA_SEED):
        try:
            _kr_call(kr.delete_password, service, key)
        except Exception:
            pass
    print(f"Cleared all credentials for service '{service}'.")


def main(argv: list[str] | None = None) -> None:
    argv = argv if argv is not None else sys.argv[1:]
    cmd = argv[0] if argv else "status"
    service = settings.rh_keychain_service
    dispatch = {"set": _cmd_set, "status": _cmd_status, "clear": _cmd_clear}
    if cmd not in dispatch:
        print(f"Usage: python -m daytrader.secrets_store [set|status|clear]")
        sys.exit(2)
    try:
        dispatch[cmd](service)
    except RuntimeError as e:
        print(f"\nError: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
