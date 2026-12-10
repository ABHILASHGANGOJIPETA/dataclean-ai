import csv

import pytest
from openpyxl import Workbook

from data_cleaning_agent.ingestion.loader import load_dataset
from data_cleaning_agent.profiling.configuration import ProfilingConfig
from data_cleaning_agent.profiling.engine import profile_dataset
from data_cleaning_agent.reporting.profile_report import ProfileReport


def dataset(tmp_path, headers, rows, filename="input.csv"):
    path = tmp_path / filename
    with path.open("w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows([headers, *rows])
    return path, load_dataset(path)


def issues(report, category):
    return [issue for issue in report.issues if issue.category == category]


def test_missing_structure_and_stable_evidence(tmp_path):
    path, source = dataset(tmp_path, ["id", "label", "label", "", "Mixed_Name", "someName"], [
        ["001", "", "", "", "a", ""],
        ["002", "N/A", "N/A", " ", "b", ""],
        ["", "", "", "", "", ""],
    ])
    snapshot, original = path.read_bytes(), source.frame.copy(deep=True)
    report = profile_dataset(source, ProfilingConfig(expected_columns=("id", "label", "missing")))
    assert {item.category for item in report.issues} >= {
        "empty_string", "whitespace_only", "hidden_missing_candidate", "duplicate_header", "empty_header",
        "empty_row", "empty_column", "redundant_column", "header_convention", "missing_expected_column",
        "unexpected_column",
    }
    assert report.row_missing_percent[source.row_ids[2]] == 100
    assert report.columns[1].candidate_missing_count == 1
    assert report.columns[1].missing_count == 2
    assert report.missing_patterns
    assert source.frame.equals(original)
    assert path.read_bytes() == snapshot


def test_normalized_duplicate_conflict_and_fuzzy_safeguard(tmp_path):
    _, source = dataset(tmp_path, ["id", "entity_name"], [
        ["001", "Zyphera Global"], ["001", "Zyphera Global"], ["001", "ZYPHERA GLOBAL"],
        ["001", "Zyphera  Global"], ["002", "Zyphera Globel"],
        *[[str(i), f"ABC synthetic example {i}"] for i in range(100, 150)],
    ])
    config = ProfilingConfig(entity_columns=("entity_name",), fuzzy_bucket_size=5, fuzzy_budget=50)
    report = profile_dataset(source, config)
    for category in ("exact_duplicate", "case_insensitive_duplicate", "whitespace_normalized_duplicate",
                     "duplicate_identifier", "conflicting_identifier", "fuzzy_entity_match"):
        assert issues(report, category), category
    assert report.fuzzy_comparisons <= 50
    assert any("hit a bucket" in warning for warning in report.warnings)
    assert max(issue.evidence["similarity"] for issue in issues(report, "fuzzy_entity_match")) >= 88


def test_unicode_multilingual_and_sensitivity_masking(tmp_path):
    _, source = dataset(tmp_path, ["email", "full_name", "account"], [
        ["synthetic@example.test", "  Juli\u0301a  Example\u200b\u00a0", "ACCT-123456"],
        ["malformed", "山田 太郎", "ACCT-123457"],
    ])
    config = ProfilingConfig(sensitive_patterns={"financial_account": r"ACCT-\d{6}"})
    report = profile_dataset(source, config)
    for category in ("outer_whitespace", "internal_whitespace", "zero_width", "invisible_unicode",
                     "unicode_normalization", "nbsp", "invalid_email"):
        assert issues(report, category), category
    assert not issues(report, "unexpected_character")
    assert all(column.sensitive for column in report.columns)
    serialized = report.model_dump_json()
    for value in ("synthetic@example.test", "ACCT-123456", "山田", "Juli"):
        assert value not in serialized
    assert all(issue.evidence["preview"] == "[masked]" for issue in report.issues)
    assert len(report.recommendations) == len(report.issues)
    assert all(item.human_approval_required for item in report.recommendations)


def test_formats_semantics_categories_and_statistics(tmp_path):
    _, source = dataset(tmp_path, ["id", "date", "amount", "category", "distance"], [
        [f"{i:04}", ["2024-10-01", "2024-02-30", "03/04/2024", "25/03/2024"][i % 4],
         str(i + 10), ["Active", "active", "Actve", "North Zone", "NZ"][i % 5],
         "4 kg" if i % 2 else "5 lb"] for i in range(24)
    ] + [
        ["0900", "2024-05-10", "40000", "Active", "5 kg"],
        ["0901", "2024-05-10", "2M", "Active", "5 kg"],
        ["0902", "2024-05-10", "1.234,50", "Active", "5 kg"],
        ["0903", "2024-05-10", "1,234.50", "Active", "5 kg"],
        ["0904", "2024-05-10", "€4,90", "Active", "5 kg"],
        ["0905", "2024-05-10", "$5.60", "Active", "5 kg"],
        ["0906", "2024-05-10", "9 %", "Active", "5 kg"],
    ])
    config = ProfilingConfig(semantic_overrides={"category": "category"})
    report = profile_dataset(source, config)
    for category in (
        "invalid_date", "ambiguous_date", "date_formats", "mixed_data_types", "numeric_abbreviation",
        "separator_formats", "currency_formats", "percentage_formats", "measurement_units",
        "iqr_outlier", "z_score_outlier", "skewed_distribution", "category_representation",
        "category_spelling_candidate", "abbreviation_variants",
    ):
        assert issues(report, category), category
    assert report.columns[0].inferred_type == "identifier"
    assert report.columns[2].statistics["max"] == 40000


def test_json_correlations_and_small_samples(tmp_path):
    source_path, source = dataset(tmp_path, ["x", "y", "fixed"], [
        ["1", "2", "8"], ["2", "4", "8"], ["3", "6", "8"],
    ])
    report = profile_dataset(source, ProfilingConfig(correlation=True))
    assert report.correlation["c1"]["c2"] == pytest.approx(1)
    assert report.columns[2].statistics["variance"] == 0
    assert issues(report, "constant_column")
    assert not issues(report, "iqr_outlier")
    assert not issues(report, "z_score_outlier")
    destination = tmp_path / "report.json"
    report.export_json(destination)
    assert ProfileReport.model_validate_json(destination.read_bytes()) == report
    with pytest.raises(FileExistsError):
        report.export_json(destination)
    with pytest.raises(ValueError):
        report.export_json(source_path)


def test_xlsx_null_and_numeric_sensitive_values(tmp_path):
    path = tmp_path / "data.xlsx"
    workbook = Workbook()
    workbook.active.append(["reference", "optional"])
    workbook.active.append([123456, None])
    workbook.active.append([123457, "present"])
    workbook.save(path)
    config = ProfilingConfig(sensitive_patterns={"government_identifier": r"12345\d"})
    report = profile_dataset(load_dataset(path), config)
    assert report.columns[0].sensitive
    assert report.columns[0].statistics == {}
    assert issues(report, "null_value")[0].column_id == "c2"
    assert "123456" not in report.model_dump_json()
