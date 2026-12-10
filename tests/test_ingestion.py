from hashlib import sha256

from zipfile import ZipFile

import pytest
from openpyxl import Workbook

from data_cleaning_agent.ingestion.loader import IngestionError, discover_sheets, load_dataset


@pytest.mark.parametrize(("encoding", "delimiter"), [
    ("utf-8", ","), ("utf-8-sig", ";"), ("utf-16", "\t"), ("cp1252", "|"),
])
def test_csv_round_trip(tmp_path, encoding, delimiter):
    path = tmp_path / "source.csv"
    path.write_bytes((f"id{delimiter}name{delimiter}name\n0007{delimiter}André{delimiter}\n").encode(encoding))
    before = path.read_bytes()
    first = load_dataset(path)
    second = load_dataset(path)
    assert first.headers == ("id", "name", "name")
    assert first.column_ids == ("c1", "c2", "c3")
    assert first.frame.iloc[0].tolist() == ["0007", "André", ""]
    assert first.row_ids == second.row_ids
    assert first.metadata.delimiter == delimiter
    assert first.metadata.fingerprint == sha256(before).hexdigest()
    assert path.read_bytes() == before


@pytest.mark.parametrize("contents", [b"", b"header\n", b"x,y\n1\n", b'x,y\n"unterminated,2', b"\x00\x01"])
def test_bad_csv(tmp_path, contents):
    path = tmp_path / "source.csv"
    path.write_bytes(contents)
    with pytest.raises(IngestionError):
        load_dataset(path)


def test_extension_limits_and_source_mutation(tmp_path):
    other = tmp_path / "source.xls"
    other.write_bytes(b"a\n1")
    with pytest.raises(IngestionError, match="extensions"):
        load_dataset(other)
    path = tmp_path / "source.csv"
    path.write_bytes(b"x\n1\n2")
    with pytest.raises(IngestionError, match="size"):
        load_dataset(path, max_bytes=4)
    with pytest.raises(IngestionError, match="row limit"):
        load_dataset(path, max_rows=1)
    first = load_dataset(path)
    path.write_bytes(b"x\n1\n3")
    assert first.row_ids[0] != load_dataset(path).row_ids[0]


def test_sheet_discovery_types_and_formula_preservation(tmp_path):
    path = tmp_path / "source.xlsx"
    book = Workbook()
    book.active.title = "First"
    book.active.append(["id"])
    book.active.append(["0001"])
    sheet = book.create_sheet("Selected")
    sheet.append(["id", None, "amount"])
    sheet.append(["0007", "=2+3", 37])
    sheet.append([None, None, 0])
    book.save(path)
    before = path.read_bytes()
    assert discover_sheets(path) == ("First", "Selected")
    result = load_dataset(path, sheet="Selected")
    assert result.headers == ("id", None, "amount")
    assert result.frame.iloc[0].tolist() == ["0007", "=2+3", 37]
    assert result.formulas == ((0, 1),)
    assert result.row_ids == load_dataset(path, sheet=1).row_ids
    assert result.row_ids != load_dataset(path, sheet=0).row_ids
    assert path.read_bytes() == before
    with pytest.raises(IngestionError):
        load_dataset(path, sheet="Missing")
    with pytest.raises(IngestionError):
        load_dataset(path, sheet=1, max_rows=1)


def test_malformed_xlsx(tmp_path):
    path = tmp_path / "source.xlsx"
    path.write_bytes(b"not a workbook")
    with pytest.raises(IngestionError):
        load_dataset(path)


@pytest.mark.parametrize(("entry", "contents"), [
    ("xl/vbaProject.bin", b"synthetic macro marker"),
    ("xl/worksheets/sheet1.xml", b"<!DOCTYPE x [<!ENTITY foo 'synthetic'>]><x/>"),
])
def test_untrusted_workbook_archive_is_rejected(tmp_path, entry, contents):
    path = tmp_path / "source.xlsx"
    with ZipFile(path, "w") as archive:
        archive.writestr(entry, contents)
    with pytest.raises(IngestionError, match="unsupported"):
        load_dataset(path)
