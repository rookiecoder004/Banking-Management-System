"""Idempotent demo data seeder for university presentation and testing."""

from .db import get_connection, init_db
from .security import hash_secret
from .services import (
    admin_decide_loan,
    apply_for_loan,
    create_fixed_deposit,
    deposit_funds,
    register_customer,
    transfer_funds,
    withdraw_funds,
)


def seed_demo_data(db_path=None) -> bool:
    """Populate initial demo users, accounts, transactions, loans, and FDs if DB is empty."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count > 0:
            return False

        with conn:
            conn.execute(
                """
                INSERT INTO users (
                    username, full_name, email, phone, address, role, password_hash, pin_hash
                )
                VALUES (?, ?, ?, ?, ?, 'admin', ?, ?)
                """,
                (
                    "admin",
                    "Bank Operations Manager",
                    "admin@aurora.bank",
                    "+1-555-0100",
                    "100 Reserve Plaza, Suite 400",
                    hash_secret("admin123"),
                    hash_secret("0000"),
                ),
            )
    finally:
        conn.close()

    # Fetch admin dict
    conn = get_connection(db_path)
    try:
        admin_row = conn.execute("SELECT * FROM users WHERE username = 'admin'").fetchone()
        admin_user = dict(admin_row)
    finally:
        conn.close()

    # Customer 1: Alice (active savings + checking + FD + active loan + transfer history)
    alice_res = register_customer(
        {
            "username": "alice",
            "full_name": "Alice Johnson",
            "email": "alice@university.edu",
            "phone": "+1-555-0142",
            "address": "42 Campus Drive, Apt 3B",
            "password": "alice123",
            "pin": "1234",
            "account_type": "savings",
            "initial_deposit": 12500.00,
        },
        db_path=db_path,
        auto_approve=True,
    )
    alice = alice_res["user"]
    alice_savings = alice_res["account"]

    # Give Alice a second active checking account
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO accounts (account_number, user_id, account_type, balance, interest_rate, status)
                VALUES (?, ?, 'checking', 3200.00, 0.005, 'active')
                """,
                ("BMS2000000102", alice["id"]),
            )
    finally:
        conn.close()

    # Customer 2: Bob (active savings)
    bob_res = register_customer(
        {
            "username": "bob",
            "full_name": "Bob Martinez",
            "email": "bob@university.edu",
            "phone": "+1-555-0188",
            "address": "18 Oakwood Ave",
            "password": "bob123",
            "pin": "4321",
            "account_type": "savings",
            "initial_deposit": 6400.00,
        },
        db_path=db_path,
        auto_approve=True,
    )
    bob = bob_res["user"]
    bob_savings = bob_res["account"]

    # Customer 3: Charlie (pending approval so admin approval queue is ready to demo)
    register_customer(
        {
            "username": "charlie",
            "full_name": "Charlie Patel",
            "email": "charlie@university.edu",
            "phone": "+1-555-0199",
            "address": "77 Maple Street",
            "password": "charlie123",
            "pin": "1111",
            "account_type": "checking",
            "initial_deposit": 1500.00,
        },
        db_path=db_path,
        auto_approve=False,
    )

    # Sample transactions
    deposit_funds(alice, alice_savings["id"], 2500.00, "Monthly Stipend Credit", db_path=db_path)
    withdraw_funds(alice, alice_savings["id"], 450.00, "1234", "Campus Bookstore Purchase", db_path=db_path)
    transfer_funds(
        alice,
        alice_savings["id"],
        bob_savings["account_number"],
        600.00,
        "1234",
        "Shared Project Hardware Split",
        db_path=db_path,
    )

    # Sample Fixed Deposit for Alice
    create_fixed_deposit(alice, alice_savings["id"], 3000.00, 12, "1234", db_path=db_path)

    # Sample active loan for Alice + pending loan for Bob
    alice_loan = apply_for_loan(
        alice,
        {
            "account_id": alice_savings["id"],
            "loan_type": "education",
            "principal": 5000.00,
            "tenure_months": 24,
            "purpose": "Final Year Tuition & Lab Equipment",
        },
        db_path=db_path,
    )
    admin_decide_loan(admin_user, alice_loan["id"], "approve", "Verified university enrollment", db_path=db_path)

    apply_for_loan(
        bob,
        {
            "account_id": bob_savings["id"],
            "loan_type": "vehicle",
            "principal": 8000.00,
            "tenure_months": 36,
            "purpose": "Commuter Motorcycle Purchase",
        },
        db_path=db_path,
    )

    return True
