"""Application entry point for Aurora Banking Management System."""

import argparse
import os
from pathlib import Path

from bank.db import DEFAULT_DB_PATH, init_db
from bank.seed import seed_demo_data
from bank.server import BankingHTTPServer, BankingRequestHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Aurora Banking Management System.")
    parser.add_argument("--host", default="127.0.0.1", help="Host interface to bind (default: 127.0.0.1)")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8000")),
        help="TCP port to listen on (default: 8000)",
    )
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help="Path to SQLite database file (default: ./banking.db)",
    )
    parser.add_argument(
        "--no-seed",
        action="store_true",
        help="Do not seed demo data when creating a fresh database",
    )
    args = parser.parse_args()

    db_path = Path(args.db)
    init_db(db_path)
    if not args.no_seed:
        seeded = seed_demo_data(db_path)
        if seeded:
            print(f"[Aurora Bank] Seeded demo database at {db_path}")

    server = BankingHTTPServer((args.host, args.port), BankingRequestHandler, db_path=db_path)
    print(f"[Aurora Bank] Server running at http://{args.host}:{args.port}")
    print("[Aurora Bank] Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Aurora Bank] Shutting down cleanly...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
