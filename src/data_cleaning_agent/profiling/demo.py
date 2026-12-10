"""Reproducible synthetic inputs, ground truth, and Stage 3 CLI."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from time import perf_counter

from ..config import PROJECT_ROOT
from ..ingestion.loader import IngestionError, discover_sheets, load_dataset
from .configuration import ProfilingConfig
from .engine import profile_dataset

SIZES = {"employees": 1_000, "transactions": 10_000, "performance": 50_000}


def _write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=True, allow_nan=False)


def generate(directory: Path, name: str):
    count = SIZES[name]
    seed = 301 + count
    rng = Random(seed)
    path = directory / f"{name}.csv"
    reference_path = directory / f"{name}_reference.csv"
    headers = ("record_id", "entity_name", "email", "status_label", "start_date", "end_date",
               "quantity", "unit_price", "total", "reference_code", "phone", "measurement")
    if name == "employees":
        headers += ("department", "employee_grade", "salary")
    elif name == "transactions":
        headers += ("sales_channel", "billing_postal_code", "discount_rate")
    observations = []

    def inject(category, linenos, column=None):
        observations.append({"category": category, "data_rows": list(linenos), "column": column})

    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(headers)
        baseline = {}
        for row in range(1, count + 1):
            quantity, price = rng.randint(2, 10), rng.randint(11, 90)
            item = [
                f"{row:07}", f"{rng.getrandbits(64):016x} Sample", f"synthetic{row}@example.test",
                ("Active", "Pending", "North Zone")[row % 3], "2024-02-01", "2024-03-02",
                str(quantity), str(price), str(quantity * price), "known", "+1 202 555 0100", "5 kg",
            ]
            if name == "employees":
                item += [("Operations", "Engineering", "Finance")[row % 3], f"G{row % 6 + 1}",
                         str(30_000 + row % 40 * 1_000)]
            elif name == "transactions":
                item += [("Online", "Retail")[row % 2], f"{row % 900 + 100:05}", f"{row % 10}%"]
            if row == 1:
                item[2] = ""
                inject("empty_string", [row], "c3")
                inject("rule_required", [row], "c3")
            elif row == 2:
                item[3] = " \t "
                inject("whitespace_only", [row], "c4")
            elif row == 3:
                item[3] = "Unknown"
                inject("hidden_missing_candidate", [row], "c4")
            elif row == 4:
                item[4] = "2024-02-30"
                inject("invalid_date", [row], "c5")
            elif row == 5:
                item[4] = "03/04/2024"
                inject("ambiguous_date", [row], "c5")
            elif row == 6:
                item[2] = "broken-email"
                inject("invalid_email", [row], "c3")
            elif row == 7:
                item[1] = " Juli\u0301a  Example\u200b\u00a0"
                for issue in ("outer_whitespace", "internal_whitespace", "nbsp", "zero_width", "unicode_normalization"):
                    inject(issue, [row], "c2")
            elif row in (8, 9):
                item[1] = "Zyphera Global" if row == 8 else "Zyphera Globel"
                if row == 9:
                    inject("fuzzy_entity_match", [8, 9], "c2")
            elif row == 10:
                item[3] = "active"
                inject("category_representation", [row], "c4")
                inject("category_unexpected", [row], "c4")
            elif row == 11:
                item[3] = "Actve"
                inject("category_spelling_candidate", [row], "c4")
            elif row == 12:
                item[3] = "NZ"
                inject("abbreviation_variants", [row], "c4")
            elif row == 13:
                item[8] = "900000"
                inject("iqr_outlier", [row], "c9")
                inject("z_score_outlier", [row], "c9")
                inject("rule_product", [row], "c9")
            elif row == 14:
                item[5] = "2023-08-01"
                inject("rule_compare", [row], "c5")
            elif row == 15:
                item[6] = "-5"
                inject("rule_range", [row], "c7")
            elif row == 16:
                item[9] = "invalid"
                inject("rule_reference", [row], "c10")
            elif row == 17:
                item[7] = "ten"
                inject("invalid_numeric_representation", [row], "c8")
            elif row == 18:
                item[10] = "0)"
                inject("potential_invalid_phone", [row], "c11")
            elif row == 19:
                item[11] = "11 lb"
                inject("measurement_units", [row], "c12")
            elif row in (20, 21, 22):
                baseline[row] = item[:]
            elif row == 23:
                item = baseline[20][:]
                inject("exact_duplicate", [20, 23])
                inject("duplicate_identifier", [20, 23], "c1")
                inject("rule_unique", [20, 23], "c1")
            elif row == 24:
                item = baseline[21][:]
                item[1] = item[1].upper()
                inject("case_insensitive_duplicate", [21, 24])
                inject("conflicting_identifier", [21, 24], "c1")
            elif row == 25:
                item = baseline[22][:]
                item[1] += " "
                inject("whitespace_normalized_duplicate", [22, 25])
            elif row == 26:
                item = [""] * len(headers)
                inject("empty_row", [row])
            elif row == 27:
                item[3] = "Pending"
                inject("rule_accuracy", [row], "c4")
            elif row in (28, 29):
                item[7] = "2M" if row == 28 else "1,000"
                inject("numeric_abbreviation" if row == 28 else "ambiguous_numeric_separator", [row], "c8")
            elif row == 30:
                item[8] = "42%"
                item[11] = "  "
                inject("percentage_formats", [row], "c9")
            elif row == 31:
                item[8] = "€45"
            elif row == 32:
                item[8] = "$ 45"
                inject("currency_formats", [31, 32], "c9")
            elif row in (33, 34):
                item[7] = "1.234,50" if row == 33 else "1,234.50"
                inject("separator_formats", [row], "c8")
            writer.writerow(item)
    with reference_path.open("x", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows([["code", "lookup_id", "verified_status"], ["known", "0000027", "Active"]])
    config = ProfilingConfig.model_validate({
        "identifiers": ["record_id"], "entity_columns": ["entity_name"],
        "allowed_categories": {"status_label": ["Active", "Pending", "North Zone"]},
        "rules": [
            {"kind": "required", "column": "email"},
            {"kind": "unique", "column": "record_id"},
            {"kind": "range", "column": "quantity", "minimum": 0},
            {"kind": "compare", "column": "start_date", "other_column": "end_date", "comparison": "date"},
            {"kind": "product", "column": "total", "other_column": "quantity", "factor_column": "unit_price",
             "tolerance": "0.01"},
            {"kind": "reference", "column": "reference_code", "reference": "verified", "reference_column": "code"},
            {"kind": "accuracy", "column": "status_label", "key_column": "record_id", "reference": "verified",
             "reference_key": "lookup_id", "reference_column": "verified_status"},
        ],
        "semantic_overrides": {"status_label": "category"},
    })
    _write_json(directory / f"{name}_manifest.json", {"seed": seed, "expectations": observations})
    _write_json(directory / f"{name}_config.json", config.model_dump(mode="json"))
    return path, reference_path, config, observations


def run_demo(directory: Path):
    directory.mkdir(parents=True, exist_ok=False)
    summaries = []
    for name in SIZES:
        source, reference, config, manifest = generate(directory, name)
        before = sha256(source.read_bytes()).hexdigest()
        start = perf_counter()
        dataset = load_dataset(source)
        profile = profile_dataset(dataset, config, references={"verified": load_dataset(reference)})
        elapsed = perf_counter() - start
        matches = []
        for item in manifest:
            expected = {dataset.row_ids[i - 1] for i in item["data_rows"]}
            found = any(issue.category == item["category"] and issue.column_id == item["column"] and
                        expected.issubset(issue.affected_row_ids) for issue in profile.issues)
            matches.append({"category": item["category"], "detected": found})
        started_export = perf_counter()
        profile.export_json(directory / f"{name}_profile.json")
        export_seconds = perf_counter() - started_export
        summary = {
            "dataset": name, "rows": dataset.metadata.rows, "columns": dataset.metadata.columns,
            "issue_count": len(profile.issues), "severity_distribution": profile.severity_distribution,
            "manifest_checks": len(matches), "matched_checks": sum(item["detected"] for item in matches),
            "missed_categories": [item["category"] for item in matches if not item["detected"]],
            "overall_score": profile.overall_score,
            "dimensions": {key: value.score for key, value in profile.quality.items()},
            "fuzzy_comparisons": profile.fuzzy_comparisons,
            "profile_seconds": profile.profiling_seconds, "ingest_and_profile_seconds": round(elapsed, 3),
            "export_seconds": round(export_seconds, 3),
            "source_preserved": before == dataset.metadata.fingerprint == sha256(source.read_bytes()).hexdigest(),
        }
        summaries.append(summary)
        print(json.dumps(summary, ensure_ascii=True))
    _write_json(directory / "benchmark_summary.json", summaries)


def _workspace(path):
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(PROJECT_ROOT):
        raise ValueError("Paths must be inside the workspace.")
    return resolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="Generate and profile all three fixed-seed datasets.")
    demo.add_argument("--output", required=True)
    profile = sub.add_parser("profile", help="Profile a local CSV or XLSX file.")
    profile.add_argument("file")
    profile.add_argument("--output", required=True)
    sheets = profile.add_mutually_exclusive_group()
    sheets.add_argument("--sheet", help="Excel worksheet name")
    sheets.add_argument("--sheet-index", type=int, help="Zero-based Excel worksheet index")
    profile.add_argument("--delimiter", choices=[",", ";", "\t", "|"])
    profile.add_argument("--config")
    profile.add_argument("--reference", action="append", default=[], metavar="NAME=PATH")
    discover = sub.add_parser("sheets", help="List workbook sheets locally.")
    discover.add_argument("file")
    args = parser.parse_args()
    try:
        if args.command == "demo":
            run_demo(_workspace(args.output))
        elif args.command == "sheets":
            print(json.dumps(discover_sheets(_workspace(args.file)), ensure_ascii=True))
        else:
            config = ProfilingConfig.model_validate_json(_workspace(args.config).read_bytes()) if args.config else None
            references = {}
            for reference in args.reference:
                name, delimiter, path = reference.partition("=")
                if not delimiter or not name or not path or name in references:
                    raise ValueError("Reference arguments must use unique NAME=PATH values.")
                references[name] = load_dataset(_workspace(path))
            sheet = args.sheet if args.sheet is not None else args.sheet_index or 0
            dataset = load_dataset(_workspace(args.file), sheet=sheet, delimiter=args.delimiter)
            result = profile_dataset(dataset, config, references=references)
            result.export_json(_workspace(args.output))
            print(f"Profile exported for {dataset.metadata.rows} rows and {dataset.metadata.columns} columns.")
    except IngestionError as exc:
        parser.exit(1, f"Ingestion error: {exc}\n")
    except (ValueError, OSError):
        parser.exit(1, "Profiling failed. Check paths, configuration rules, and whether the output already exists.\n")


if __name__ == "__main__":
    main()
