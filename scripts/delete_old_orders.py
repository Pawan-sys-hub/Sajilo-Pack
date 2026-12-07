"""Privacy clean-up: delete orders older than a number of days.

    python -m scripts.delete_old_orders --days 1095          # asks before deleting
    python -m scripts.delete_old_orders --days 1095 --yes    # no question (for cron)

Check with your accountant how long order/tax records must be kept
before choosing the number of days. Make a backup first.
"""

import argparse
import sys

from app import db, orders


def main() -> int:
    parser = argparse.ArgumentParser(description="Delete old orders (privacy).")
    parser.add_argument("--days", type=int, required=True, help="delete orders older than this many days")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args()
    if args.days < 30:
        print("Refusing: --days must be at least 30.")
        return 1

    ok, message = db.check_connection()
    print(message)
    if not ok:
        return 1
    with db.connect_direct() as conn:
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM orders WHERE created_at < now() - make_interval(days => %s)",
            (args.days,),
        ).fetchone()["n"]
        if not count:
            print("No orders that old. Nothing to delete.")
            return 0
        if not args.yes:
            answer = input(f"Delete {count} orders older than {args.days} days? Type 'yes': ")
            if answer.strip().lower() != "yes":
                print("Cancelled.")
                return 0
        deleted = orders.delete_older_than(conn, args.days)
    print(f"Deleted {deleted} orders (and their items).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
