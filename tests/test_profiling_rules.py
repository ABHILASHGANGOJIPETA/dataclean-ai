import pytest
from pydantic import ValidationError

from data_cleaning_agent.ingestion.loader import load_dataset
from data_cleaning_agent.profiling.configuration import ProfilingConfig
from data_cleaning_agent.profiling.engine import profile_dataset


def test_rule_engine_and_scoring(tmp_path):
    source = tmp_path / "source.csv"
    source.write_text(
        "id,state,qty,price,total,start_date,end_date\n"
        "a,active,2,4,8,2024-01-01,2024-01-02\n"
        "a,wrong,3,4,9,2024-01-03,2024-01-02\n"
        "c,,,4,12,2024-01-01,2024-01-02\n",
        encoding="utf-8",
    )
    reference = tmp_path / "reference.csv"
    reference.write_text("key,verified\nactive,4\n", encoding="utf-8")
    config = ProfilingConfig.model_validate({"rules": [
        {"kind": "required", "column": "state"},
        {"kind": "unique", "column": "id"},
        {"kind": "allowed", "column": "state", "values": ["active"]},
        {"kind": "regex", "column": "state", "pattern": "active"},
        {"kind": "range", "column": "qty", "maximum": 2},
        {"kind": "type", "column": "qty", "expected_type": "integer"},
        {"kind": "compare", "column": "start_date", "other_column": "end_date", "comparison": "date"},
        {"kind": "product", "column": "total", "other_column": "qty", "factor_column": "price"},
        {"kind": "reference", "column": "state", "reference": "lookup", "reference_column": "key"},
        {"kind": "accuracy", "column": "price", "reference": "lookup", "reference_column": "verified",
         "reference_key": "key", "key_column": "state"},
        {"kind": "range", "column": "price", "minimum": 7, "when": {"column": "state", "equals": "wrong"}},
    ]})
    report = profile_dataset(load_dataset(source), config, references={"lookup": load_dataset(reference)})
    assert {issue.category for issue in report.issues} >= {
        "rule_required", "rule_unique", "rule_regex", "rule_allowed", "rule_range",
        "rule_compare", "rule_product", "rule_reference",
    }
    assert report.quality["completeness"].assessed == 21
    assert report.quality["completeness"].violations == 2
    assert report.quality["uniqueness"].violations == 2
    assert report.quality["validity"].assessed == 5
    assert report.quality["validity"].violations == 3
    assert report.quality["consistency"].assessed == 5
    assert report.quality["consistency"].violations == 2
    assert report.quality["integrity"].score == 50
    assert report.quality["accuracy"].assessed == 1
    assert report.quality["accuracy"].score == 100
    assert report.overall_score == pytest.approx(sum(score.score for score in report.quality.values()) / 6, abs=.0001)


def test_unassessed_dimensions_and_explicit_weights(tmp_path):
    path = tmp_path / "sample.csv"
    path.write_text("x,y\n1,\n1,\n", encoding="utf-8")
    config = ProfilingConfig(weights={"completeness": 3, "uniqueness": 1, "accuracy": 10})
    report = profile_dataset(load_dataset(path), config)
    assert report.quality["accuracy"].score is None
    assert report.quality["validity"].score is None
    assert report.overall_score == 37.5


def test_regex_validation_and_ambiguous_header(tmp_path):
    with pytest.raises((ValueError, ValidationError)):
        ProfilingConfig.model_validate({"rules": [{"kind": "regex", "column": "a", "pattern": r"(a)\1"}]})
    path = tmp_path / "sample.csv"
    path.write_text("a,a\n1,x\n", encoding="utf-8")
    data = load_dataset(path)
    with pytest.raises(ValueError, match="ambiguous"):
        profile_dataset(data, ProfilingConfig(identifiers=("a",)))
    report = profile_dataset(data, ProfilingConfig(identifiers=("@c1",)))
    assert report.columns[0].inferred_type == "identifier"
