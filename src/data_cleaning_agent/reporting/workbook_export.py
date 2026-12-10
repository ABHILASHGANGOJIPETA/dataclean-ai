"""Apply a validated dataset revision to its original worksheet."""
from bisect import bisect_left, bisect_right
from copy import copy
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import re
from threading import Lock
from warnings import catch_warnings, simplefilter
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, MergedCell
from openpyxl.cell.rich_text import CellRichText
from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from ..profiling.values import raw_key


class LayoutUnavailable(ValueError):
    """A safe, user-facing reason to use the standard table export."""


ROUND_TRIP = Lock()
IGNORED_PARTS = {"xl/sharedStrings.xml", "xl/calcChain.xml"}
UNSUPPORTED_PARTS = (
    "xl/activex/", "xl/embeddings/", "xl/controls/", "_xmlsignatures/", "xl/slicers/",
    "xl/slicercaches/", "xl/pivotcache/", "xl/pivottables/", "xl/querytables/",
    "xl/connections.xml", "xl/externallinks/", "customxml/", ".vml",
)
LAYOUT_NOTES = [
    "Excel may recalculate formulas on open. Cached formula results and exact ZIP serialization can change.",
]


def _parts(payload):
    with ZipFile(BytesIO(payload)) as archive:
        return set(archive.namelist())


def _formulas(book):
    return {(sheet.title, cell.coordinate): cell.value for sheet in book.worksheets
            for cell in sheet._cells.values() if cell.data_type == "f"}


def _formula_key(value):
    if isinstance(value, str):
        return value
    return type(value).__name__, tuple(vars(value).items())


def _workbook_layout(book):
    """Compare the written package with the checked in-memory layout before publication."""
    return (tuple(book.sheetnames), tuple((name, definition.attr_text) for name, definition in book.defined_names.items()), tuple(
        (tab.title, tab.sheet_state, tab.freeze_panes, tab.auto_filter.ref, str(tab.merged_cells),
         tuple((name, definition.attr_text) for name, definition in tab.defined_names.items()),
         tuple((table.name, table.ref, tuple(column.name for column in table.tableColumns),
                table.autoFilter.ref if table.autoFilter else None) for table in tab.tables.values()),
         tuple((item.type, str(item.sqref), item.formula1, item.formula2) for item in tab.data_validations.dataValidation),
         tuple((str(item.sqref), tuple((rule.type, tuple(rule.formula or ()))
                                     for rule in tab.conditional_formatting[item])) for item in tab.conditional_formatting),
         tuple((row, item.height, item.hidden) for row, item in sorted(tab.row_dimensions.items())),
         tuple((col, item.width, item.hidden) for col, item in sorted(tab.column_dimensions.items())),
         len(tab._charts), len(tab._images)) for tab in book.worksheets
    ))


def _set_value(cell, value):
    if isinstance(cell, MergedCell):
        raise LayoutUnavailable("An approved edit would write into a non-anchor cell of a merged range.")
    if cell.data_type == "f":
        raise LayoutUnavailable("An approved edit would overwrite an original formula.")
    if isinstance(cell.value, CellRichText):
        raise LayoutUnavailable("An approved edit would replace rich-text runs. Use Standard Table Format.")
    if raw_key(value)[1] is None:
        cell.value = None
    elif isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub(lambda match: f"\\u{ord(match[0]):04x}", value)
        cell.data_type = "s"
    elif isinstance(value, Decimal) and len(value.as_tuple().digits) > 15:
        cell.value = str(value)
        cell.data_type = "s"
    else:
        cell.value = value


def _row_range(reference, removed, *, strict=False):
    left, first, right, last = range_boundaries(reference)
    if None in (left, first, right, last):
        raise LayoutUnavailable("A whole-row or whole-column range requires manual layout review.")
    start_shift = bisect_left(removed, first)
    within = bisect_right(removed, last) - start_shift
    if within and strict:
        raise LayoutUnavailable("An approved row deletion intersects a merged range.")
    if within == last - first + 1:
        return None
    return f"{get_column_letter(left)}{first - start_shift}:{get_column_letter(right)}{last - start_shift - within}"


def _resize_rows(sheet, removed):
    ranges = {str(item): _row_range(str(item), removed, strict=True) for item in sheet.merged_cells.ranges}
    for old in ranges:
        # Keep merged placeholder styles by moving the cells and only replacing range coordinates.
        sheet.merged_cells.remove(old)
    for new in ranges.values():
        sheet.merged_cells.add(new)

    def move_filter(filter_):
        if filter_ is not None and (filter_.ref or filter_.sortState):
            if filter_.sortState:
                raise LayoutUnavailable("Stored filter sort ranges require manual review before deleting rows.")
            filter_.ref = _row_range(filter_.ref, removed)

    move_filter(sheet.auto_filter)
    for table in sheet.tables.values():
        if (table.totalsRowCount or table.totalsRowShown or table.sortState or table.headerRowCount != 1
                or any(column.calculatedColumnFormula or column.totalsRowFormula for column in table.tableColumns)):
            raise LayoutUnavailable("A table with totals, formulas, custom headers, or sorting requires manual review.")
        table.ref = _row_range(table.ref, removed)
        if not table.ref or range_boundaries(table.ref)[1] == range_boundaries(table.ref)[3]:
            raise LayoutUnavailable("An approved deletion would leave an Excel table without data rows.")
        move_filter(table.autoFilter)

    for validation in tuple(sheet.data_validations.dataValidation):
        safe_literal = r'(?:[+-]?\d+(?:\.\d+)?|"[^"]*")'
        if validation.type == "custom" or any(value is not None and not re.fullmatch(safe_literal, str(value))
                                               for value in (validation.formula1, validation.formula2)):
            raise LayoutUnavailable("Formula-based data validation needs manual review before shifting rows.")
        refs = [_row_range(str(area), removed) for area in validation.sqref.ranges]
        if any(refs):
            validation.sqref = " ".join(ref for ref in refs if ref)
        else:
            sheet.data_validations.dataValidation.remove(validation)

    conditional = ConditionalFormattingList()
    for item in sheet.conditional_formatting:
        rules = sheet.conditional_formatting[item]
        if any(any(not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", str(formula)) for formula in (rule.formula or []))
               or any(threshold.type == "formula" for item in (rule.colorScale, rule.dataBar, rule.iconSet) if item
                      for threshold in item.cfvo) for rule in rules):
            raise LayoutUnavailable("Formula-based conditional formatting needs manual review before shifting rows.")
        refs = [_row_range(str(area), removed) for area in item.sqref.ranges]
        if any(refs):
            for rule in rules:
                conditional.add(" ".join(ref for ref in refs if ref), rule)
    sheet.conditional_formatting = conditional

    if sheet.freeze_panes:
        _, first, _, _ = range_boundaries(sheet.freeze_panes)
        if bisect_left(removed, first):
            raise LayoutUnavailable("An approved deletion intersects the frozen rows.")
    if sheet.print_area or sheet.print_title_rows or sheet.row_breaks.brk:
        raise LayoutUnavailable("Print ranges or manual page breaks need review before shifting rows.")


def _remap_cells(sheet, row_map, col_map):
    cells = {}
    for (row, col), cell in sheet._cells.items():
        if row in row_map and col in col_map:
            cell.row, cell.column = row_map[row], col_map[col]
            if cell.hyperlink:
                cell.hyperlink.ref = cell.coordinate
            cells[cell.row, cell.column] = cell
    sheet._cells = cells
    sheet._current_row = max(row_map.values(), default=1)
    dimensions = [(row_map[key], dimension) for key, dimension in sheet.row_dimensions.items() if key in row_map]
    sheet.row_dimensions.clear()
    for row, dimension in dimensions:
        dimension.index = row
        sheet.row_dimensions[row] = dimension


def _remap_columns(sheet, columns):
    if (sheet.tables or sheet.auto_filter.ref or sheet.conditional_formatting or sheet.data_validations.dataValidation
            or sheet.merged_cells.ranges or sheet.freeze_panes or sheet.print_area or sheet.print_title_cols
            or sheet.col_breaks.brk):
        raise LayoutUnavailable("Column deletion or reordering affects workbook ranges that need manual review.")
    dims = []
    for key, dimension in sheet.column_dimensions.items():
        start = column_index_from_string(key)
        end = dimension.max or start
        if end != start:
            raise LayoutUnavailable("Grouped columns need manual review before shifting columns.")
        if start in columns:
            dims.append((columns[start], dimension))
    sheet.column_dimensions.clear()
    for col, dimension in dims:
        letter = get_column_letter(col)
        dimension.index, dimension.min, dimension.max = letter, col, col
        sheet.column_dimensions[letter] = dimension


def _table_headers(sheet, edited, formulas_or_names):
    for table in sheet.tables.values():
        left, row, right, _ = range_boundaries(table.ref)
        if not any((row, col) in edited for col in range(left, right + 1)):
            continue
        if formulas_or_names or any(column.calculatedColumnFormula or column.totalsRowFormula
                                    for column in table.tableColumns):
            raise LayoutUnavailable("Renaming an Excel table header may invalidate structured references.")
        names = [sheet.cell(row, col).value for col in range(left, right + 1)]
        if len(names) != len(table.tableColumns) or any(not isinstance(name, str) or not name.strip() for name in names):
            raise LayoutUnavailable("Table headers must remain nonempty text.")
        if len({name.casefold() for name in names}) != len(names):
            raise LayoutUnavailable("Table headers must remain unique.")
        for column, name in zip(table.tableColumns, names):
            column.name = name


def _apply(book, source, cleaned):
    sheet = book.worksheets[source.metadata.sheet_index]
    source_rows = {key: index for index, key in enumerate(source.row_ids, 2)}
    source_cols = {key: index for index, key in enumerate(source.column_ids, 1)}
    if not set(cleaned.row_ids) <= source_rows.keys():
        raise LayoutUnavailable("The cleaned row mapping does not match the original worksheet.")
    row_map = {1: 1, **{source_rows[key]: index for index, key in enumerate(cleaned.row_ids, 2)}}
    col_map = {source_cols[key]: index for index, key in enumerate(cleaned.column_ids, 1) if key in source_cols}
    removed = sorted(set(source_rows.values()) - row_map.keys())
    shifted_cols = len(col_map) != len(source_cols) or any(old != new for old, new in col_map.items())
    shifted_rows = bool(removed) or any(old != new for old, new in row_map.items())
    names = bool(book.defined_names or any(tab.defined_names for tab in book.worksheets))
    formulas = _formulas(book)
    if shifted_rows or shifted_cols:
        table_formulas = any(column.calculatedColumnFormula or column.totalsRowFormula
                             for tab in book.worksheets for table in tab.tables.values()
                             for column in table.tableColumns)
        if formulas or table_formulas or names or book.chartsheets or any(
            tab._charts or tab._images for tab in book.worksheets
        ):
            raise LayoutUnavailable("Moving worksheet coordinates could invalidate formulas, named ranges, charts, or images. Use Standard Table Format.")
        if any(cell.hyperlink and cell.hyperlink.location for tab in book.worksheets
               for cell in tab._cells.values()):
            raise LayoutUnavailable("Internal hyperlinks need manual review before worksheet coordinates can move.")
        if any(tab.conditional_formatting or tab.data_validations.dataValidation
               for tab in book.worksheets if tab is not sheet):
            raise LayoutUnavailable("Validation or conditional formatting on another worksheet may refer to the shifted data.")
        if any(old - bisect_left(removed, old) != new for old, new in row_map.items()):
            raise LayoutUnavailable("Reordering source rows requires manual workbook review.")
        if shifted_cols:
            _remap_columns(sheet, col_map)
        if shifted_rows:
            _resize_rows(sheet, removed)
        _remap_cells(sheet, row_map, col_map)

    original_values = {key: source.frame[key].tolist() for key in source.column_ids}
    source_formula_positions = set(source.formulas)
    cleaned_formula_positions = set(cleaned.formulas)
    edited_headers = set()
    for index, (key, label) in enumerate(zip(cleaned.column_ids, cleaned.headers), 1):
        original_column = source_cols.get(key)
        old_label = source.headers[original_column - 1] if original_column else None
        if not original_column or raw_key(label) != raw_key(old_label):
            _set_value(sheet.cell(1, index), label)
            edited_headers.add((1, index))
            if not original_column and index > 1:
                sheet.cell(1, index)._style = copy(sheet.cell(1, index - 1)._style)
    for index, (row, values) in enumerate(zip(cleaned.row_ids, cleaned.frame.itertuples(index=False, name=None)), 2):
        origin = source_rows[row] - 2
        for col, (key, value) in enumerate(zip(cleaned.column_ids, values), 1):
            before = original_values[key][origin] if key in original_values else None
            if key in original_values and (origin, source_cols[key] - 1) in source_formula_positions:
                if (index - 2, col - 1) not in cleaned_formula_positions or _formula_key(before) != _formula_key(value):
                    raise LayoutUnavailable("The cleaned revision changed an original formula.")
                continue
            if raw_key(before) != raw_key(value):
                _set_value(sheet.cell(index, col), value)
    _table_headers(sheet, edited_headers, bool(formulas or names))
    return shifted_rows, shifted_cols


def export_preserving_layout(source_path, original, cleaned, path):
    """Write exclusively after layout checks succeed. Return safe download notes."""
    payload = source_path.read_bytes()
    if sha256(payload).hexdigest() != original.metadata.fingerprint or cleaned.metadata.fingerprint != original.metadata.fingerprint:
        raise LayoutUnavailable("The source fingerprint no longer matches this run.")
    parts = _parts(payload)
    if any(fragment in part.casefold() for part in parts for fragment in UNSUPPORTED_PARTS):
        raise LayoutUnavailable("The workbook contains external links, legacy drawings, or unsupported embedded features.")
    result = BytesIO()
    with ROUND_TRIP, catch_warnings(record=True) as warnings:
        simplefilter("always", UserWarning)
        book = load_workbook(BytesIO(payload), data_only=False, keep_links=False, rich_text=True)
        try:
            formulas = {key: _formula_key(value) for key, value in _formulas(book).items()}
            shifted_rows, shifted_cols = _apply(book, original, cleaned)
            book.save(result)
            layout = _workbook_layout(book)
        finally:
            book.close()
        if any(issubclass(warning.category, UserWarning) for warning in warnings):
            raise LayoutUnavailable("OpenPyXL reported unsupported workbook content during the layout check.")
    output = result.getvalue()
    if parts - _parts(output) - IGNORED_PARTS:
        raise LayoutUnavailable("The workbook contains package parts that could not be preserved safely.")
    check = load_workbook(BytesIO(output), data_only=False, keep_links=False, rich_text=True)
    try:
        if _workbook_layout(check) != layout or (
            {key: _formula_key(value) for key, value in _formulas(check).items()} != formulas
        ):
            raise LayoutUnavailable("Workbook structure or original formulas changed during export.")
    finally:
        check.close()
    with path.open("xb") as stream:
        stream.write(output)
    notes = list(LAYOUT_NOTES)
    if set(cleaned.column_ids) - set(original.column_ids):
        notes.append("New columns are added to the selected sheet. Existing tables and charts retain their original column membership.")
    if shifted_rows or shifted_cols:
        notes.append("Original cell formatting and supported ranges were remapped to the remaining source records.")
    return notes
