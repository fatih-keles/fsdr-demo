"""Prompt for the initial configuration on the Oracle Linux web server."""

import getpass
import json
from pathlib import Path
import secrets
import sys


def configure(directory: Path) -> None:
    if not sys.stdin.isatty():
        sys.exit("Run the first installation interactively to enter MySQL credentials.")

    host = input("MySQL private IP or DNS name: ").strip()
    port = input("MySQL port [3306]: ").strip() or "3306"
    if not host or "/" in host or not port.isdecimal() or not 1 <= int(port) <= 65535:
        sys.exit("Invalid MySQL host or port.")
    user = input("MySQL application user [pearl_app]: ").strip() or "pearl_app"
    password = getpass.getpass("MySQL application password: ")
    if not password:
        sys.exit("A password is required.")

    settings = dict(
        db_host=host,
        db_port=int(port),
        db_user=user,
        db_password=password,
        db_ca="",
        secret_key=secrets.token_hex(32),
    )
    with (directory / "config.json").open("x", encoding="utf-8") as file:
        json.dump(settings, file, indent=2)
        file.write("\n")


if __name__ == "__main__":
    configure(Path("/etc/pearl-dental"))
