import pandas as pd
import pytest

from gterm import pdf_statements as ps


def _pdf(pages):
    from fpdf import FPDF

    pdf = FPDF()
    for title, rows in pages:
        pdf.add_page()
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
        for r in rows:
            pdf.cell(0, 6, r, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


REPORT = _pdf([
    ("Chairman's letter", ["We had a good year. " * 20]),
    ("Consolidated statement of profit or loss", ["R'000 Group 2025 Group 2024", "Revenue 4 600 120 4 220 450",
                                                  "Profit before taxation 494 320 409 050", "Taxation (131 100) (110 400)",
                                                  "Owners of the parent 351 900 290 100"]),
    ("Consolidated statement of financial position", ["Total assets 3 103 500 2 884 600", "Equity attributable to owners 1 512 600 1 361 200",
                                                      "Non-controlling interests 48 300 40 100", "Total liabilities 1 542 600 1 483 300",
                                                      "Interest-bearing borrowings 520 000 560 000", "Lease liabilities 455 300 437 800"]),
    ("Consolidated statement of cash flows", ["Net cash from operating activities 687 900 606 900",
                                              "Purchase of property, plant and equipment (241 300) (210 800)",
                                              "Purchase of treasury shares (6 800) -"]),
])
AI_REPLY = {"company": "Mabula", "currency": "ZAR", "unit": "thousands", "years": ["2025-06-30", "2024-06-30"],
            "lines": {"revenue": {"2025-06-30": 4600120, "2024-06-30": 4220450}, "pretax_income": {"2025-06-30": 494320, "2024-06-30": 409050},
                      "tax_provision": {"2025-06-30": 131100, "2024-06-30": 110400}, "net_income": {"2025-06-30": 351900, "2024-06-30": 290100},
                      "total_assets": {"2025-06-30": 3103500, "2024-06-30": 2884600}, "total_equity": {"2025-06-30": 1512600, "2024-06-30": 1361200},
                      "minority_interest": {"2025-06-30": 48300, "2024-06-30": 40100}, "total_liabilities": {"2025-06-30": 1542600, "2024-06-30": 1483300},
                      "borrowings": {"2025-06-30": 520000, "2024-06-30": 560000}, "lease_liabilities": {"2025-06-30": 455300, "2024-06-30": 437800},
                      "operating_cash_flow": {"2025-06-30": 687900, "2024-06-30": 606900}, "capex": {"2025-06-30": -241300, "2024-06-30": -210800},
                      "buybacks": {"2025-06-30": -6800, "2024-06-30": 0}, "made_up_line": {"2025-06-30": 1}}}


def test_page_finder_skips_the_chairman():
    texts = ps.page_texts(REPORT)
    assert ps.pick_pages(texts) == [1, 2, 3]


def test_scanned_pdf_is_rejected():
    blank = _pdf([("", [])])
    with pytest.raises(ps.PdfStatementsError, match="scanned"):
        ps.page_texts(blank)


def test_number_variants_found_and_invented_numbers_flagged():
    texts = ps.page_texts(REPORT)
    assert ps.found_on(4600120, texts, [1]) == 2 and ps.found_on(-131100, texts, [1]) == 2  # "(131 100)"
    assert ps.found_on(4600121, texts, [0, 1, 2, 3]) is None
    assert ps.found_on(600120, texts, [1]) is None  # not a fragment of 4 600 120


def test_extraction_checks():
    texts = ps.page_texts(REPORT)
    reply = {**AI_REPLY, "lines": {**AI_REPLY["lines"], "revenue": {"2025-06-30": 4700120, "2024-06-30": 4220450}}}  # one misread
    ex = ps.to_extraction(reply, texts, [1, 2, 3])
    assert "made_up_line" not in ex.table.index
    assert pd.isna(ex.found.at["revenue", pd.Timestamp("2025-06-30")])  # misread -> flagged
    assert ex.found.at["buybacks", pd.Timestamp("2024-06-30")] == 4  # a dash (0) counts as found
    bs = [ok for ok, m in ex.checks if "assets" in m and m.startswith("2025")]
    assert bs == [True]  # balance sheet balances: 1 542 600 + 1 512 600 + 48 300 = 3 103 500
    assert not ex.checks[0][0]  # "N of M found" check fails because of the misread


def test_approved_record_to_statements(tmp_path, monkeypatch):
    from gterm.core import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    texts = ps.page_texts(REPORT)
    ex = ps.to_extraction(AI_REPLY, texts, [1, 2, 3])
    ps.approve("mbl.jo", ex, "report.pdf")
    rec = ps.load_approved("MBL.JO")
    assert rec["unit"] == "thousands" and ps.list_approved()[0]["symbol"] == "MBL.JO"
    st, notes = ps.to_statements(rec)
    d = pd.Timestamp("2025-06-30")
    assert st["income"].at["revenue", d] == 4_600_120_000  # thousands applied
    assert st["balance"].at["total_debt", d] == (520_000 + 455_300) * 1000  # borrowings + leases
    assert st["cashflow"].at["free_cash_flow", d] == (687_900 - 241_300) * 1000
    assert "approved by you" in notes[0]
    ps.delete_approved("MBL.JO")
    assert ps.load_approved("MBL.JO") is None


def test_registry_uses_pdf_when_no_other_statements(tmp_path, monkeypatch):
    import dataclasses
    from datetime import datetime, timezone

    from gterm.core import config
    from gterm.data import registry
    from gterm.data.base import DataSourceError, Fundamentals

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    ps.approve("DANGCEM.LG", dataclasses.replace(ps.to_extraction(AI_REPLY, ps.page_texts(REPORT), [1, 2, 3]), currency="NGN"), "r.pdf")
    empty = {"income": pd.DataFrame(), "balance": pd.DataFrame(), "cashflow": pd.DataFrame()}
    profile = Fundamentals("DANGCEM.LG", "Dangote Cement", "Basic Materials", "", "Nigeria", 500.0, "NGN", "NGN", 1.7e10, None, empty, [],
                           "yfinance", datetime.now(timezone.utc))

    class Src:
        def get_fundamentals(self, symbol, profile_only=False):
            return profile

    def no_statements(*a, **k):
        raise DataSourceError("yfinance has no financial statements")

    monkeypatch.setattr(registry, "_fundamentals_core", no_statements)
    monkeypatch.setattr(registry, "get_source", lambda name=None: Src())
    f = registry.fundamentals("DANGCEM.LG")
    assert f.financial_currency == "NGN" and f.statements["income"].shape[1] == 2 and "annual report PDF" in f.source


def test_side_by_side_numbers_resolved_by_the_other_year():
    texts = ["Owners of the parent 351 900 290 100\nTaxation (131 100) (110 400)\nRevenue 4 600 120 4 220 450"]
    assert ps.found_on(351900, texts, [0], [290100]) == 1 and ps.found_on(290100, texts, [0], [351900]) == 1
    assert ps.found_on(351900, texts, [0], [999999]) is None  # neighbour doesn't match -> ambiguous -> flagged
    assert ps.found_on(-131100, texts, [0], [-110400]) == 1
    assert ps.found_on(600120, texts, [0], [4220450]) is None  # fragment of 4 600 120
    assert ps.found_on(4600, texts, [0], [4220]) is None  # unit error (thousands dropped)


def test_pair_followed_by_company_columns():
    texts = ["Total assets 3 103 500 2 884 600 502 000 501 800"]
    assert ps.found_on(2884600, texts, [0], [3103500]) == 1 and ps.found_on(3103500, texts, [0], [2884600]) == 1
