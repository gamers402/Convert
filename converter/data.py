"""Spreadsheets and structured data."""

from __future__ import annotations

import csv
import datetime
import html
import io
import json
import math
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from . import documents
from .core import ConvertError, Job, check_office_file, read_text

SHEETS = {"csv", "tsv", "xlsx", "xls"}
TREES = {"json", "jsonl", "yaml", "toml", "xml"}
INPUTS = SHEETS | TREES
OUTPUTS = ["xlsx", "csv", "json", "tsv", "xml", "yaml", "toml", "jsonl", "html", "md", "pdf"]


def targets(ext: str, path: Path) -> dict[str, list[str]]:
    # Going from xls to xlsx is a real conversion, everything else skips its own type.
    return {"Popular": [t for t in OUTPUTS if t != ext]}


def convert(job: Job):
    if job.ext == "xlsx":
        check_office_file(job.src)
    if job.ext in {"xls", "xlsx"} and job.target == "pdf" and documents.find_libreoffice():
        return documents.with_libreoffice(job)
    if job.ext in SHEETS:
        sheets = read_sheets(job)
        if job.target in TREES:
            tables = {name: to_records(rows) for name, rows in sheets.items()}
            return write_tree(job, next(iter(tables.values())) if len(tables) == 1 else tables)
        return write_sheets(job, sheets)
    tree = read_tree(job)
    if job.target in TREES:
        return write_tree(job, tree)
    write_sheets(job, {"Sheet1": to_rows(tree)})


# --- reading ----------------------------------------------------------------


def read_sheets(job: Job) -> dict[str, list[list]]:
    try:
        if job.ext == "xlsx":
            import openpyxl

            book = openpyxl.load_workbook(job.src, read_only=True, data_only=True)
            sheets = {ws.title: [list(row) for row in ws.iter_rows(values_only=True)] for ws in book.worksheets}
            book.close()
        elif job.ext == "xls":
            import xlrd

            book = xlrd.open_workbook(str(job.src))
            sheets = {ws.name: [read_xls_row(book, ws, r) for r in range(ws.nrows)] for ws in book.sheets()}
        else:
            sheets = {"Sheet1": read_csv(read_text(job.src), job.ext)}
    except ConvertError:
        raise
    except Exception as error:
        raise ConvertError("Couldn't read this spreadsheet.", str(error)) from error
    sheets = {name: trim(rows) for name, rows in sheets.items()}
    return {name: rows for name, rows in sheets.items() if rows} or {"Sheet1": []}


def read_xls_row(book, sheet, index: int) -> list:
    import xlrd

    row = []
    for cell in sheet.row(index):
        value = cell.value
        if cell.ctype == xlrd.XL_CELL_DATE:
            value = xlrd.xldate_as_datetime(value, book.datemode)
        elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
            value = bool(value)
        elif cell.ctype == xlrd.XL_CELL_NUMBER and value == int(value):
            value = int(value)
        elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
            value = None
        row.append(value)
    return row


def read_csv(text: str, ext: str) -> list[list]:
    csv.field_size_limit(2**31 - 1)
    delimiter = "\t"
    if ext == "csv":
        # Excel writes semicolons in countries that use a decimal comma.
        first = text.split("\n", 1)[0]
        delimiter = max(",;\t|", key=first.count)
    return [[guess(cell) for cell in row] for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]


def guess(cell: str):
    """Turn text into a number only when nothing is lost: not for 007 or long card numbers."""
    if cell == "":
        return None
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})", cell):
        return int(cell) if cell != "-0" else cell
    if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+", cell) and repr(float(cell)) == cell:
        return float(cell)
    return cell


def trim(rows: list[list]) -> list[list]:
    """Drop the empty rows and columns spreadsheets like to leave at the end."""
    rows = [list(row) for row in rows]
    while rows and all(cell is None for cell in rows[-1]):
        rows.pop()
    width = max((i + 1 for row in rows for i, cell in enumerate(row) if cell is not None), default=0)
    return [(row + [None] * width)[:width] for row in rows]


def read_tree(job: Job):
    text = read_text(job.src)
    try:
        if job.ext == "json":
            return json.loads(text)
        if job.ext == "jsonl":
            return [json.loads(line) for line in text.splitlines() if line.strip()]
        if job.ext == "toml":
            return tomllib.loads(text)
        if job.ext == "yaml":
            import yaml

            documents_found = list(yaml.safe_load_all(text))
            return documents_found[0] if len(documents_found) == 1 else documents_found
        if re.search(r"<!ENTITY", text):
            raise ConvertError("This XML defines its own entities, which isn't supported.")
        root = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", text))
        return {plain_tag(root): from_xml(root)}
    except ConvertError:
        raise
    except Exception as error:
        raise ConvertError(f"This isn't valid {job.ext.upper()}: {error}") from error


def plain_tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def from_xml(element: ET.Element):
    result: dict = {f"@{key.rsplit('}', 1)[-1]}": value for key, value in element.attrib.items()}
    for child in element:
        name, value = plain_tag(child), from_xml(child)
        if name not in result:
            result[name] = value
        elif isinstance(result[name], list):
            result[name].append(value)
        else:
            result[name] = [result[name], value]
    text = (element.text or "").strip()
    if not result:
        return guess(text)
    if text:
        result["#text"] = text
    return result


# --- changing shape ---------------------------------------------------------


def to_records(rows: list[list]) -> list[dict]:
    if not rows:
        return []
    names: list[str] = []
    for number, cell in enumerate(rows[0], 1):
        name = base = str(simple(cell)) if cell is not None else f"column{number}"
        copy = 2
        while name in names:
            name, copy = f"{base}_{copy}", copy + 1
        names.append(name)
    return [dict(zip(names, map(simple, row))) for row in rows[1:]]


def to_rows(tree) -> list[list]:
    """Find the table inside nested data and flatten it."""
    while isinstance(tree, dict):
        lists = [v for v in tree.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if len(lists) == 1:
            tree = lists[0]
        elif len(tree) == 1 and isinstance(next(iter(tree.values())), dict):
            tree = next(iter(tree.values()))
        else:
            tree = [tree]
    if not isinstance(tree, list):
        tree = [tree]
    if tree and all(isinstance(item, list) for item in tree):
        return [[flat(cell) for cell in row] for row in tree]
    records = [flatten_dict(item) if isinstance(item, dict) else {"value": flat(item)} for item in tree]
    names = list(dict.fromkeys(name for record in records for name in record))
    return [names, *([record.get(name) for name in names] for record in records)]


def flatten_dict(item: dict, prefix: str = "") -> dict:
    result = {}
    for key, value in item.items():
        if isinstance(value, dict) and value:
            result |= flatten_dict(value, f"{prefix}{key}.")
        else:
            result[f"{prefix}{key}"] = flat(value)
    return result


def flat(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return value


def simple(value):
    """Dates and other rich values, as something JSON and friends can hold."""
    if isinstance(value, datetime.datetime) and value.time() == datetime.time():
        return value.date().isoformat()
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, datetime.timedelta):
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): simple(v) for k, v in value.items()}
    if isinstance(value, list):
        return [simple(v) for v in value]
    return value


# --- writing ----------------------------------------------------------------


def write_sheets(job: Job, sheets: dict[str, list[list]]):
    if job.target == "xlsx":
        return write_xlsx(job.out, sheets)
    if job.target in {"csv", "tsv"}:
        if len(sheets) == 1:
            return write_csv(job.out, next(iter(sheets.values())), job.target)
        folder = job.pages_dir()
        for name, rows in sheets.items():
            write_csv(folder / f"{safe_name(name)}.{job.target}", rows, job.target)
        return
    page = job.scratch / "table.html"
    page.write_text(to_html(job.src.stem, sheets), "utf-8")
    if job.target == "html":
        job.out.write_bytes(page.read_bytes())
    elif job.target == "pdf":
        documents.web_page_to_pdf(job, page)
    else:
        documents.pandoc(job, page, "html")


def safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "Sheet"


def write_csv(out: Path, rows: list[list], kind: str):
    # The BOM is what makes Excel read accents and non-Latin text correctly.
    with open(out, "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter="\t" if kind == "tsv" else ",")
        writer.writerows([[simple(cell) for cell in row] for row in rows])


def write_xlsx(out: Path, sheets: dict[str, list[list]]):
    import openpyxl
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    book = openpyxl.Workbook(write_only=True)
    for name, rows in sheets.items():
        sheet = book.create_sheet(re.sub(r"[\[\]:*?/\\]", "_", name)[:31])
        for row in rows:
            cells = []
            for value in row:
                if isinstance(value, datetime.datetime) and value.tzinfo:
                    value = value.isoformat()
                if isinstance(value, str):
                    value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell = WriteOnlyCell(sheet, value)
                if isinstance(value, str):
                    cell.data_type = "s"  # text that starts with "=" must not become a live formula
                cells.append(cell)
            sheet.append(cells)
    book.save(out)


def to_html(title: str, sheets: dict[str, list[list]]) -> str:
    def show(value) -> str:
        return "" if value is None else html.escape(str(simple(value))).replace("\n", "<br>")

    parts = []
    for name, rows in sheets.items():
        if len(sheets) > 1:
            parts.append(f"<h2>{html.escape(name)}</h2>")
        if rows:
            head = "".join(f"<th>{show(cell)}</th>" for cell in rows[0])
            body = "".join("<tr>" + "".join(f"<td>{show(c)}</td>" for c in row) + "</tr>\n" for row in rows[1:])
            parts.append(f"<table><thead><tr>{head}</tr></thead>\n<tbody>\n{body}</tbody></table>")
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>
@page {{ size: A4 landscape; margin: 12mm }}
body {{ font: 13px "Segoe UI", system-ui, sans-serif }}
table {{ border-collapse: collapse }}
th, td {{ border: 1px solid #ccc; padding: 4px 8px; text-align: left; vertical-align: top }}
th {{ background: #f2f2f2 }}
</style></head><body>
{"".join(parts)}
</body></html>
"""


def write_tree(job: Job, tree):
    if job.target == "json":
        text = json.dumps(simple(tree), ensure_ascii=False, indent=2)
    elif job.target == "jsonl":
        items = tree if isinstance(tree, list) else [tree]
        text = "\n".join(json.dumps(simple(item), ensure_ascii=False) for item in items)
    elif job.target == "yaml":
        import yaml

        text = yaml.safe_dump(simple(tree), allow_unicode=True, sort_keys=False)
    elif job.target == "toml":
        import tomli_w

        table = tree if isinstance(tree, dict) else {"items": tree}
        text = tomli_w.dumps(drop_nulls(simple(table)))
    else:
        name, value = next(iter(tree.items())) if isinstance(tree, dict) and len(tree) == 1 else ("root", tree)
        if isinstance(value, list):
            name, value = "root", {name if name != "root" else "item": value}
        root = to_xml(name, simple(value))
        ET.indent(root)
        text = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, "unicode")
    job.out.write_text(text.rstrip("\n") + "\n", "utf-8")


def drop_nulls(value):
    """TOML has no way to write "nothing"."""
    if isinstance(value, dict):
        return {k: drop_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [drop_nulls(v) for v in value if v is not None]
    return value


def to_xml(name: str, value) -> ET.Element:
    tag = re.sub(r"[^\w.-]", "_", str(name))
    element = ET.Element(tag if re.match(r"[^\W\d]", tag) else f"_{tag}")
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "#text":
                element.text = str(child)
            elif key.startswith("@"):
                element.set(re.sub(r"[^\w.-]", "_", key[1:]) or "_", str(child))
            else:
                element.extend(to_xml(key, item) for item in (child if isinstance(child, list) else [child]))
    elif isinstance(value, list):
        element.extend(to_xml("item", item) for item in value)
    elif value is not None:
        text = str(value).lower() if isinstance(value, bool) else str(value)
        element.text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return element
