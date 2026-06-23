from __future__ import annotations

import argparse
import getpass
import sys

from finance.services.budget import analyze_spending, estimate_monthly_income, generate_budgets, regenerate_budgets
from finance.services.budget import list_budgets
from finance.services.networth import format_cents


def _cmd_generate_budgets(args: argparse.Namespace) -> None:
    from finance.services.auth import unlock_vault

    password = args.password or getpass.getpass("Master password: ")
    key = unlock_vault(password).key
    if args.dry_run:
        analyses = analyze_spending(key, months=args.months)
        income = estimate_monthly_income(key, months=args.months)
        print("Suggested monthly budgets (from actual spending, not income):\n")
        for row in analyses:
            if row.peak_monthly_cents > 0 or row.avg_monthly_cents > 0:
                peak = format_cents(row.peak_monthly_cents)
                avg = format_cents(row.avg_monthly_cents)
                print(
                    f"  {row.name:<18} peak {peak}/mo  avg {avg}/mo  "
                    f"({row.months_with_data} month(s))"
                )
        if income.monthly_totals:
            print(
                f"\nEstimated take-home: {format_cents(income.avg_monthly_cents)}/mo "
                f"({len(income.monthly_totals)} month(s), bi-weekly pay handled per calendar month)"
            )
        return

    existing = list_budgets(key)
    if existing:
        changed = regenerate_budgets(key, months=args.months)
        action = "Updated"
    else:
        changed = generate_budgets(key, months=args.months)
        action = "Created"
    if not changed:
        print("No budgets changed (no spending data found).")
        return
    print(f"{action} {len(changed)} budget categories:\n")
    for budget in changed:
        print(f"  {budget.name:<18} {format_cents(budget.monthly_limit_cents)}/mo")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="vaultfi",
        description="VaultFi — secure terminal personal finance tracker",
    )
    parser.add_argument(
        "--version",
        action="version",
        version="%(prog)s 0.1.0",
    )
    subparsers = parser.add_subparsers(dest="command")

    budgets_parser = subparsers.add_parser(
        "budgets",
        help="Budget management commands",
    )
    budgets_sub = budgets_parser.add_subparsers(dest="budgets_command", required=True)

    generate_parser = budgets_sub.add_parser(
        "generate",
        help="Generate budget categories from transaction history",
    )
    generate_parser.add_argument(
        "--months",
        type=int,
        default=3,
        help="Months of spending history to analyze (default: 3)",
    )
    generate_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show suggested limits without saving",
    )
    generate_parser.add_argument(
        "--password",
        help="Master password (omit to prompt securely)",
    )
    generate_parser.set_defaults(func=_cmd_generate_budgets)

    args = parser.parse_args()

    try:
        if args.command == "budgets":
            args.func(args)
            return

        from finance.ui.app import run_app

        run_app()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()