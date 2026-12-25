"""Check relationships using disposable copies of the seven sample files."""

from shutil import copytree

import pandas as pd
import pytest

from supplypilot.compare import report, with_confirmed_b
from supplypilot.records import DATA, Scenario, load_scenarios
from supplypilot.sourcing import compare_sourcing_plans


@pytest.fixture
def sample(tmp_path):
    return copytree(DATA, tmp_path / "data")


def test_display_names_for_sample_ids():
    scenarios = load_scenarios()
    assert {key: s.product_name for key, s in scenarios.items()} == {
        "P001": "Sandwiches", "P002": "Croissants", "P003": "Muffins",
        "P004": "Bottled Juice", "P005": "Fruit Cups",
    }
    assert scenarios["P001"].cafe_names == {"C001": "Dallas", "C002": "Plano", "C003": "Allen"}
    assert scenarios["P001"].supplier_names == {"S001": "A", "S002": "B", "S003": "C", "S004": "D"}


@pytest.mark.parametrize("table, field", [
    ("products", "product_id"),
    ("cafes", "cafe_id"),
    ("suppliers", "supplier_id"),
    ("inventory", "lot_id"),
])
@pytest.mark.parametrize("invalid", ["", "  ", "duplicate"])
def test_blank_or_duplicate_id(sample, table, field, invalid):
    path = sample / f"{table}.csv"
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows.loc[1, field] = rows.loc[0, field] if invalid == "duplicate" else invalid
    rows.to_csv(path, index=False)
    with pytest.raises(ValueError, match=field if field != "lot_id" else "lot"):
        load_scenarios(sample)


@pytest.mark.parametrize("table, field, unknown", [
    ("demand", "product_id", "P999"),
    ("demand", "cafe_id", "C999"),
    ("inventory", "product_id", "P999"),
    ("inventory", "cafe_id", "C999"),
    ("routes", "source_cafe_id", "C999"),
    ("routes", "destination_cafe_id", "C999"),
    ("offers", "supplier_id", "S999"),
    ("offers", "product_id", "P999"),
    ("offers", "destination_cafe_id", "C999"),
])
@pytest.mark.parametrize("blank", [False, True])
def test_unknown_or_missing_reference(sample, table, field, unknown, blank):
    path = sample / f"{table}.csv"
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    rows.loc[0, field] = "" if blank else unknown
    rows.to_csv(path, index=False)
    with pytest.raises(ValueError, match=field if blank else unknown):
        load_scenarios(sample)


def test_changing_labels_leaves_every_decision_intact(sample):
    original = load_scenarios(sample)
    for table, field in (("products", "product_name"), ("cafes", "cafe_name"),
                         ("suppliers", "supplier_name")):
        path = sample / f"{table}.csv"
        rows = pd.read_csv(path, dtype=str, keep_default_na=False)
        rows[field] = "New " + rows[field]
        rows.to_csv(path, index=False)

    renamed = load_scenarios(sample)
    for product_id, scenario in original.items():
        expected = compare_sourcing_plans(scenario)
        changed = compare_sourcing_plans(renamed[product_id])
        assert changed == expected
        assert report(renamed[product_id], changed).startswith("New " + scenario.product_name)

    pending = renamed["P001"]
    assert "New B to New Dallas" in report(pending, compare_sourcing_plans(pending))
    confirmed = with_confirmed_b(pending)
    result = compare_sourcing_plans(confirmed)
    assert result == compare_sourcing_plans(with_confirmed_b(original["P001"]))
    assert "25 New B → New Dallas" in report(confirmed, result)
    assert "20 New Plano → New Dallas" in report(confirmed, result)
    assert next(o for o in pending.offers if o.supplier_id == "S002").fee_cents is None


def test_confirmation_targets_only_the_matching_product_supplier_and_cafe():
    scenarios = load_scenarios()
    with pytest.raises(ValueError):
        with_confirmed_b(scenarios["P004"])

    inputs = scenarios["P001"].model_dump()
    offer = next(o for o in inputs["offers"] if o["supplier_id"] == "S002")
    offer["destination_cafe_id"] = "C002"
    with pytest.raises(ValueError, match="Missing"):
        with_confirmed_b(Scenario(**inputs))
