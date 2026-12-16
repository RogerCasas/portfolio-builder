"""
Download side of the CNMV data (P5-M2).

PLAN
  1. The year page (…/descarga-informacion-individual.aspx?ejercicio=YYYY) lists one link per
     month, newest first, with NO text labels (the probe found empty labels), served by
     /webservices/verdocumento/ver?e=<token>.
  2. So we can't tell a file's month from its link: we download it, read the member names inside
     the zip (FONDMENS_202512.xml → 202512) and save it as data/raw/cnmv/202512.zip.
  3. A small index (url → period) lets re-runs skip files already downloaded.
"""

import html.parser
import io
import re
import zipfile

BASE = "https://www.cnmv.es"
YEAR_PAGE = BASE + "/portal/Publicaciones/descarga-informacion-individual.aspx?ejercicio={year}"
USER_AGENT = "Mozilla/5.0 (portfolio-builder; educational project)"


# GOAL:   find the document links on a year page.
# HOW:    HTMLParser keeps <a href> values that point to the CNMV document service.
# RESULT: absolute URLs in page order (newest month first), duplicates removed.
class _Links(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        if "verdocumento" in href.lower():
            url = href if href.startswith("http") else BASE + "/" + href.lstrip("/")
            if url not in self.urls:
                self.urls.append(url)


def parse_links(page_html: str) -> list[str]:
    p = _Links()
    p.feed(page_html)
    return p.urls


# GOAL:   know which month a downloaded zip describes.
# HOW:    member names end in _YYYYMM.xml; take the FONDMENS one (present every month).
# RESULT: 'YYYYMM', or None if the payload isn't a CNMV zip.
def zip_period(payload: bytes) -> str | None:
    if payload[:2] != b"PK":
        return None
    names = zipfile.ZipFile(io.BytesIO(payload)).namelist()
    for n in names:
        m = re.match(r"FONDMENS_(\d{6})\.xml$", n, re.I)
        if m:
            return m.group(1)
    return None
