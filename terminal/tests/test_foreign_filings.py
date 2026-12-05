import io
import zipfile

import pandas as pd
import pytest

from gterm.data import esef_source, ixbrl_report, sec_foreign
from gterm.data.base import DataSourceError

IX = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
      xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
      xmlns:ifrs-full="https://xbrl.ifrs.org/taxonomy/2023-03-23/ifrs-full" xmlns:iso4217="http://www.xbrl.org/2003/iso4217"
      xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<body><ix:header><ix:resources>
 <xbrli:context id="FY25"><xbrli:entity><xbrli:identifier scheme="http://standards.iso.org/iso/17442">LEI1</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="FY24"><xbrli:entity><xbrli:identifier scheme="x">LEI1</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:startDate>2024-01-01</xbrli:startDate><xbrli:endDate>2024-12-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="I25"><xbrli:entity><xbrli:identifier scheme="x">LEI1</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
 <xbrli:context id="H125"><xbrli:entity><xbrli:identifier scheme="x">LEI1</xbrli:identifier></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-06-30</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="SEP25"><xbrli:entity><xbrli:identifier scheme="x">LEI1</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis">ifrs-full:SeparateMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="SEG25"><xbrli:entity><xbrli:identifier scheme="x">LEI1</xbrli:identifier>
  <xbrli:segment><xbrldi:explicitMember dimension="ifrs-full:SegmentsAxis">x:AutomotiveMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
  <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:unit id="EUR"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>
</ix:resources></ix:header>
<p>Umsatzerlöse <ix:nonFraction name="ifrs-full:Revenue" contextRef="FY25" unitRef="EUR" decimals="-6" scale="6" format="ixt:num-comma-decimal">322.284,5</ix:nonFraction>
 Vorjahr <ix:nonFraction name="ifrs-full:Revenue" contextRef="FY24" unitRef="EUR" decimals="-6" scale="6" format="ixt:num-comma-decimal">324.656</ix:nonFraction></p>
<p>Ergebnis <ix:nonFraction name="ifrs-full:ProfitLoss" contextRef="FY25" unitRef="EUR" scale="6" format="ixt:num-dot-decimal" sign="-">1,234</ix:nonFraction></p>
<p>Halbjahr <ix:nonFraction name="ifrs-full:Revenue" contextRef="H125" unitRef="EUR" scale="6">158,000</ix:nonFraction></p>
<p>Einzelabschluss <ix:nonFraction name="ifrs-full:ProfitLoss" contextRef="SEP25" unitRef="EUR" scale="6">9,999</ix:nonFraction></p>
<p>Segment <ix:nonFraction name="ifrs-full:Revenue" contextRef="SEG25" unitRef="EUR" scale="6">250,000</ix:nonFraction></p>
<p>Bilanzsumme <ix:nonFraction name="ifrs-full:Assets" contextRef="I25" unitRef="EUR" scale="6" format="ixt:num-comma-decimal">632.918</ix:nonFraction>
 Dividende <ix:nonFraction name="ifrs-full:DividendsPaidClassifiedAsFinancingActivities" contextRef="FY25" unitRef="EUR" scale="6" format="ixt:fixed-zero">-</ix:nonFraction></p>
</body></html>""".encode()


def test_ixbrl_reads_group_annual_figures_with_formats_scale_and_sign():
    facts, ccys, info = ixbrl_report.parse(IX)
    end25, end24 = pd.Timestamp("2025-12-31"), pd.Timestamp("2024-12-31")
    assert facts[("Revenue", end25)] == pytest.approx(322_284.5e6)  # German 322.284,5 in millions
    assert facts[("Revenue", end24)] == pytest.approx(324_656e6)
    assert facts[("ProfitLoss", end25)] == pytest.approx(-1_234e6)  # sign="-", parent-only 9,999 skipped
    assert facts[("Assets", end25)] == pytest.approx(632_918e6)
    assert facts[("DividendsPaidClassifiedAsFinancingActivities", end25)] == 0.0
    assert ccys == {"EUR"} and info["years"] == [2024, 2025]
    stmts, notes, cols = esef_source.facts_to_statements(facts)
    assert stmts["income"].loc["revenue", end25] == pytest.approx(322_284.5e6)


def test_zip_package_and_saved_reports_combine(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("vw-2025/META-INF/reportPackage.json", "{}")
        z.writestr("vw-2025/reports/vw-2025-de.xhtml", IX)
    pages = ixbrl_report.html_from_upload("vw.zip", buf.getvalue())
    assert len(pages) == 1 and pages[0][0].endswith(".xhtml")
    facts, ccys, info = ixbrl_report.parse(pages[0][1])
    ixbrl_report.save("VOW3.DE", "vw.zip", facts, "EUR", info)
    got = ixbrl_report.statements_for("VOW3.DE")
    assert got is not None and got[2]["currency"] == "EUR" and got[2]["years"] == (2024, 2025)
    assert ixbrl_report.list_saved("VOW3.DE")[0]["report year"] == "2025"
    ixbrl_report.delete("VOW3.DE", "2025")
    assert ixbrl_report.statements_for("VOW3.DE") is None


def test_not_an_ixbrl_report():
    with pytest.raises(DataSourceError):
        ixbrl_report.parse(b"<html><body><p>Annual report 2025</p></body></html>")


# ---------------------------------------------------------------- SEC 20-F (IFRS)
def test_sec_ifrs_facts_annual_only_latest_filing_wins():
    cf = {"facts": {"ifrs-full": {
        "Revenue": {"units": {"EUR": [
            {"start": "2024-01-01", "end": "2024-12-31", "val": 34.0e9, "form": "20-F", "filed": "2025-02-20"},
            {"start": "2024-01-01", "end": "2024-12-31", "val": 34.2e9, "form": "20-F", "filed": "2026-02-20"},  # restated
            {"start": "2025-01-01", "end": "2025-12-31", "val": 36.8e9, "form": "20-F", "filed": "2026-02-20"},
            {"start": "2025-04-01", "end": "2025-06-30", "val": 9.0e9, "form": "6-K", "filed": "2025-07-20"}]}},
        "Assets": {"units": {"EUR": [{"end": "2025-12-31", "val": 75e9, "form": "20-F", "filed": "2026-02-20"},
                                     {"end": "2025-06-30", "val": 70e9, "form": "6-K", "filed": "2025-07-20"}]}},
        "DilutedEarningsLossPerShare": {"units": {"EUR/shares": [
            {"start": "2025-01-01", "end": "2025-12-31", "val": 6.1, "form": "20-F", "filed": "2026-02-20"}]}},
    }}}
    facts, ccy = sec_foreign.ifrs_facts(cf)
    assert ccy == "EUR"
    assert facts[("Revenue", pd.Timestamp("2024-12-31"))] == 34.2e9
    assert ("Revenue", pd.Timestamp("2025-06-30")) not in facts and ("Assets", pd.Timestamp("2025-06-30")) not in facts
    assert facts[("DilutedEarningsLossPerShare", pd.Timestamp("2025-12-31"))] == 6.1


def test_sec_filer_matching(monkeypatch):
    monkeypatch.setattr(sec_foreign, "filers", lambda ua: [
        {"ticker": "SAP", "cik": 1000184, "title": "SAP SE"},
        {"ticker": "NVS", "cik": 1114448, "title": "NOVARTIS AG"},
        {"ticker": "VLVLY", "cik": 1, "title": "VOLVO AB"},
        {"ticker": "PHG", "cik": 313216, "title": "KONINKLIJKE PHILIPS NV"}])
    assert sec_foreign.find_filer("SAP SE", "x@y")[1] == "SAP"
    assert sec_foreign.find_filer("Koninklijke Philips N.V.", "x@y")[1] == "PHG"
    with pytest.raises(DataSourceError):
        sec_foreign.find_filer("Volvo Car AB (publ.)", "x@y")  # a different company
    with pytest.raises(DataSourceError):
        sec_foreign.find_filer("Siemens Aktiengesellschaft", "x@y")
    with pytest.raises(DataSourceError):
        sec_foreign.ifrs_facts({"facts": {"us-gaap": {}}})
