"""The first-party, national EIA-182 monthly series; not third-party spot quotes."""
from calendar import monthrange
from datetime import date
from decimal import Decimal
from html.parser import HTMLParser
import re

EIA_CRUDE_URL = "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?f=M&n=PET&s=F000000__3"
_TITLE = "U.S. Crude Oil First Purchase Price (Dollars per Barrel)"
_ABSENT = frozenset({"", ".", "-", "--", "NA", "W"})


class _History(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = []
        self.in_title = False
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        elif tag == "tr":
            self.row = []
            self.cell = None
        elif tag == "td" and self.row is not None:
            self.cell = (dict(attrs).get("class", "").upper(), [])

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.cell is not None:
            self.cell[1].append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "td" and self.cell is not None:
            cls, parts = self.cell
            self.row.append((cls, " ".join("".join(parts).split())))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row and self.row[0][0] == "B4" and re.fullmatch(r"(?:19|20)\d{2}", self.row[0][1]):
                self.rows.append(self.row)
            self.row = self.cell = None


def parse_eia_crude(html: str) -> tuple[tuple[date, Decimal], ...]:
    """End-of-period dates label monthly averages, never fixing timestamps."""
    if not isinstance(html, str) or not 0 < len(html) <= 600_000:
        raise ValueError("EIA response size is invalid.")
    page = _History()
    page.feed(html)
    page.close()
    if " ".join("".join(page.title).split()) != _TITLE or not page.rows:
        raise ValueError("EIA source did not return the identified monthly survey.")
    readings = {}
    for row in page.rows:
        if len(row) != 13 or any(cls != "B3" for cls, _ in row[1:]):
            raise ValueError("EIA monthly history changed its column layout.")
        year = int(row[0][1])
        for month, (_, raw) in enumerate(row[1:], 1):
            if raw in _ABSENT:
                continue
            if not re.fullmatch(r"\d{1,4}(?:\.\d{1,6})?", raw):
                raise ValueError("Unexpected monthly EIA value.")
            stamp = date(year, month, monthrange(year, month)[1])
            value = Decimal(raw)
            if stamp in readings and value != readings[stamp]:
                raise ValueError("Conflicting EIA survey observations.")
            readings[stamp] = value
    if not readings:
        raise ValueError("No EIA survey observations were returned.")
    return tuple(sorted(readings.items()))
