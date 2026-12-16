"""CNMV parsers, link/zip helpers and the store build, on tiny fixture files."""

import datetime as dt
import importlib.util
import io
import sqlite3
import zipfile
from pathlib import Path

import cnmv_fixtures as fx

from portfolio_builder.funddata import cnmv_site, cnmv_xml

ROOT = Path(__file__).resolve().parents[1]


def _build_module():
    spec = importlib.util.spec_from_file_location("build_store", ROOT / "scripts/build_store.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _zip(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


def test_registro_hierarchy():
    period, funds = cnmv_xml.parse_registro(fx.registro())
    assert period == "202512"
    f = funds[0]
    assert f["fund_id"] == "FI-9" and f["manager_group"] == "GRUPO UNO" and not f["etf"]
    assert [k["isin"] for k in f["subfunds"][0]["classes"]] == ["ES0000000001", "ES0000000002"]
    assert funds[1]["etf"] is True


def test_mens_dates_blank_days_and_month_end_values():
    period, rows = cnmv_xml.parse_mens(fx.mens())
    rows = list(rows)
    r = rows[0]
    assert [d.day for d, _ in r["navs"]] == [1, 2, 5, 6, 7, 8]  # blank day 3 skipped
    assert r["navs"][0] == (dt.date(2025, 12, 1), 10.0)
    assert r["aum"] == 12000000.5 and r["holders"] == 7  # last value of the month


def test_mens_skips_impossible_dates():
    _, rows = cnmv_xml.parse_mens(fx.mens(period="202502", days=(27, 28, 29, 30, 31)))
    assert [d.day for d, _ in next(iter(rows))["navs"]] == [27, 28]


def test_trim_category_fees_and_quarters():
    _, rows = cnmv_xml.parse_trim(fx.trim())
    a = rows[0]
    assert a["category"] == "Renta Fija Euro" and a["exit_fee_max"] == 1.0
    assert (a["ter_q0"], a["ter_q3"], a["ter_12m"]) == (0.26, 0.25, 1.03)  # 0.26+0.26+0.26+0.25
    assert a["mgmt_fee_period"] == 0.50
    assert (a["ret_q0"], a["ret_q3"], a["vol_q1"]) == (0.19, 0.30, 1.16)
    idx = rows[1]
    assert idx["category"] is None and "índice" in idx["fund_type"] and idx["ter_12m"] is None


def test_links_and_zip_period():
    page = (
        '<a href="/webservices/verdocumento/ver?e=AAA"></a><a href="/x.pdf">x</a>'
        '<a href="https://www.cnmv.es/webservices/verdocumento/ver?e=BBB"></a>'
        '<a href="/webservices/verdocumento/ver?e=AAA"></a>'
    )
    assert cnmv_site.parse_links(page) == [
        "https://www.cnmv.es/webservices/verdocumento/ver?e=AAA",
        "https://www.cnmv.es/webservices/verdocumento/ver?e=BBB",
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("FONDREGISTRO_202512.xml", b"x")
        z.writestr("FONDMENS_202512.xml", b"x")
    assert cnmv_site.zip_period(buf.getvalue()) == "202512"
    assert cnmv_site.zip_period(b"<html>") is None


def test_build_store_end_to_end(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    _zip(
        raw / "202511.zip",
        {
            "FONDREGISTRO_202511.xml": fx.registro("202511"),
            "FONDMENS_202511.xml": fx.mens("202511", days=(27, 28, 29, 30)),
        },
    )
    _zip(
        raw / "202512.zip",
        {
            "FONDREGISTRO_202512.xml": fx.registro(),
            "FONDMENS_202512.xml": fx.mens(),
            "FONDTRIM_202512.xml": fx.trim(),
        },
    )
    db = tmp_path / "funds.sqlite"
    build = _build_module()
    build.build(raw, db)
    build.build(raw, db)  # second run: nothing new, no duplicates
    con = sqlite3.connect(db)
    q = lambda s: con.execute(s).fetchall()  # noqa: E731
    assert q("SELECT count(*) FROM funds") == [(2,)]
    assert q("SELECT last_seen FROM funds WHERE fund_id='FI-9'") == [("202512",)]
    # Nov: 27, 28 weekdays (29, 30 weekend). Dec: 1, 2, 5, 8 weekdays (6, 7 weekend). Per class.
    assert q("SELECT count(*) FROM nav WHERE isin='ES0000000001'") == [(6,)]
    assert q("SELECT count(*) FROM nav WHERE date IN ('2025-12-06','2025-12-07')") == [(0,)]
    assert q("SELECT category, fund_type FROM subfunds WHERE subfund_id='FI-9-0'") == [
        ("Renta Fija Euro", "Otros")
    ]
    assert q(
        "SELECT ter_12m, currency FROM class_facts JOIN share_classes USING (isin) "
        "WHERE isin='ES0000000001'"
    ) == [(1.03, "EUR")]
    assert q("SELECT count(*) FROM class_month") == [(4,)]
    assert q("SELECT count(*) FROM loaded_files") == [(2,)]
