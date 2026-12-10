"""Provision a demonstration access token without displaying it."""
import argparse
import os
from pathlib import Path
import json

from pydantic import BaseModel, ConfigDict, SecretStr

from ..config import PROJECT_ROOT
from .catalog import Catalog, ROLES

LOCAL_MODE = "CLEANING_APP_LOCAL_SINGLE_USER"
LOCAL_CREDENTIAL = ".local-session.json"


class LocalSession(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    workspace: str
    token: SecretStr


def root_path():
    default = PROJECT_ROOT / "data" / "application"
    path = Path(os.environ.get("CLEANING_APP_DATA", str(default))).resolve()
    if not path.is_relative_to(PROJECT_ROOT.resolve()) or not path.is_relative_to((PROJECT_ROOT / "data").resolve()):
        raise ValueError("Application data directory must be under the ignored data folder.")
    return path


def read_local_session() -> LocalSession:
    directory = root_path()
    path = (directory / LOCAL_CREDENTIAL).resolve()
    if path.parent != directory:
        raise ValueError("Local session file must remain inside the application data directory.")
    with path.open("rb") as file:
        body = file.read(2049)
    if len(body) > 2048:
        raise ValueError("Invalid local session file.")
    return LocalSession.model_validate_json(body)


def prepare_local_session(workspace: str = "local") -> None:
    directory = root_path()
    catalogue = Catalog(directory)
    path = directory / LOCAL_CREDENTIAL
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                token = catalogue.provision(workspace, "manager")
                json.dump({"workspace": workspace, "token": token}, stream)
        except Exception:
            path.unlink(missing_ok=True)
            raise
    existing = read_local_session()
    authority = catalogue.identity(existing.token.get_secret_value())
    if authority.workspace != existing.workspace or authority.workspace != workspace or (
        "manage_rules" not in authority.permissions or "execute" not in authority.permissions
    ):
        raise ValueError("Saved local session does not match this workspace.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--role", choices=ROLES)
    parser.add_argument("--token-file")
    parser.add_argument("--prepare-local", action="store_true")
    parser.add_argument("--check-local-api", action="store_true")
    args = parser.parse_args()
    if args.check_local_api:
        from apps.ui_client import request

        try:
            if os.environ.get(LOCAL_MODE) != "1":
                raise ValueError("Local mode is disabled.")
            session = read_local_session()
            identity = request("GET", "/me", session.token.get_secret_value())
            if identity["workspace"] != session.workspace or "execute" not in identity["permissions"]:
                raise ValueError("The API workspace does not match the local session.")
        except (OSError, ValueError, KeyError):
            parser.exit(1, "The backend did not validate the local workspace session.\n")
        print("Backend and dashboard share the same local workspace.")
        return
    if args.prepare_local:
        if args.role or args.token_file or os.environ.get(LOCAL_MODE) != "1":
            parser.error("Enable local single-user mode before preparing its server session.")
        try:
            prepare_local_session(args.workspace)
        except (OSError, ValueError):
            parser.exit(1, "Local session preparation failed. Check the application data directory and workspace.\n")
        print("Local workspace session is ready.")
        return
    if not args.role or not args.token_file:
        parser.error("Provide a role and token file when provisioning an authenticated user.")
    path = Path(args.token_file).resolve()
    if not path.is_relative_to(PROJECT_ROOT.resolve()) or not path.is_relative_to((PROJECT_ROOT / "data").resolve()):
        parser.error("Token files must be under the ignored data folder.")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(Catalog(root_path()).provision(args.workspace, args.role) + "\n")
    except FileExistsError:
        parser.error("The token file already exists. Choose a new path.")
    print("Access token saved to the requested local file.")


if __name__ == "__main__":
    main()
