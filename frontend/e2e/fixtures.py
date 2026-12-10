"""Build a synthetic multi-sheet workbook for the browser acceptance suite."""
from pathlib import Path
import sys

from openpyxl import Workbook

path = Path(sys.argv[1])
workbook = Workbook()
if "--low-risk" in sys.argv:
    source = workbook.active
    source.title = "Text cleanup"
    source.append(["asset", "description"])
    for index in range(12):
        description = f"  Synthetic part {index}  " if index == 1 else f"Part {index}"
        source.append([f"A{index:03}", description])
    workbook.save(path)
    sys.exit(0)

reference = workbook.active
reference.title = "Reference"
reference.append(["Asset key", "Rate"])
reference.append(["a", 20])
reference.append(["b", 30])
reference.freeze_panes = "A2"
source = workbook.create_sheet("Assets")
source.append(["Asset key", "Entered rate", "Memo"])
source.append(["a", 10, "Reviewed"])
source.append(["b", 30, "Approved"])
source.freeze_panes = "B2"
workbook.save(path)
