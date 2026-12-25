"""Run the local sourcing examples with no credentials or external services."""

import argparse

from supplypilot.compare import PRODUCT_ALIASES, SANDWICHES_ID, SUPPLIER_B_ID, report, with_confirmed_b
from supplypilot.records import load_scenarios
from supplypilot.sourcing import compare_sourcing_plans


def main() -> None:
    scenarios = load_scenarios()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product", nargs="?", default="sandwiches",
                        choices=[*PRODUCT_ALIASES, *scenarios, "all"])
    parser.add_argument("--confirm-b", action="store_true",
                        help="Replay B's example sandwich reply of 07:45 and $8 delivery")
    args = parser.parse_args()
    product_id = PRODUCT_ALIASES.get(args.product, args.product)
    if args.confirm_b and product_id not in (SANDWICHES_ID, "all"):
        parser.error("--confirm-b applies only to sandwiches")
    if product_id != "all" and product_id not in scenarios:
        parser.error(f"No scenario for {product_id}")
    selected = scenarios.values() if product_id == "all" else [scenarios[product_id]]
    print("Read-only estimates. Each product has its own example budget.")
    for scenario in selected:
        if args.confirm_b and scenario.product_id == SANDWICHES_ID:
            scenario = with_confirmed_b(scenario)
            supplier = scenario.supplier_names[SUPPLIER_B_ID]
            print(f"Using {supplier}’s simulated confirmation for {scenario.product_name.lower()}.")
        print()
        print(report(scenario, compare_sourcing_plans(scenario)))


if __name__ == "__main__":
    main()
