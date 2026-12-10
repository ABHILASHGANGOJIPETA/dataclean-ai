"""Bounded, read-only ingestion of CSV and XLSX source files."""
import codecs
import csv
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError, iterparse

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, ConfigDict


class IngestionError(ValueError):
    """A safe explanation of why a file could not be ingested."""


class SourceMetadata(BaseModel):
    model_config = ConfigDict(frozen=True)
    fingerprint: str
    file_type: str
    file_bytes: int
    rows: int
    columns: int
    sheet_index: int | None = None
    encoding: str | None = None
    delimiter: str | None = None


@dataclass(frozen=True)
class Dataset:
    metadata: SourceMetadata
    headers: tuple[object, ...]
    frame: pd.DataFrame
    row_ids: tuple[str, ...]
    column_ids: tuple[str, ...]
    formulas: tuple[tuple[int, int], ...]


def _source(path: Path, max_bytes: int) -> tuple[bytes, str]:
    suffix = path.suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise IngestionError("Supported file extensions are .csv and .xlsx.")
    if max_bytes < 1:
        raise IngestionError("The file size limit must be positive.")
    try:
        with path.open("rb") as stream:
            data = stream.read(max_bytes + 1)
    except OSError:
        raise IngestionError("The source file could not be read.") from None
    if not data or len(data) > max_bytes:
        raise IngestionError("The source is empty or exceeds the file size limit.")
    return data, suffix


def _decode(data: bytes) -> tuple[str, str]:
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        formats = ("utf-32",)
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        formats = ("utf-16",)
    elif data.startswith(codecs.BOM_UTF8):
        formats = ("utf-8-sig",)
    else:
        formats = ("utf-8", "cp1252")
    for encoding in formats:
        try:
            text = data.decode(encoding)
        except UnicodeError:
            continue
        if "\x00" not in text and text.strip():
            return text, encoding
    raise IngestionError("CSV is empty, binary, or uses an unsupported encoding.")


def _csv(data: bytes, delimiter: str | None):
    text, encoding = _decode(data)
    if delimiter is None:
        # Find a delimiter from the header first; body errors must not change the dialect.
        # Sniffer can misread single-column quoted text containing punctuation.
        first_record = text.split("\n", 1)[0].rstrip("\r")
        widths = {}
        for candidate in ",;\t|":
            try:
                widths[candidate] = len(next(csv.reader([first_record], delimiter=candidate, strict=True)))
            except csv.Error:
                continue
        delimiter = max(widths, key=widths.get) if widths else ","
        if widths and max(widths.values()) == 1:
            try:
                delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = ","
    if delimiter not in ",;\t|" or len(delimiter) != 1:
        raise IngestionError("Unsupported CSV delimiter.")
    return csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True), encoding, delimiter


def _workbook(data: bytes):
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 2048 or sum(entry.file_size for entry in entries) > 128 * 1024 * 1024:
                raise IngestionError("The XLSX archive exceeds expansion limits.")
            if any("vbaproject" in entry.filename.casefold() for entry in entries):
                raise IngestionError("Macro-enabled archives are unsupported.")
            # OOXML has no need for declarations that expand entities or load DTDs.
            for entry in entries:
                if entry.filename.lower().endswith((".xml", ".rels", ".vml")):
                    with archive.open(entry) as xml:
                        tail = b""
                        for chunk in iter(lambda: xml.read(65536), b""):
                            segment = tail + chunk.upper().replace(b"\x00", b"")
                            if b"<!DOCTYPE" in segment or b"<!ENTITY" in segment:
                                raise IngestionError("XML entity and DTD declarations are unsupported.")
                            tail = segment[-16:]
        return load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, ParseError, KeyError, TypeError, ValueError, OSError, RuntimeError):
        raise IngestionError("The workbook is malformed or unsupported.") from None


def discover_sheets(path: Path, *, max_bytes: int = 32 * 1024 * 1024) -> tuple[str, ...]:
    data, suffix = _source(path, max_bytes)
    if suffix != ".xlsx":
        raise IngestionError("Sheet discovery requires an XLSX workbook.")
    workbook = _workbook(data)
    try:
        return tuple(sheet.title for sheet in workbook.worksheets)
    finally:
        workbook.close()


def _read_csv(data: bytes, delimiter: str | None, max_rows: int, max_columns: int, max_cells: int | None):
    reader, encoding, delimiter = _csv(data, delimiter)
    try:
        headers = next(reader, [])
        if not headers or len(headers) > max_columns:
            raise IngestionError("CSV has no header or exceeds the column limit.")
        rows = []
        for row in reader:
            if len(rows) >= max_rows:
                raise IngestionError("CSV exceeds the row limit.")
            if max_cells is not None and (len(rows) + 1) * len(headers) > max_cells:
                raise IngestionError("CSV exceeds the cell limit.")
            if row and len(row) != len(headers):
                raise IngestionError(f"CSV record {len(rows) + 2} has the wrong number of fields.")
            rows.append(row or [""] * len(headers))
    except csv.Error:
        raise IngestionError("CSV contains malformed quoting or oversized fields.") from None
    return headers, rows, encoding, delimiter


def _read_xlsx(data: bytes, sheet: str | int, max_rows: int, max_columns: int):
    workbook = _workbook(data)
    try:
        sheets = workbook.worksheets
        if isinstance(sheet, str):
            index = next((i for i, tab in enumerate(sheets) if tab.title == sheet), -1)
        else:
            index = sheet
        if not 0 <= index < len(sheets):
            raise IngestionError("The selected worksheet does not exist.")
        tab = sheets[index]
        if (tab.max_column or 0) > max_columns or (tab.max_row or 0) > max_rows + 1:
            raise IngestionError("Worksheet exceeds the row or column limit.")
        # Bound iteration even if a workbook omits or misdeclares its dimensions.
        # Preflight the actual XML cell coordinates before OpenPyXL allocates a sparse row.
        with ZipFile(BytesIO(data)) as archive:
            with archive.open(tab._worksheet_path) as xml:
                parser = iterparse(xml, events=("start", "end"))
                _, root = next(parser)
                for event, node in parser:
                    if event == "start" and node.tag.endswith("}c"):
                        coordinate = node.get("r")
                        if coordinate:
                            row_index, column_index = coordinate_to_tuple(coordinate)
                            if row_index > max_rows + 1 or column_index > max_columns:
                                raise IngestionError("Worksheet exceeds the row or column limit.")
                    if event == "start" and node.tag.endswith("}row"):
                        if int(node.get("r", "0")) > max_rows + 1:
                            raise IngestionError("Worksheet exceeds the row limit.")
                    if event == "end" and node.tag.endswith("}row"):
                        root.clear()
        tab.reset_dimensions()
        iterator = tab.iter_rows()
        header_cells = next(iterator, ())
        headers = [cell.value for cell in header_cells]
        if len(headers) > max_columns:
            raise IngestionError("Worksheet exceeds the column limit.")
        rows, formulas = [], []
        width = len(headers)
        for cells in iterator:
            if len(rows) >= max_rows or len(cells) > max_columns:
                raise IngestionError("Worksheet exceeds the row or column limit.")
            width = max(width, len(cells))
            for position, cell in enumerate(cells):
                if cell.data_type == "f":
                    formulas.append((len(rows), position))
            rows.append([cell.value for cell in cells])
        headers.extend([None] * (width - len(headers)))
        return headers, [(row + [None] * (width - len(row))) for row in rows], index, formulas
    except (ParseError, ValueError, KeyError, OSError, TypeError, IndexError, OverflowError):
        raise IngestionError("The selected worksheet is malformed or exceeds its limits.") from None
    finally:
        workbook.close()


def load_dataset(
    path: Path, *, sheet: str | int = 0, delimiter: str | None = None,
    max_bytes: int = 32 * 1024 * 1024, max_rows: int = 100_000, max_columns: int = 256,
    max_cells: int | None = None,
) -> Dataset:
    """Keep CSV fields as text and Excel cells as OpenPyXL exposes them."""
    data, suffix = _source(path, max_bytes)
    encoding = selected_delimiter = sheet_index = None
    formulas = []
    if suffix == ".csv":
        headers, rows, encoding, selected_delimiter = _read_csv(data, delimiter, max_rows, max_columns, max_cells)
    else:
        headers, rows, sheet_index, formulas = _read_xlsx(data, sheet, max_rows, max_columns)
        if max_cells is not None and len(headers) * len(rows) > max_cells:
            raise IngestionError("Worksheet exceeds the cell limit.")
    if not headers or not rows:
        raise IngestionError("A dataset requires a header and at least one data row.")
    fingerprint = sha256(data).hexdigest()
    prefix = f"{fingerprint}:{sheet_index if sheet_index is not None else 'csv'}"
    column_ids = tuple(f"c{i + 1}" for i in range(len(headers)))
    metadata = SourceMetadata(
        fingerprint=fingerprint, file_type=suffix[1:], file_bytes=len(data), rows=len(rows),
        columns=len(headers), sheet_index=sheet_index, encoding=encoding, delimiter=selected_delimiter,
    )
    return Dataset(metadata, tuple(headers), pd.DataFrame(rows, columns=column_ids, dtype=object),
                   tuple(f"{prefix}:r{i + 2}" for i in range(len(rows))), column_ids, tuple(formulas))
