"""Check portfolio candidates and the built frontend without printing secrets."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from dotenv import dotenv_values
from pypdf import PdfReader

from data_cleaning_agent.config import PROJECT_ROOT

SECRET_NAMES = ("GEMINI_API_KEY", "GROQ_API_KEY", "ASTRA_DB_APPLICATION_TOKEN", "ASTRA_DB_API_ENDPOINT")
SIGNATURES = {
    "Google key pattern": rb"AIza[0-9A-Za-z_-]{35}",
    "Groq key pattern": rb"gsk_[0-9A-Za-z]{27,}",
    "Astra token pattern": rb"AstraCS:[0-9A-Za-z_+:/=-]{25,}",
    "private key block": rb"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----",
}
IGNORED_EXAMPLES = (".env", ".streamlit/secrets.toml", ".venv/Scripts/python.exe",
                    "frontend/node_modules/react/package.json", "frontend/dist/index.html",
                    "data/application/.local-session.json", "data/stage73-browser/application.sqlite3")
PRIVATE_SUFFIXES = {".sqlite", ".sqlite3", ".db", ".csv", ".xlsx", ".xls", ".parquet", ".log", ".key", ".pem", ".pending"}
PRIVATE_PARTS = {".venv", "venv", "node_modules", "dist", "__pycache__", ".pytest_cache"}


def git(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *arguments], cwd=PROJECT_ROOT, capture_output=True, check=False)


def check() -> dict:
    listed = git("ls-files", "--cached", "--others", "--exclude-standard", "-z")
    listed.check_returncode()
    candidates = sorted(set(Path(name) for name in os.fsdecode(listed.stdout).split("\0") if name))
    bundle_dir = PROJECT_ROOT / "frontend" / "dist"
    bundle = sorted(item.relative_to(PROJECT_ROOT) for item in bundle_dir.rglob("*") if item.is_file())
    ignored = {name:git("check-ignore", "-q", "--", name).returncode == 0 for name in IGNORED_EXAMPLES}
    settings = dotenv_values(PROJECT_ROOT / ".env", encoding="utf-8-sig", interpolate=False)
    known = {value.encode() for key in SECRET_NAMES for value in (os.environ.get(key), settings.get(key))
             if value and len(value.strip()) >= 16}
    sessions = 0
    for name in ("application", "stage73-browser", "stage8-streamlit"):
        path = PROJECT_ROOT / "data" / name / ".local-session.json"
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to((PROJECT_ROOT / "data").resolve()):
            token = json.loads(path.read_bytes()).get("token")
            if isinstance(token, str) and len(token) >= 16:
                known.add(token.encode())
                sessions += 1
    unsafe_files, findings = [], []
    for item in candidates:
        if (item.suffix.lower() in PRIVATE_SUFFIXES or PRIVATE_PARTS.intersection(item.parts)
                or item.parts[0] == "data" and item.as_posix() != "data/README.md"
                or item.name.startswith(".env") and item.as_posix() != ".env.example"
                or item.name in {"secrets.toml", ".local-session.json", "local-services.json"}):
            unsafe_files.append(item.as_posix())
    for item in sorted(set(candidates + bundle)):
        path = PROJECT_ROOT / item
        if path.is_symlink() or not path.resolve().is_relative_to(PROJECT_ROOT):
            unsafe_files.append(item.as_posix())
            continue
        data = path.read_bytes()
        if path.suffix.lower() == ".pdf":
            data += "\n".join(page.extract_text() for page in PdfReader(path).pages).encode()
        matches = [label for label, pattern in SIGNATURES.items() if re.search(pattern, data)]
        if any(secret in data for secret in known):
            matches.append("configured secret or endpoint")
        if matches:
            findings.append({"file":item.as_posix(),"indicators":matches})
    return {"candidate_files":len(candidates),"frontend_build_files":len(bundle),"workspace_sessions_checked":sessions,"ignore_checks":ignored,
            "unsafe_candidate_names":sorted(set(unsafe_files)),"secret_indicators":findings,
            "passed":bool(bundle) and all(ignored.values()) and not unsafe_files and not findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and not args.output.resolve().is_relative_to((PROJECT_ROOT / "data").resolve()):
        parser.error("Use an output file below project data/")
    result = check()
    report = json.dumps(result, indent=2)
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    print(report)
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
