from streamlit.testing.v1 import AppTest


def _app():
    return AppTest.from_file("app.py", default_timeout=180).run()


def test_app_runs_with_six_tabs_and_no_errors():
    at = _app()
    assert not at.exception and len(at.tabs) == 6


def test_headline_numbers_are_consistent_with_the_warehouse():
    at = _app()
    m = {x.label: x.value for x in at.metric}
    assert m["Rules"] == "20" and m["Failed"] == "0" and m["Quarantined records"] == "68"
    assert int(m["Passed"]) + int(m["Warnings"]) == 20


def test_sql_explorer_runs_a_select_and_blocks_a_drop():
    at = _app()
    at.tabs[4].button[0].click().run()
    assert not at.exception and not at.error
    at.tabs[4].text_area[0].set_value("DROP TABLE fact_procedure").run()
    at.tabs[4].button[0].click().run()
    assert any("SELECT" in e.value for e in at.error)
