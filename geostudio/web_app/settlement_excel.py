"""Compact, Excel-compatible XLSX settlement, generated in memory."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from math import fsum

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

DARK = "164D3A"
GREEN = "E7F2EA"
INK = "183C30"
HA = "0.0000"
BAND = PatternFill("solid", fgColor="F0F6F2")
NEGATIVE = PatternFill("solid", fgColor="FCE8E6")
NEGATIVE_FONT = Font(name="Calibri", color="9C2922")
TEXT_ALIGN = Alignment(vertical="center")
NUMBER_ALIGN = Alignment(horizontal="right", vertical="center")


def _text(cell, value):
    """Treat all MAP attributes as data, never formulas or hyperlinks."""
    cell.value = ILLEGAL_CHARACTERS_RE.sub("", str(value))[:32767]
    cell.data_type = "s"


def _sheet(ws, title, note, headers, widths, freeze):
    last = get_column_letter(len(headers))
    ws.merge_cells(f"A1:{last}1")
    _text(ws["A1"], title)
    ws["A1"].font = Font(name="Calibri", size=18, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor=DARK)
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 34
    ws.merge_cells(f"A2:{last}2")
    _text(ws["A2"], note)
    ws["A2"].font = Font(name="Calibri", size=11, color=INK)
    ws["A2"].fill = PatternFill("solid", fgColor=GREEN)
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
    ws.row_dimensions[2].height = 33
    for i, (head, width) in enumerate(zip(headers, widths), 1):
        cell = ws.cell(4, i)
        _text(cell, head)
        cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=DARK)
        cell.alignment = Alignment(horizontal="left", wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[4].height = 30
    ws.freeze_panes = freeze
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:4"


def _write_row(ws, row, values, area_columns, *, negative_column=None):
    """Write a plain, banded range; no OOXML structured-table parts."""
    for column, value in enumerate(values, 1):
        cell = ws.cell(row, column)
        if isinstance(value, str):
            _text(cell, value)
            cell.alignment = TEXT_ALIGN
        else:
            if value is not None:
                cell.value = value
            cell.alignment = NUMBER_ALIGN
        if column in area_columns:
            cell.number_format = HA
        if row % 2:
            cell.fill = BAND
        if (column == negative_column and value is not None and value < 0):
            cell.fill = NEGATIVE
            cell.font = NEGATIVE_FONT


def _finish(ws, columns, last_row):
    # A sheet-level AutoFilter is a standard feature of Excel without
    # tableParts, separate table XML, named table objects, or table styles.
    if last_row >= 5:
        ws.auto_filter.ref = f"A4:{get_column_letter(columns)}{last_row}"


def _ha(area):
    """Round the stored value, not just its display, to 0.0001 ha (1 m²)."""
    if area is None:
        return None
    value = (Decimal(str(area)) / Decimal(10000)).quantize(
        Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return float(value) if value else 0.0


def generate_xlsx(index, filename):
    """Two compact sheets with hectare values and independent source rows."""
    if not index.divisions:
        raise ValueError("Brak obiektów 5310 do eksportu Excel.")
    book = Workbook()
    summary = book.active
    summary.title = "Wydzielenia"
    details = book.create_sheet("Przecięcia")
    note = "Mapa: " + filename + " | Powierzchnie geometryczne w ha, zaokrąglone do 0,0001 ha."
    _sheet(summary, "Powierzchnie wydzieleń leśnych", note,
        ["A1 wydzielenia", "Pow. wydzielenia [ha]", "Suma przecięć [ha]",
         "Różnica [ha]", "Liczba działek"],
        [21, 25, 24, 21, 19], "B5")
    _sheet(details, "Wydzielenia na działkach", note,
        ["A1 wydzielenia", "Działka A2", "Pow. na działce [ha]", "Pow. wydzielenia [ha]"],
        [22, 23, 26, 27], "C5")
    positions = negative = missing_a1 = warned = 0
    total_areas, sums = [], []
    sr = dr = 4
    for division, pairs in index.division_reports():
        area = division.area
        subtotal = fsum(a for _, a in pairs) if area is not None else None
        difference = area-subtotal if area is not None else None
        missing_a1 += not bool(division.label)
        negative += difference is not None and difference < -.001
        if area is not None:
            total_areas.append(area)
            sums.append(subtotal)
        warned += bool(division.warnings)
        # Calculate all sums and differences from the original areas before
        # rounding; individual displayed rows may differ by 0.0001 ha.
        sr += 1
        label = division.label or "(brak A1)"
        _write_row(summary, sr, [label, _ha(area), _ha(subtotal), _ha(difference),
                   len(pairs) if area is not None else None], {2, 3, 4},
                   negative_column=4)
        positions += len(pairs)
        if not pairs:
            dr += 1
            _write_row(details, dr, [label, "—", None, _ha(area)], {3, 4})
        for parcel, part in pairs:
            dr += 1
            _write_row(details, dr, [label, parcel.label or "(brak A2)",
                       _ha(part), _ha(area)], {3, 4})
    missing_a2 = sum(not bool(p.label) for p in index.parcels)
    _finish(summary, 5, sr)
    _finish(details, 4, dr)
    book.properties.title = "GeoStudio — rozliczenie wydzieleń na działkach"
    output = BytesIO()
    book.save(output)
    book.close()
    # Keep the original, full-precision diagnostics for the save dialog.
    return output.getvalue(), {
        "parcels": len(index.parcels), "divisions": len(index.divisions),
        "positions": positions, "negativeRemainders": negative,
        "divisionAreaM2": fsum(total_areas), "intersectionAreaM2": fsum(sums),
        "remainderM2": fsum(total_areas)-fsum(sums),
        "invalidParcels": index.invalid_parcels, "invalidDivisions": index.invalid_divisions,
        "missingA1": missing_a1, "missingA2": missing_a2, "warnedDivisions": warned,
        "warnedParcels": sum(bool(p.warnings) for p in index.parcels),
    }
