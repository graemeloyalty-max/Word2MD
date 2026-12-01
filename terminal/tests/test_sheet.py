import pytest

from gterm import sheet as sh


def ev(grid, funcs=None):
    return sh.evaluate(grid, funcs)


def test_arithmetic_refs_ranges_and_functions():
    v = ev({"A1": "2", "A2": "3", "A3": "=A1+A2*2", "A4": "=SUM(A1:A3)", "A5": "=AVERAGE(A1:A2)", "A6": "=A1^3",
            "B1": "=ROUND(10/3, 2)", "B2": '=IF(A1<>2,"no","yes")', "B3": "=MAX(A1:A2)-MIN(A1:A2)", "B4": "=COUNT(A1:A6)",
            "B5": "=AND(A1>1, A2=3)", "B6": '="x" & "y"', "C1": "$A$1"})
    assert v["A3"] == 8 and v["A4"] == 13 and v["A5"] == 2.5 and v["A6"] == 8
    assert v["B1"] == 3.33 and v["B2"] == "yes" and v["B3"] == 1 and v["B4"] == 6
    assert v["B5"] is True and v["B6"] == "xy"


def test_text_cells_and_empty_refs():
    v = ev({"A1": "AAPL", "A2": "1,250.5", "A3": "=A2*2", "A4": "=Z99+1"})
    assert v["A1"] == "AAPL" and v["A2"] == 1250.5 and v["A3"] == 2501.0 and v["A4"] == 1.0


def test_errors_cycles_and_propagation():
    v = ev({"A1": "=A2+1", "A2": "=A1+1", "B1": "=1/0", "B2": "=B1*2", "C1": "=FOO(1)", "C2": "=(1+"})
    assert v["A1"] == "#CYCLE" and v["A2"] == "#CYCLE"
    assert v["B1"] == "#ERR: divide by zero" and v["B2"].startswith("#ERR: depends on B1")
    assert v["C1"].startswith("#ERR: unknown name") and v["C2"] == "#ERR: formula syntax"


@pytest.mark.parametrize("bad", ['=__import__("os")', "=A1.__class__", '=open("x")', "=[1,2]", "=(lambda: 1)()"])
def test_formulas_cannot_run_arbitrary_code(bad):
    assert str(ev({"A1": "1", "B1": bad})["B1"]).startswith("#ERR")


def test_data_functions_with_fakes_and_demo_data():
    v = ev({"A1": "AAPL", "B1": "=PRICE(A1)*2"}, {"PRICE": lambda s: 100.0 if s == "AAPL" else 0})
    assert v["B1"] == 200.0
    real = ev({"A1": "SAP.DE", "B1": "=PRICE(A1)", "C1": "=CCY(A1)", "D1": "=QUALITY(A1)", "E1": "=FX(\"EUR\",\"EUR\")",
               "F1": "=PRICE(\"^GSPC\")", "G1": "=DCF(\"JPM\")"}, sh.data_functions())  # tests run on the demo source
    assert real["B1"] > 0 and real["C1"] == "EUR" and 0 <= real["D1"] <= 100 and real["E1"] == 1.0
    assert real["F1"] > 0
    assert str(real["G1"]).startswith("#ERR")  # DCF refused for a bank


def test_grid_round_trip_and_storage():
    rows = [["a", "", "=1+1"], ["", "b"]]
    g = sh.to_grid(rows)
    assert g == {"A1": "a", "C1": "=1+1", "B2": "b"}
    assert sh.from_grid(g, 2, 3) == [["a", "", "=1+1"], ["", "b", ""]]
    assert sh.col_letters(27) == "AA" and sh.col_index("AA") == 27
    p = sh.save_sheet("my sheet!", g)
    assert "my_sheet" in sh.list_sheets()
    sh.delete_sheet("my_sheet")
    assert "my_sheet" not in sh.list_sheets()
    assert "Example: valuation screen" in sh.list_sheets()
