"""SQLite database connection and schema initialization."""

import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "banking.db"

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    phone TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL CHECK(role IN ('customer', 'admin')) DEFAULT 'customer',
    password_hash TEXT NOT NULL,
    pin_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_number TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_type TEXT NOT NULL CHECK(account_type IN ('savings', 'checking')),
    balance REAL NOT NULL DEFAULT 0.0 CHECK(balance >= 0.0),
    interest_rate REAL NOT NULL DEFAULT 0.04,
    status TEXT NOT NULL CHECK(status IN ('pending', 'active', 'frozen', 'closed')) DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference_id TEXT NOT NULL,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    counterparty_account TEXT,
    tx_type TEXT NOT NULL CHECK(tx_type IN (
        'deposit', 'withdrawal', 'transfer_in', 'transfer_out',
        'interest', 'loan_disbursement', 'loan_repayment',
        'fd_open', 'fd_mature'
    )),
    amount REAL NOT NULL CHECK(amount > 0.0),
    balance_after REAL NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS loans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    loan_type TEXT NOT NULL CHECK(loan_type IN ('personal', 'education', 'home', 'vehicle')),
    principal REAL NOT NULL CHECK(principal > 0.0),
    annual_rate REAL NOT NULL CHECK(annual_rate >= 0.0),
    tenure_months INTEGER NOT NULL CHECK(tenure_months > 0),
    emi_amount REAL NOT NULL CHECK(emi_amount > 0.0),
    remaining_balance REAL NOT NULL CHECK(remaining_balance >= 0.0),
    purpose TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('pending', 'active', 'rejected', 'closed')) DEFAULT 'pending',
    admin_remark TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    approved_at TEXT
);

CREATE TABLE IF NOT EXISTS fixed_deposits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    principal REAL NOT NULL CHECK(principal > 0.0),
    annual_rate REAL NOT NULL CHECK(annual_rate > 0.0),
    tenure_months INTEGER NOT NULL CHECK(tenure_months > 0),
    maturity_amount REAL NOT NULL CHECK(maturity_amount > 0.0),
    status TEXT NOT NULL CHECK(status IN ('active', 'matured', 'broken')) DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    matures_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_tx_account ON transactions(account_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_loans_user ON loans(user_id);
CREATE INDEX IF NOT EXISTS idx_fd_user ON fixed_deposits(user_id);
"""


def get_connection(db_path=None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys and Row factory enabled."""
    path = str(db_path or DEFAULT_DB_PATH)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path=None) -> None:
    """Create all database tables and indexes if they do not exist."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
