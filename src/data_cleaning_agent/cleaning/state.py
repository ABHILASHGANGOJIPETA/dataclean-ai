"""Isolated working state and reversible, stable-ID patches."""
from dataclasses import dataclass, field
from hashlib import sha256
import pandas as pd

from ..ingestion.loader import Dataset
from ..profiling.values import raw_key


class CleaningError(ValueError):
    """A safe machine-readable failure code."""


@dataclass
class Patch:
    cells: dict[tuple[str, str], object] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    remove_rows: dict[str, str | None] = field(default_factory=dict)
    remove_columns: set[str] = field(default_factory=set)
    add_columns: dict[str, tuple[str, dict[str, object]]] = field(default_factory=dict)
    order: tuple[str, ...] | None = None
    flags: list[str] = field(default_factory=list)
    evidence: list[dict[str, str | None]] = field(default_factory=list)
    conflicts: int = 0

    def set_cell(self, state, row, column, value):
        if raw_key(state.frame.at[row, column]) != raw_key(value):
            self.cells[row, column] = value


class Working:
    def __init__(self, dataset: Dataset):
        self.metadata = dataset.metadata
        self.frame = dataset.frame.copy(deep=True)
        self.frame.index = list(dataset.row_ids)
        self.headers = dict(zip(dataset.column_ids, dataset.headers))
        self.formulas = {(dataset.row_ids[r], dataset.column_ids[c]) for r, c in dataset.formulas}
        self._revision = None

    def snapshot(self) -> Dataset:
        rows, columns = tuple(self.frame.index), tuple(self.frame.columns)
        row_positions = {row: position for position, row in enumerate(rows)}
        col_positions = {col: position for position, col in enumerate(columns)}
        formulas = tuple(sorted((row_positions[row], col_positions[col]) for row, col in self.formulas
                                if row in row_positions and col in col_positions))
        return Dataset(self.metadata.model_copy(update={"rows": len(rows), "columns": len(columns)}),
                       tuple(self.headers[col] for col in columns), self.frame.reset_index(drop=True).copy(deep=True),
                       rows, columns, formulas)

    def revision(self) -> str:
        if self._revision is not None:
            return self._revision
        digest = sha256(self.metadata.model_dump_json().encode())
        digest.update(repr(tuple(self.headers.items())).encode("utf-8", errors="backslashreplace"))
        digest.update(repr(sorted(self.formulas)).encode())
        for row in self.frame.itertuples(index=True, name=None):
            digest.update(repr(tuple(map(raw_key, row))).encode("utf-8", errors="backslashreplace"))
            digest.update(b"\n")
        self._revision = digest.hexdigest()
        return self._revision

    def apply(self, patch: Patch):
        remaining_rows = len(self.frame) - len(patch.remove_rows)
        remaining_cols = len(self.frame.columns) - len(patch.remove_columns)
        if min(remaining_rows, remaining_cols) < 1:
            raise CleaningError("dataset_would_be_empty")
        if any(cell in self.formulas for cell in patch.cells):
            raise CleaningError("formula_cells_are_read_only")
        if any(row in patch.remove_rows or col in patch.remove_columns for row, col in patch.cells):
            raise CleaningError("patch_writes_to_removed_cells")
        if (set(patch.add_columns) & set(self.frame.columns) or
                remaining_cols + len(patch.add_columns) > 256):
            raise CleaningError("invalid_added_columns")
        expected_order = (set(self.frame.columns) - patch.remove_columns) | set(patch.add_columns)
        if patch.order is not None and (set(patch.order) != expected_order or len(patch.order) != len(expected_order)):
            raise CleaningError("invalid_column_order")
        frame = self.frame.copy(deep=True)
        for (row, col), value in patch.cells.items():
            frame.at[row, col] = value
        if patch.remove_rows or patch.remove_columns:
            frame = frame.drop(index=list(patch.remove_rows), columns=list(patch.remove_columns))
        for column, (_, values) in patch.add_columns.items():
            if not values.keys() <= set(frame.index):
                raise CleaningError("invalid_added_column_rows")
            frame[column] = pd.Series((values.get(row) for row in frame.index), index=frame.index, dtype=object)
        if patch.order is not None:
            frame = frame.loc[:, list(patch.order)]
        headers = dict(self.headers)
        headers.update(patch.headers)
        headers.update({column: name for column, (name, _) in patch.add_columns.items()})
        self.frame = frame
        self._revision = None
        self.headers = {col: headers[col] for col in frame.columns}
        self.formulas = {(row, col) for row, col in self.formulas if row in frame.index and col in frame.columns}
