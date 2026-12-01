"""Formatted XLSX settlement, generated entirely in memory."""
from __future__ import annotations

from io import BytesIO
from math import fsum

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils import get_column_letter
from openpyxl.formatting.rule import CellIsRule

DARK = "164D3A"
GREEN = "E7F2EA"
INK = "183C30"
M2 = '#,##0.000'
HA = '0.000000'


def _text(cell, value):
    """All MAP labels and UIDs are data, never Excel formulas or hyperlinks."""
    cell.value = ILLEGAL_CHARACTERS_RE.sub("", str(value))[:32767]
    cell.data_type = "s"


def _sheet(ws, title, note, headers, widths, formats):
    last = get_column_letter(len(headers))
    ws.merge_cells(f"A1:{last}1")
    _text(ws["A1"], title)
    ws["A1"].font = Font(name="Calibri", size=18, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor=DARK)
    ws["A1"].alignment = Alignment(vertical="center", indent=1)
    ws.row_dimensions[1].height = 34
    ws.merge_cells(f"A2:{last}2")
    _text(ws["A2"], note)
    ws["A2"].font = Font(name="Calibri", size=11, color=INK)
    ws["A2"].fill = PatternFill("solid", fgColor=GREEN)
    ws["A2"].alignment = Alignment(vertical="center", wrap_text=True, indent=1)
    ws.row_dimensions[2].height = 33
    for i, (head, width) in enumerate(zip(headers, widths), 1):
        cell = ws.cell(4, i)
        _text(cell, head)
        cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=DARK)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[4].height = 30
    ws.freeze_panes = "C5"
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:4"
    return formats


def _append(ws, values, formats):
    row = ws.max_row+1
    for column, value in enumerate(values, 1):
        cell = ws.cell(row, column)
        if isinstance(value, str):
            _text(cell, value)
            cell.alignment = Alignment(vertical="center")
        elif value is not None:
            cell.value = value
        if column in formats:
            cell.number_format = formats[column]
    return row


def _finish(ws, name, columns):
    if ws.max_row <= 4:
        return
    table = Table(displayName=name, ref=f"A4:{get_column_letter(columns)}{ws.max_row}")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium4", showFirstColumn=False,
                                          showLastColumn=False, showRowStripes=True,
                                          showColumnStripes=False)
    ws.add_table(table)


def _ha(area):
    return None if area is None else area/10000


def generate_xlsx(index, filename):
    """Two linked tables: every 5310 object and its actual parcel intersections."""
    if not index.divisions:
        raise ValueError("Brak obiektów 5310 do eksportu Excel.")
    book = Workbook()
    summary = book.active
    summary.title = "Wydzielenia"
    details = book.create_sheet("Przecięcia")
    note = "Mapa: " + filename + " | Pola geometryczne, bez korekty odwzorowania. ID f… rozróżnia obiekty o tym samym A1."
    sf = _sheet(summary, "Powierzchnie wydzieleń leśnych", note,
        ["A1 wydzielenia", "Pow. wydzielenia [ha]", "Pow. wydzielenia [m²]",
         "Suma przecięć [ha]", "Suma przecięć [m²]", "Różnica [ha]",
         "Różnica [m²]", "Liczba działek", "Obiekt 5310", "ID MAP 5310", "Uwagi"],
        [19, 23, 23, 23, 23, 19, 20, 17, 16, 42, 64],
        {2: HA, 3: M2, 4: HA, 5: M2, 6: HA, 7: M2, 8: '0'})
    df = _sheet(details, "Wydzielenia na działkach", note,
        ["A1 wydzielenia", "Działka A2", "Pow. na działce [ha]",
         "Pow. na działce [m²]", "Pow. wydzielenia [ha]", "Pow. wydzielenia [m²]",
         "Obiekt 5310", "Obiekt 5216", "ID MAP 5310", "ID MAP 5216", "Uwagi"],
        [19, 19, 23, 23, 23, 23, 16, 16, 42, 42, 68],
        {3: HA, 4: M2, 5: HA, 6: M2})
    positions = negative = missing_a1 = missing_a2 = warned = 0
    total_areas, sums = [], []
    for division, pairs in index.division_reports():
        area = division.area
        subtotal = fsum(a for _, a in pairs) if area is not None else None
        difference = area-subtotal if area is not None else None
        missing_a1 += not bool(division.label)
        negative += difference is not None and difference < -.001
        notes = index.notes(division, True)
        if area is not None:
            total_areas.append(area)
            sums.append(subtotal)
            if not pairs:
                notes = "; ".join(filter(None, (notes, "Brak przecięć")))
            if difference < -.001:
                notes = "; ".join(filter(None, (notes, "Suma przecięć większa od pola")))
        warned += bool(division.warnings)
        _append(summary, [division.label or "(brak A1)", _ha(area), area,
                          _ha(subtotal), subtotal, _ha(difference), difference,
                          len(pairs) if area is not None else None,
                          division.fid, division.uid, notes], sf)
        positions += len(pairs)
        if not pairs:
            _append(details, [division.label or "(brak A1)", "—", None, None,
                _ha(area), area, division.fid, "", division.uid, "", notes], df)
        for parcel, part in pairs:
            pair_notes = "; ".join(filter(None, (notes, index.notes(parcel, False))))
            _append(details, [division.label or "(brak A1)", parcel.label or "(brak A2)",
                _ha(part), part, _ha(area), area, division.fid, parcel.fid,
                division.uid, parcel.uid, pair_notes], df)
    missing_a2 = sum(not bool(p.label) for p in index.parcels)
    _finish(summary, "Wydzielenia5310", 11)
    _finish(details, "Przeciecia5310", 11)
    if summary.max_row > 4:
        summary.conditional_formatting.add(f"F5:G{summary.max_row}",
            CellIsRule(operator="lessThan", formula=["0"],
                       fill=PatternFill("solid", fgColor="FCE8E6"),
                       font=Font(color="9C2922")))
    info = book.create_sheet("Informacje")
    inf = _sheet(info, "Informacje o rozliczeniu", note, ["Parametr", "Wartość"],
                  [58, 110], {})
    info.freeze_panes = "A5"
    rows = [
        ("Liczba wydzieleń 5310", len(index.divisions)),
        ("Liczba działek 5216", len(index.parcels)),
        ("Liczba rzeczywistych przecięć", positions),
        ("Suma pól poprawnych wydzieleń [m²]", fsum(total_areas)),
        ("Suma przecięć [m²]", fsum(sums)),
        ("Różnica pola i sumy przecięć [m²]", fsum(total_areas)-fsum(sums)),
        ("Wydzielenia bez poprawnej geometrii", index.invalid_divisions),
        ("Działki bez poprawnej geometrii", index.invalid_parcels),
        ("Wydzielenia bez A1", missing_a1),
        ("Działki bez A2", missing_a2),
        ("Ujemne różnice wydzieleń (> 0,001 m²)", negative),
        ("Metoda", "Przecięcia 5310 × 5216; wszystkie obiekty z tych kodów, także bez A1/A2."),
        ("Dokładność", "Wartości liczbowe bez zaokrąglania VAL do całych m². Hektary = m² / 10 000."),
        ("Różnica", "Pole wydzielenia minus suma przecięć. Przy nakładających się działkach suma może przekroczyć pole."),
        ("Przecięcia", "Wiersz bez działki oznacza brak przecięcia lub nieprawidłową geometrię. Dotknięcie granic nie jest przecięciem powierzchniowym."),
        ("Identyfikacja", "f… = indeks obiektu w bieżącej mapie. Powtórzone A1/A2 nie są scalane."),
    ]
    for label, value in rows:
        row = _append(info, [label, value], inf)
        if isinstance(value, str):
            info.cell(row, 2).alignment = Alignment(wrap_text=True, vertical="center")
            info.row_dimensions[row].height = 30
        elif isinstance(value, float):
            info.cell(row, 2).number_format = M2
    _finish(info, "InformacjeRozliczenia", 2)
    book.properties.title = "GeoStudio — rozliczenie wydzieleń na działkach"
    output = BytesIO()
    book.save(output)
    book.close()
    return output.getvalue(), {
        "parcels": len(index.parcels), "divisions": len(index.divisions),
        "positions": positions, "negativeRemainders": negative,
        "divisionAreaM2": fsum(total_areas), "intersectionAreaM2": fsum(sums),
        "remainderM2": fsum(total_areas)-fsum(sums),
        "invalidParcels": index.invalid_parcels, "invalidDivisions": index.invalid_divisions,
        "missingA1": missing_a1, "missingA2": missing_a2, "warnedDivisions": warned,
        "warnedParcels": sum(bool(p.warnings) for p in index.parcels),
    }
