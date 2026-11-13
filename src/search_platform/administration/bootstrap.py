"""Issue the main administrator's first password-setup link; never set their password."""

import argparse
import os

from sqlalchemy import create_engine, text

from search_platform.accounts.security import new_token, token_hash

MAIN_EMAIL = "abgkcode@gmail.com"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", default=MAIN_EMAIL, choices=[MAIN_EMAIL])
    parser.add_argument("--name", default="Main administrator")
    parser.add_argument("--setup-url", default="http://localhost:3002/set-password")
    args = parser.parse_args()
    token = new_token()
    from urllib.parse import urlsplit

    url = urlsplit(args.setup_url)
    if url.scheme != "https" and not (
        url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")
    ):
        raise SystemExit("Use HTTPS or a loopback development setup URL.")
    if url.query or url.fragment or url.username or url.password:
        raise SystemExit("Use a clean setup URL.")
    engine = create_engine(os.environ["ADMIN_DATABASE_URL"])
    try:
        with engine.begin() as connection:
            connection.execute(text("SELECT pg_advisory_xact_lock(710090)"))
            account = (
                connection.execute(
                    text(
                        "SELECT admin_id,password_hash FROM platform.administrator WHERE email=:e FOR UPDATE"
                    ),
                    dict(e=MAIN_EMAIL),
                )
                .mappings()
                .one()
            )
            if account["password_hash"] is not None:
                raise SystemExit("The main administrator has already set a password.")
            connection.execute(
                text("UPDATE platform.administrator SET display_name=:n WHERE admin_id=:a"),
                dict(n=args.name, a=account["admin_id"]),
            )
            connection.execute(
                text(
                    "UPDATE platform.administrator_invitation SET used_at=clock_timestamp() WHERE admin_id=:a AND used_at IS NULL"
                ),
                dict(a=account["admin_id"]),
            )
            connection.execute(
                text(
                    "INSERT INTO platform.administrator_invitation(token_hash,admin_id) VALUES(:h,:a)"
                ),
                dict(h=token_hash(token), a=account["admin_id"]),
            )
    finally:
        engine.dispose()
    print(args.setup_url + "#token=" + token)


if __name__ == "__main__":
    main()
