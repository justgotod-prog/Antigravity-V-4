from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_manual_extreme_setters_prompt_for_independently_editable_nifty_change():
    html = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    assert "function promptManualExtremeNiftyChange(label, currentValue, id)" in html
    assert "NIFTY change (points, shown in brackets)" in html
    assert "return { cancelled: true, value: null };" in html
    assert "return { cancelled: false, value: null };" in html

    for setter, field in (
        ("setSlotInvMaxManual", "invMaxNiftyChange"),
        ("setSlotInvMinManual", "invMinNiftyChange"),
        ("setSlotPctMaxManual", "pctMaxNiftyChange"),
        ("setSlotPctMinManual", "pctMinNiftyChange"),
    ):
        start = html.index(f"function {setter}(id)")
        end = html.find("\n  function ", start + 1)
        body = html[start:] if end < 0 else html[start:end]
        assert "promptManualExtremeNiftyChange(" in body
        assert f"slots[id].{field} = nifty.value;" in body
        assert "if (nifty.cancelled) return;" in body
        assert f"slots[id].{field} = currentNiftyChangeForManualCapture(id);" not in body


def test_all_dashboard_copies_are_synchronized_after_manual_bracket_edit():
    canonical = (ROOT / "templates" / "index.html").read_bytes()
    for relative in (
        "index.html",
        "web-app/templates/index.html",
        "android-app/app/src/main/assets/index.html",
    ):
        assert (ROOT / relative).read_bytes() == canonical
