
from __future__ import annotations

import getpass
import sys

from mafile_totp import load_mafile, generate_code


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python login_demo.py path/to/account.maFile")
        raise SystemExit(1)

    from steam.webauth import MobileWebAuth  # local import: optional dependency

    mafile = load_mafile(sys.argv[1])
    account_name = mafile["account_name"]
    password = getpass.getpass(f"Password for {account_name}: ")

    auth = MobileWebAuth(account_name)
    code = generate_code(mafile["shared_secret"])
    print(f"Using Guard code: {code}")

    try:
        auth.login(password=password, twofactor_code=code)
    except Exception as exc:  # login can also demand email code / captcha
        print(f"Login needs an extra step: {exc}")
        raise

    print(f"Logged in as {account_name}. Session cookies are on `auth.session`.")


if __name__ == "__main__":
    main()
