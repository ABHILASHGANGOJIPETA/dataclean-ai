"""Run the Stage 2 checks from PowerShell."""
import argparse
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import ConfigurationError, PROJECT_ROOT, load_settings
from .planning.gemini import GeminiProvider
from .planning.groq_provider import GroqProvider
from .planning.llm import LLMProvider, ProviderError
from .storage.astra_backend import AstraStorage
from .storage.backend import StorageError
from .storage.sqlite_backend import SQLiteStorage


def check_llm(provider: LLMProvider | None) -> str:
    if provider is None:
        return "not_configured"
    try:
        if provider.model not in provider.discover():
            return "approved_model_unavailable"
        reply = provider.generate("Reply with exactly OK.", max_tokens=96)
        return "ok" if reply == "OK" else "unexpected_synthetic_response"
    except ProviderError as exc:
        return exc.reason.value


def check_sqlite() -> str:
    try:
        with TemporaryDirectory(prefix="stage2-", dir=PROJECT_ROOT / "data") as directory:
            path = Path(directory) / "probe.sqlite3"
            storage = SQLiteStorage(path)
            storage.check()
            storage.put("probe", {"synthetic": True})
            return "ok" if SQLiteStorage(path).get("probe") == {"synthetic": True} else "readback_mismatch"
    except (StorageError, OSError):
        return "sqlite_unavailable"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Check configured cloud services")
    args = parser.parse_args()
    # The probe reports fixed status codes. Suppress SDK logging, including wire debug logs.
    logging.disable(logging.CRITICAL)
    try:
        settings = load_settings()
    except ConfigurationError as exc:
        print(exc)
        return 1

    statuses = {"SQLite temporary read/write": check_sqlite()}
    if args.live:
        gemini = GeminiProvider(settings.gemini_key, settings.timeout_seconds) if settings.gemini_key else None
        groq = GroqProvider(settings.groq_key, settings.timeout_seconds) if settings.groq_key else None
        statuses["Gemini catalog and synthetic generation"] = check_llm(gemini)
        statuses["Groq catalog and synthetic generation"] = check_llm(groq)
        try:
            AstraStorage(settings).list_collections()
        except StorageError as exc:
            statuses["Astra DB read-only keyspace probe"] = str(exc)
        else:
            statuses["Astra DB read-only keyspace probe"] = "ok"

    for service, status in statuses.items():
        print(f"{service}: {status}")
    return 0 if all(status == "ok" for status in statuses.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
