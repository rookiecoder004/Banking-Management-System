"""Core banking business logic backed by atomic SQLite transactions."""

import csv
import io
import math
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from .db import get_connection
from .security import expiry_timestamp, hash_secret, utc_now_str, verify_secret

LOAN_RATES = {
    "education": 0.075,
    "home": 0.085,
    "vehicle": 0.095,
    "personal": 0.115,
}

FD_RATES = {
    6: 0.060,
    12: 0.0675,
    24: 0.0725,
    36: 0.0775,
}

ACCOUNT_DEFAULT_RATES = {
    "savings": 0.04,
    "checking": 0.005,
}


class BankingError(Exception):
    """Base domain exception mapped to HTTP status codes."""

    status_code = 400


class ValidationError(BankingError):
    status_code = 400


class AuthError(BankingError):
    status_code = 401


class ForbiddenError(BankingError):
    status_code = 403


class NotFoundError(BankingError):
    status_code = 404


def _validate_amount(value: Any, field: str = "amount") -> float:
    try:
        amount = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid {field}.") from exc
    if not math.isfinite(amount) or amount <= 0:
        raise ValidationError(f"{field.capitalize()} must be greater than zero.")
    rounded = round(amount, 2)
    if rounded <= 0:
        raise ValidationError(f"{field.capitalize()} must be at least 0.01.")
    return rounded


def _require_non_empty(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValidationError(f"{field} is required.")
    return text


def _generate_account_number(conn: sqlite3.Connection) -> str:
    while True:
        digits = "".join(str(secrets.randbelow(10)) for _ in range(10))
        acc_no = f"BMS{digits}"
        row = conn.execute(
            "SELECT 1 FROM accounts WHERE account_number = ?", (acc_no,)
        ).fetchone()
        if row is None:
            return acc_no


def _generate_reference(prefix: str = "TXN") -> str:
    return f"{prefix}-{secrets.token_hex(5).upper()}"


def calculate_emi(principal: float, annual_rate: float, tenure_months: int) -> float:
    """Compute monthly EMI using standard reducing-balance amortization formula."""
    monthly_rate = annual_rate / 12.0
    if monthly_rate == 0:
        return round(principal / tenure_months, 2)
    factor = (1.0 + monthly_rate) ** tenure_months
    emi = principal * monthly_rate * factor / (factor - 1.0)
    return round(emi, 2)


def calculate_fd_maturity(principal: float, annual_rate: float, tenure_months: int) -> float:
    """Compute Fixed Deposit maturity with quarterly compounding."""
    years = tenure_months / 12.0
    maturity = principal * ((1.0 + annual_rate / 4.0) ** (4.0 * years))
    return round(maturity, 2)


def _log_audit(
    conn: sqlite3.Connection,
    actor_user_id: Optional[int],
    action: str,
    target_type: str,
    target_id: Any,
    details: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (actor_user_id, action, target_type, target_id, details)
        VALUES (?, ?, ?, ?, ?)
        """,
        (actor_user_id, action, target_type, str(target_id), details),
    )


def _record_transaction(
    conn: sqlite3.Connection,
    reference_id: str,
    account_id: int,
    tx_type: str,
    amount: float,
    balance_after: float,
    description: str,
    counterparty_account: Optional[str] = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO transactions (
            reference_id, account_id, counterparty_account,
            tx_type, amount, balance_after, description
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            reference_id,
            account_id,
            counterparty_account,
            tx_type,
            round(amount, 2),
            round(balance_after, 2),
            description,
        ),
    )
    return int(cur.lastrowid)


def _get_account_row(conn: sqlite3.Connection, account_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None:
        raise NotFoundError("Account not found.")
    return row


def _require_owned_active_account(
    conn: sqlite3.Connection,
    account_id: int,
    user: Dict[str, Any],
    allow_admin: bool = False,
) -> sqlite3.Row:
    acc = _get_account_row(conn, account_id)
    if acc["user_id"] != user["id"] and not (allow_admin and user["role"] == "admin"):
        raise ForbiddenError("You do not have access to this account.")
    if acc["status"] != "active":
        raise ValidationError(f"Account is currently '{acc['status']}' and cannot transact.")
    return acc


def _verify_user_pin(conn: sqlite3.Connection, user_id: int, pin: str) -> None:
    pin_str = str(pin or "").strip()
    if not pin_str:
        raise ValidationError("4-digit transaction PIN is required.")
    row = conn.execute("SELECT pin_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or not verify_secret(pin_str, row["pin_hash"]):
        raise AuthError("Invalid transaction PIN.")


def _serialize_user(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "email": row["email"],
        "phone": row["phone"],
        "address": row["address"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
    }


def _serialize_account(row: sqlite3.Row) -> Dict[str, Any]:
    data = dict(row)
    data["balance"] = round(float(data["balance"]), 2)
    data["interest_rate"] = float(data["interest_rate"])
    return data


# ---------- Authentication & Profile ----------

def register_customer(
    payload: Dict[str, Any],
    db_path=None,
    auto_approve: bool = False,
) -> Dict[str, Any]:
    username = _require_non_empty(payload.get("username"), "Username").lower()
    full_name = _require_non_empty(payload.get("full_name"), "Full name")
    email = _require_non_empty(payload.get("email"), "Email").lower()
    phone = _require_non_empty(payload.get("phone"), "Phone")
    address = str(payload.get("address") or "").strip()
    password = _require_non_empty(payload.get("password"), "Password")
    pin = _require_non_empty(payload.get("pin"), "Transaction PIN")
    account_type = str(payload.get("account_type") or "savings").lower()

    if len(password) < 6:
        raise ValidationError("Password must be at least 6 characters.")
    if not (pin.isdigit() and len(pin) == 4):
        raise ValidationError("Transaction PIN must be exactly 4 digits.")
    if account_type not in ACCOUNT_DEFAULT_RATES:
        raise ValidationError("Account type must be 'savings' or 'checking'.")

    initial_deposit = 0.0
    if payload.get("initial_deposit") not in (None, "", 0, "0"):
        initial_deposit = _validate_amount(payload.get("initial_deposit"), "initial deposit")

    conn = get_connection(db_path)
    try:
        with conn:
            existing = conn.execute(
                "SELECT 1 FROM users WHERE username = ? OR email = ?",
                (username, email),
            ).fetchone()
            if existing:
                raise ValidationError("Username or email is already registered.")

            cur = conn.execute(
                """
                INSERT INTO users (
                    username, full_name, email, phone, address, role, password_hash, pin_hash
                )
                VALUES (?, ?, ?, ?, ?, 'customer', ?, ?)
                """,
                (
                    username,
                    full_name,
                    email,
                    phone,
                    address,
                    hash_secret(password),
                    hash_secret(pin),
                ),
            )
            user_id = int(cur.lastrowid)
            acc_no = _generate_account_number(conn)
            status = "active" if auto_approve else "pending"
            rate = ACCOUNT_DEFAULT_RATES[account_type]

            acc_cur = conn.execute(
                """
                INSERT INTO accounts (account_number, user_id, account_type, balance, interest_rate, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (acc_no, user_id, account_type, initial_deposit, rate, status),
            )
            account_id = int(acc_cur.lastrowid)

            if initial_deposit > 0:
                _record_transaction(
                    conn,
                    _generate_reference("OPEN"),
                    account_id,
                    "deposit",
                    initial_deposit,
                    initial_deposit,
                    "Opening account deposit",
                )

            _log_audit(
                conn,
                user_id,
                "customer_registered",
                "user",
                user_id,
                f"Account {acc_no} created with status '{status}'",
            )

        user_row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        acc_row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return {
            "user": _serialize_user(user_row),
            "account": _serialize_account(acc_row),
        }
    finally:
        conn.close()


def login_user(identifier: str, password: str, db_path=None) -> Dict[str, Any]:
    ident = _require_non_empty(identifier, "Username or email").lower()
    pwd = _require_non_empty(password, "Password")

    conn = get_connection(db_path)
    try:
        user_row = conn.execute(
            "SELECT * FROM users WHERE username = ? OR email = ?",
            (ident, ident),
        ).fetchone()
        if user_row is None or not verify_secret(pwd, user_row["password_hash"]):
            raise AuthError("Invalid username/email or password.")
        if not user_row["is_active"]:
            raise ForbiddenError("This user account has been deactivated.")

        token = secrets.token_urlsafe(32)
        with conn:
            conn.execute(
                "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
                (token, user_row["id"], expiry_timestamp(24)),
            )
        return {"token": token, "user": _serialize_user(user_row)}
    finally:
        conn.close()


def logout_user(token: str, db_path=None) -> None:
    if not token:
        return
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
    finally:
        conn.close()


def get_user_by_token(token: Optional[str], db_path=None) -> Dict[str, Any]:
    if not token:
        raise AuthError("Authentication required.")
    conn = get_connection(db_path)
    try:
        now = utc_now_str()
        row = conn.execute(
            """
            SELECT u.*
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ? AND s.expires_at > ? AND u.is_active = 1
            """,
            (token, now),
        ).fetchone()
        if row is None:
            raise AuthError("Session expired or invalid. Please sign in again.")
        return _serialize_user(row)
    finally:
        conn.close()


def update_profile(user: Dict[str, Any], payload: Dict[str, Any], db_path=None) -> Dict[str, Any]:
    full_name = _require_non_empty(payload.get("full_name", user["full_name"]), "Full name")
    email = _require_non_empty(payload.get("email", user["email"]), "Email").lower()
    phone = _require_non_empty(payload.get("phone", user["phone"]), "Phone")
    address = str(payload.get("address", user["address"]) or "").strip()

    conn = get_connection(db_path)
    try:
        with conn:
            dup = conn.execute(
                "SELECT 1 FROM users WHERE email = ? AND id != ?",
                (email, user["id"]),
            ).fetchone()
            if dup:
                raise ValidationError("Another user already uses this email.")
            conn.execute(
                """
                UPDATE users
                SET full_name = ?, email = ?, phone = ?, address = ?
                WHERE id = ?
                """,
                (full_name, email, phone, address, user["id"]),
            )
            _log_audit(conn, user["id"], "profile_updated", "user", user["id"], "Updated contact details")
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        return _serialize_user(row)
    finally:
        conn.close()


def update_credentials(user: Dict[str, Any], payload: Dict[str, Any], db_path=None) -> None:
    current_password = _require_non_empty(payload.get("current_password"), "Current password")
    new_password = str(payload.get("new_password") or "").strip()
    new_pin = str(payload.get("new_pin") or "").strip()
    if not new_password and not new_pin:
        raise ValidationError("Provide a new password and/or a new 4-digit PIN.")

    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        if row is None or not verify_secret(current_password, row["password_hash"]):
            raise AuthError("Current password is incorrect.")

        pwd_hash = row["password_hash"]
        pin_hash = row["pin_hash"]
        if new_password:
            if len(new_password) < 6:
                raise ValidationError("New password must be at least 6 characters.")
            pwd_hash = hash_secret(new_password)
        if new_pin:
            if not (new_pin.isdigit() and len(new_pin) == 4):
                raise ValidationError("New PIN must be exactly 4 digits.")
            pin_hash = hash_secret(new_pin)

        with conn:
            conn.execute(
                "UPDATE users SET password_hash = ?, pin_hash = ? WHERE id = ?",
                (pwd_hash, pin_hash, user["id"]),
            )
            _log_audit(conn, user["id"], "credentials_updated", "user", user["id"], "Password/PIN changed")
    finally:
        conn.close()


# ---------- Customer Accounts & Core Transactions ----------

def list_user_accounts(user_id: int, db_path=None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM accounts WHERE user_id = ? ORDER BY created_at ASC",
            (user_id,),
        ).fetchall()
        return [_serialize_account(r) for r in rows]
    finally:
        conn.close()


def open_additional_account(
    user: Dict[str, Any],
    account_type: str,
    initial_deposit: Any = 0,
    db_path=None,
) -> Dict[str, Any]:
    acc_type = str(account_type or "").lower()
    if acc_type not in ACCOUNT_DEFAULT_RATES:
        raise ValidationError("Account type must be 'savings' or 'checking'.")
    deposit = 0.0
    if initial_deposit not in (None, "", 0, "0"):
        deposit = _validate_amount(initial_deposit, "initial deposit")

    conn = get_connection(db_path)
    try:
        with conn:
            acc_no = _generate_account_number(conn)
            cur = conn.execute(
                """
                INSERT INTO accounts (account_number, user_id, account_type, balance, interest_rate, status)
                VALUES (?, ?, ?, ?, ?, 'pending')
                """,
                (acc_no, user["id"], acc_type, deposit, ACCOUNT_DEFAULT_RATES[acc_type]),
            )
            acc_id = int(cur.lastrowid)
            if deposit > 0:
                _record_transaction(
                    conn,
                    _generate_reference("OPEN"),
                    acc_id,
                    "deposit",
                    deposit,
                    deposit,
                    "Opening account deposit (pending approval)",
                )
            _log_audit(conn, user["id"], "account_requested", "account", acc_id, f"{acc_type} ({acc_no})")
        row = _get_account_row(conn, acc_id)
        return _serialize_account(row)
    finally:
        conn.close()


def close_customer_account(user: Dict[str, Any], account_id: int, pin: str, db_path=None) -> Dict[str, Any]:
    conn = get_connection(db_path)
    try:
        with conn:
            _verify_user_pin(conn, user["id"], pin)
            acc = _get_account_row(conn, account_id)
            if acc["user_id"] != user["id"]:
                raise ForbiddenError("You do not own this account.")
            if acc["status"] == "closed":
                raise ValidationError("Account is already closed.")
            if round(float(acc["balance"]), 2) > 0:
                raise ValidationError("Withdraw or transfer remaining balance before closing the account.")
            open_loans = conn.execute(
                "SELECT 1 FROM loans WHERE account_id = ? AND status IN ('pending', 'active')",
                (account_id,),
            ).fetchone()
            if open_loans:
                raise ValidationError("Cannot close an account linked to pending or active loans.")
            open_fds = conn.execute(
                "SELECT 1 FROM fixed_deposits WHERE source_account_id = ? AND status = 'active'",
                (account_id,),
            ).fetchone()
            if open_fds:
                raise ValidationError("Cannot close an account with active fixed deposits.")

            conn.execute(
                "UPDATE accounts SET status = 'closed', updated_at = datetime('now') WHERE id = ?",
                (account_id,),
            )
            _log_audit(conn, user["id"], "account_closed", "account", account_id, acc["account_number"])
        return _serialize_account(_get_account_row(conn, account_id))
    finally:
        conn.close()


def deposit_funds(
    user: Dict[str, Any],
    account_id: int,
    amount: Any,
    description: str = "",
    db_path=None,
) -> Dict[str, Any]:
    amt = _validate_amount(amount, "deposit amount")
    note = str(description or "").strip() or "Cash / Online Deposit"

    conn = get_connection(db_path)
    try:
        with conn:
            acc = _require_owned_active_account(conn, account_id, user, allow_admin=True)
            new_balance = round(float(acc["balance"]) + amt, 2)
            conn.execute(
                "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                (new_balance, account_id),
            )
            ref = _generate_reference("DEP")
            _record_transaction(conn, ref, account_id, "deposit", amt, new_balance, note)
            _log_audit(conn, user["id"], "deposit", "account", account_id, f"+{amt:.2f} ({ref})")
        return {
            "reference_id": ref,
            "account": _serialize_account(_get_account_row(conn, account_id)),
        }
    finally:
        conn.close()


def withdraw_funds(
    user: Dict[str, Any],
    account_id: int,
    amount: Any,
    pin: str,
    description: str = "",
    db_path=None,
) -> Dict[str, Any]:
    amt = _validate_amount(amount, "withdrawal amount")
    note = str(description or "").strip() or "Cash / ATM Withdrawal"

    conn = get_connection(db_path)
    try:
        with conn:
            _verify_user_pin(conn, user["id"], pin)
            acc = _require_owned_active_account(conn, account_id, user)
            current_bal = round(float(acc["balance"]), 2)
            if current_bal < amt:
                raise ValidationError(f"Insufficient balance (available: {current_bal:.2f}).")

            new_balance = round(current_bal - amt, 2)
            conn.execute(
                "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                (new_balance, account_id),
            )
            ref = _generate_reference("WDR")
            _record_transaction(conn, ref, account_id, "withdrawal", amt, new_balance, note)
            _log_audit(conn, user["id"], "withdrawal", "account", account_id, f"-{amt:.2f} ({ref})")
        return {
            "reference_id": ref,
            "account": _serialize_account(_get_account_row(conn, account_id)),
        }
    finally:
        conn.close()


def transfer_funds(
    user: Dict[str, Any],
    from_account_id: int,
    to_account_number: str,
    amount: Any,
    pin: str,
    description: str = "",
    db_path=None,
) -> Dict[str, Any]:
    amt = _validate_amount(amount, "transfer amount")
    target_no = _require_non_empty(to_account_number, "Recipient account number").upper()
    note = str(description or "").strip()

    conn = get_connection(db_path)
    try:
        with conn:
            _verify_user_pin(conn, user["id"], pin)
            sender = _require_owned_active_account(conn, from_account_id, user)
            if sender["account_number"] == target_no:
                raise ValidationError("Cannot transfer to the same account.")

            recipient = conn.execute(
                "SELECT * FROM accounts WHERE account_number = ?",
                (target_no,),
            ).fetchone()
            if recipient is None:
                raise NotFoundError(f"Recipient account '{target_no}' not found.")
            if recipient["status"] != "active":
                raise ValidationError(f"Recipient account '{target_no}' is '{recipient['status']}' and cannot receive transfers.")

            sender_bal = round(float(sender["balance"]), 2)
            if sender_bal < amt:
                raise ValidationError(f"Insufficient balance (available: {sender_bal:.2f}).")

            new_sender_bal = round(sender_bal - amt, 2)
            new_recipient_bal = round(float(recipient["balance"]) + amt, 2)
            ref = _generate_reference("TRF")

            conn.execute(
                "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                (new_sender_bal, sender["id"]),
            )
            conn.execute(
                "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                (new_recipient_bal, recipient["id"]),
            )

            out_desc = note or f"Transfer to {recipient['account_number']}"
            in_desc = note or f"Transfer from {sender['account_number']}"

            _record_transaction(
                conn,
                ref,
                sender["id"],
                "transfer_out",
                amt,
                new_sender_bal,
                out_desc,
                counterparty_account=recipient["account_number"],
            )
            _record_transaction(
                conn,
                ref,
                recipient["id"],
                "transfer_in",
                amt,
                new_recipient_bal,
                in_desc,
                counterparty_account=sender["account_number"],
            )
            _log_audit(
                conn,
                user["id"],
                "transfer",
                "account",
                sender["id"],
                f"{sender['account_number']} -> {recipient['account_number']} : {amt:.2f} ({ref})",
            )
        return {
            "reference_id": ref,
            "account": _serialize_account(_get_account_row(conn, sender["id"])),
        }
    finally:
        conn.close()


# ---------- Transactions & Statements ----------

def get_account_transactions(
    user: Dict[str, Any],
    account_id: int,
    tx_type: Optional[str] = None,
    search: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: int = 50,
    db_path=None,
) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        acc = _get_account_row(conn, account_id)
        if acc["user_id"] != user["id"] and user["role"] != "admin":
            raise ForbiddenError("You do not have access to this account's statement.")

        clauses = ["account_id = ?"]
        params: List[Any] = [account_id]

        if tx_type and tx_type != "all":
            clauses.append("tx_type = ?")
            params.append(tx_type)
        if search:
            clauses.append("(description LIKE ? OR reference_id LIKE ? OR IFNULL(counterparty_account, '') LIKE ?)")
            like = f"%{search.strip()}%"
            params.extend([like, like, like])
        if date_from:
            clauses.append("date(created_at) >= date(?)")
            params.append(date_from)
        if date_to:
            clauses.append("date(created_at) <= date(?)")
            params.append(date_to)

        safe_limit = max(1, min(int(limit or 50), 500))
        query = f"""
            SELECT * FROM transactions
            WHERE {' AND '.join(clauses)}
            ORDER BY id DESC
            LIMIT ?
        """
        params.append(safe_limit)
        rows = conn.execute(query, params).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["amount"] = round(float(item["amount"]), 2)
            item["balance_after"] = round(float(item["balance_after"]), 2)
            result.append(item)
        return result
    finally:
        conn.close()


def export_statement_csv(
    user: Dict[str, Any],
    account_id: int,
    tx_type: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    db_path=None,
) -> str:
    txs = get_account_transactions(
        user,
        account_id,
        tx_type=tx_type,
        date_from=date_from,
        date_to=date_to,
        limit=500,
        db_path=db_path,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["ID", "Timestamp (UTC)", "Reference ID", "Type", "Counterparty", "Amount (INR)", "Balance After (INR)", "Description"]
    )
    for tx in txs:
        writer.writerow(
            [
                tx["id"],
                tx["created_at"],
                tx["reference_id"],
                tx["tx_type"],
                tx["counterparty_account"] or "-",
                f"{tx['amount']:.2f}",
                f"{tx['balance_after']:.2f}",
                tx["description"],
            ]
        )
    return buf.getvalue()


# ---------- Fixed Deposits ----------

def list_user_fixed_deposits(user_id: int, db_path=None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT fd.*, a.account_number
            FROM fixed_deposits fd
            JOIN accounts a ON a.id = fd.source_account_id
            WHERE fd.user_id = ?
            ORDER BY fd.id DESC
            """,
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def create_fixed_deposit(
    user: Dict[str, Any],
    account_id: int,
    principal: Any,
    tenure_months: int,
    pin: str,
    db_path=None,
) -> Dict[str, Any]:
    amt = _validate_amount(principal, "FD amount")
    try:
        tenure = int(tenure_months)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Invalid FD tenure.") from exc
    if tenure not in FD_RATES:
        raise ValidationError("FD tenure must be 6, 12, 24, or 36 months.")

    rate = FD_RATES[tenure]
    maturity_amt = calculate_fd_maturity(amt, rate, tenure)
    matures_at = (datetime.now(timezone.utc) + timedelta(days=30 * tenure)).strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection(db_path)
    try:
        with conn:
            _verify_user_pin(conn, user["id"], pin)
            acc = _require_owned_active_account(conn, account_id, user)
            bal = round(float(acc["balance"]), 2)
            if bal < amt:
                raise ValidationError(f"Insufficient balance to open FD (available: {bal:.2f}).")

            new_bal = round(bal - amt, 2)
            conn.execute(
                "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                (new_bal, account_id),
            )
            cur = conn.execute(
                """
                INSERT INTO fixed_deposits (
                    user_id, source_account_id, principal, annual_rate,
                    tenure_months, maturity_amount, matures_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user["id"], account_id, amt, rate, tenure, maturity_amt, matures_at),
            )
            fd_id = int(cur.lastrowid)
            ref = _generate_reference("FDO")
            _record_transaction(
                conn,
                ref,
                account_id,
                "fd_open",
                amt,
                new_bal,
                f"Opened {tenure}-month Fixed Deposit #{fd_id} @ {rate * 100:.2f}% p.a.",
            )
            _log_audit(conn, user["id"], "fd_opened", "fixed_deposit", fd_id, f"Principal {amt:.2f}")

        row = conn.execute(
            """
            SELECT fd.*, a.account_number
            FROM fixed_deposits fd
            JOIN accounts a ON a.id = fd.source_account_id
            WHERE fd.id = ?
            """,
            (fd_id,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def redeem_fixed_deposit(
    user: Dict[str, Any],
    fd_id: int,
    force_mature: bool = False,
    db_path=None,
) -> Dict[str, Any]:
    """Redeem an FD into its source account. Admin can force_mature for demo/testing."""
    conn = get_connection(db_path)
    try:
        with conn:
            fd = conn.execute("SELECT * FROM fixed_deposits WHERE id = ?", (fd_id,)).fetchone()
            if fd is None:
                raise NotFoundError("Fixed Deposit not found.")
            if fd["user_id"] != user["id"] and user["role"] != "admin":
                raise ForbiddenError("You do not have access to this Fixed Deposit.")
            if fd["status"] != "active":
                raise ValidationError(f"Fixed Deposit is already '{fd['status']}'.")

            acc = _get_account_row(conn, fd["source_account_id"])
            if acc["status"] != "active":
                raise ValidationError("Source account must be active to receive FD payout.")

            is_matured = fd["matures_at"] <= utc_now_str() or (force_mature and user["role"] == "admin")
            if is_matured:
                payout = round(float(fd["maturity_amount"]), 2)
                new_status = "matured"
                desc = f"Fixed Deposit #{fd_id} matured payout"
            else:
                # Premature closure returns principal only (forfeiting bonus interest)
                payout = round(float(fd["principal"]), 2)
                new_status = "broken"
                desc = f"Fixed Deposit #{fd_id} premature redemption (principal returned)"

            new_bal = round(float(acc["balance"]) + payout, 2)
            conn.execute(
                "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                (new_bal, acc["id"]),
            )
            conn.execute(
                "UPDATE fixed_deposits SET status = ? WHERE id = ?",
                (new_status, fd_id),
            )
            ref = _generate_reference("FDM")
            _record_transaction(conn, ref, acc["id"], "fd_mature", payout, new_bal, desc)
            _log_audit(conn, user["id"], f"fd_{new_status}", "fixed_deposit", fd_id, f"Payout {payout:.2f}")

        row = conn.execute(
            """
            SELECT fd.*, a.account_number
            FROM fixed_deposits fd
            JOIN accounts a ON a.id = fd.source_account_id
            WHERE fd.id = ?
            """,
            (fd_id,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


# ---------- Loans & EMI ----------

def list_user_loans(user_id: int, db_path=None) -> List[Dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT l.*, a.account_number
            FROM loans l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.user_id = ?
            ORDER BY l.id DESC
            """,
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def apply_for_loan(user: Dict[str, Any], payload: Dict[str, Any], db_path=None) -> Dict[str, Any]:
    try:
        account_id = int(payload.get("account_id"))
        tenure_months = int(payload.get("tenure_months"))
    except (TypeError, ValueError) as exc:
        raise ValidationError("Valid account and tenure_months are required.") from exc

    loan_type = str(payload.get("loan_type") or "").lower()
    if loan_type not in LOAN_RATES:
        raise ValidationError("Loan type must be personal, education, home, or vehicle.")
    if not (3 <= tenure_months <= 360):
        raise ValidationError("Loan tenure must be between 3 and 360 months.")

    principal = _validate_amount(payload.get("principal"), "loan principal")
    purpose = str(payload.get("purpose") or "").strip() or f"{loan_type.capitalize()} Loan"

    rate = LOAN_RATES[loan_type]
    emi = calculate_emi(principal, rate, tenure_months)
    total_payable = round(emi * tenure_months, 2)

    conn = get_connection(db_path)
    try:
        with conn:
            _require_owned_active_account(conn, account_id, user)
            cur = conn.execute(
                """
                INSERT INTO loans (
                    user_id, account_id, loan_type, principal, annual_rate,
                    tenure_months, emi_amount, remaining_balance, purpose, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (user["id"], account_id, loan_type, principal, rate, tenure_months, emi, total_payable, purpose),
            )
            loan_id = int(cur.lastrowid)
            _log_audit(conn, user["id"], "loan_applied", "loan", loan_id, f"{loan_type} {principal:.2f}")
        row = conn.execute(
            """
            SELECT l.*, a.account_number
            FROM loans l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.id = ?
            """,
            (loan_id,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def repay_loan(
    user: Dict[str, Any],
    loan_id: int,
    amount: Any,
    pin: str,
    db_path=None,
) -> Dict[str, Any]:
    amt = _validate_amount(amount, "repayment amount")

    conn = get_connection(db_path)
    try:
        with conn:
            _verify_user_pin(conn, user["id"], pin)
            loan = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
            if loan is None:
                raise NotFoundError("Loan not found.")
            if loan["user_id"] != user["id"]:
                raise ForbiddenError("You do not own this loan.")
            if loan["status"] != "active":
                raise ValidationError(f"Loan is '{loan['status']}' and cannot accept repayments.")

            remaining = round(float(loan["remaining_balance"]), 2)
            if amt > remaining:
                raise ValidationError(f"Repayment exceeds remaining loan balance ({remaining:.2f}).")

            acc = _require_owned_active_account(conn, loan["account_id"], user)
            acc_bal = round(float(acc["balance"]), 2)
            if acc_bal < amt:
                raise ValidationError(f"Insufficient account balance (available: {acc_bal:.2f}).")

            new_acc_bal = round(acc_bal - amt, 2)
            new_remaining = round(remaining - amt, 2)
            new_status = "closed" if new_remaining <= 0.0 else "active"

            conn.execute(
                "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                (new_acc_bal, acc["id"]),
            )
            conn.execute(
                "UPDATE loans SET remaining_balance = ?, status = ? WHERE id = ?",
                (new_remaining, new_status, loan_id),
            )
            ref = _generate_reference("EMI")
            _record_transaction(
                conn,
                ref,
                acc["id"],
                "loan_repayment",
                amt,
                new_acc_bal,
                f"Loan #{loan_id} repayment ({'Paid Off' if new_status == 'closed' else f'Remaining {new_remaining:.2f}'})",
            )
            _log_audit(conn, user["id"], "loan_repayment", "loan", loan_id, f"Paid {amt:.2f} ({ref})")

        row = conn.execute(
            """
            SELECT l.*, a.account_number
            FROM loans l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.id = ?
            """,
            (loan_id,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


# ---------- Admin / Staff Operations ----------

def _require_admin(user: Dict[str, Any]) -> None:
    if user.get("role") != "admin":
        raise ForbiddenError("Administrator privileges required.")


def get_admin_overview(user: Dict[str, Any], db_path=None) -> Dict[str, Any]:
    _require_admin(user)
    conn = get_connection(db_path)
    try:
        stats = {}
        stats["total_customers"] = conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'customer'"
        ).fetchone()[0]
        stats["active_accounts"] = conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE status = 'active'"
        ).fetchone()[0]
        stats["pending_accounts"] = conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE status = 'pending'"
        ).fetchone()[0]
        stats["total_deposits"] = round(
            float(
                conn.execute(
                    "SELECT IFNULL(SUM(balance), 0) FROM accounts WHERE status IN ('active', 'frozen')"
                ).fetchone()[0]
            ),
            2,
        )
        stats["pending_loans"] = conn.execute(
            "SELECT COUNT(*) FROM loans WHERE status = 'pending'"
        ).fetchone()[0]
        stats["active_loan_portfolio"] = round(
            float(
                conn.execute(
                    "SELECT IFNULL(SUM(remaining_balance), 0) FROM loans WHERE status = 'active'"
                ).fetchone()[0]
            ),
            2,
        )
        stats["active_fd_total"] = round(
            float(
                conn.execute(
                    "SELECT IFNULL(SUM(principal), 0) FROM fixed_deposits WHERE status = 'active'"
                ).fetchone()[0]
            ),
            2,
        )
        stats["total_transactions"] = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]

        accounts = [
            dict(r)
            for r in conn.execute(
                """
                SELECT a.*, u.full_name, u.username, u.email
                FROM accounts a
                JOIN users u ON u.id = a.user_id
                ORDER BY CASE WHEN a.status = 'pending' THEN 0 ELSE 1 END, a.id DESC
                """
            ).fetchall()
        ]
        loans = [
            dict(r)
            for r in conn.execute(
                """
                SELECT l.*, u.full_name, u.username, a.account_number
                FROM loans l
                JOIN users u ON u.id = l.user_id
                JOIN accounts a ON a.id = l.account_id
                ORDER BY CASE WHEN l.status = 'pending' THEN 0 ELSE 1 END, l.id DESC
                """
            ).fetchall()
        ]
        fixed_deposits = [
            dict(r)
            for r in conn.execute(
                """
                SELECT fd.*, u.full_name, u.username, a.account_number
                FROM fixed_deposits fd
                JOIN users u ON u.id = fd.user_id
                JOIN accounts a ON a.id = fd.source_account_id
                ORDER BY fd.id DESC
                """
            ).fetchall()
        ]
        customers = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, username, full_name, email, phone, address, is_active, created_at
                FROM users
                WHERE role = 'customer'
                ORDER BY id DESC
                """
            ).fetchall()
        ]
        audit_logs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT al.*, u.username AS actor_username
                FROM audit_logs al
                LEFT JOIN users u ON u.id = al.actor_user_id
                ORDER BY al.id DESC
                LIMIT 50
                """
            ).fetchall()
        ]

        return {
            "stats": stats,
            "accounts": accounts,
            "loans": loans,
            "fixed_deposits": fixed_deposits,
            "customers": customers,
            "audit_logs": audit_logs,
        }
    finally:
        conn.close()


def admin_update_account_status(
    admin_user: Dict[str, Any],
    account_id: int,
    new_status: str,
    db_path=None,
) -> Dict[str, Any]:
    _require_admin(admin_user)
    status = str(new_status or "").lower()
    if status not in ("active", "frozen", "closed"):
        raise ValidationError("Status must be 'active', 'frozen', or 'closed'.")

    conn = get_connection(db_path)
    try:
        with conn:
            acc = _get_account_row(conn, account_id)
            if acc["status"] == "closed" and status != "closed":
                raise ValidationError("Closed accounts cannot be reopened.")
            conn.execute(
                "UPDATE accounts SET status = ?, updated_at = datetime('now') WHERE id = ?",
                (status, account_id),
            )
            _log_audit(
                conn,
                admin_user["id"],
                f"account_status_{status}",
                "account",
                account_id,
                f"{acc['account_number']}: {acc['status']} -> {status}",
            )
        return _serialize_account(_get_account_row(conn, account_id))
    finally:
        conn.close()


def admin_toggle_customer_active(
    admin_user: Dict[str, Any],
    customer_id: int,
    is_active: bool,
    db_path=None,
) -> Dict[str, Any]:
    _require_admin(admin_user)
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT * FROM users WHERE id = ? AND role = 'customer'",
                (customer_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError("Customer not found.")
            conn.execute(
                "UPDATE users SET is_active = ? WHERE id = ?",
                (1 if is_active else 0, customer_id),
            )
            if not is_active:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (customer_id,))
            _log_audit(
                conn,
                admin_user["id"],
                "customer_status_updated",
                "user",
                customer_id,
                f"is_active={bool(is_active)}",
            )
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (customer_id,)).fetchone()
        return _serialize_user(updated)
    finally:
        conn.close()


def admin_decide_loan(
    admin_user: Dict[str, Any],
    loan_id: int,
    decision: str,
    remark: str = "",
    db_path=None,
) -> Dict[str, Any]:
    _require_admin(admin_user)
    action = str(decision or "").lower()
    if action not in ("approve", "reject"):
        raise ValidationError("Decision must be 'approve' or 'reject'.")

    conn = get_connection(db_path)
    try:
        with conn:
            loan = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
            if loan is None:
                raise NotFoundError("Loan not found.")
            if loan["status"] != "pending":
                raise ValidationError(f"Loan is already '{loan['status']}'.")

            if action == "reject":
                conn.execute(
                    "UPDATE loans SET status = 'rejected', admin_remark = ? WHERE id = ?",
                    (remark.strip() or "Application declined by bank review", loan_id),
                )
                _log_audit(conn, admin_user["id"], "loan_rejected", "loan", loan_id, remark)
            else:
                acc = _get_account_row(conn, loan["account_id"])
                if acc["status"] != "active":
                    raise ValidationError("Target disbursement account is not active.")
                principal = round(float(loan["principal"]), 2)
                new_bal = round(float(acc["balance"]) + principal, 2)
                conn.execute(
                    "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                    (new_bal, acc["id"]),
                )
                conn.execute(
                    """
                    UPDATE loans
                    SET status = 'active', admin_remark = ?, approved_at = datetime('now')
                    WHERE id = ?
                    """,
                    (remark.strip() or "Approved & disbursed", loan_id),
                )
                ref = _generate_reference("LN")
                _record_transaction(
                    conn,
                    ref,
                    acc["id"],
                    "loan_disbursement",
                    principal,
                    new_bal,
                    f"Loan #{loan_id} ({loan['loan_type']}) disbursed",
                )
                _log_audit(
                    conn,
                    admin_user["id"],
                    "loan_approved",
                    "loan",
                    loan_id,
                    f"Disbursed {principal:.2f} to {acc['account_number']}",
                )

        row = conn.execute(
            """
            SELECT l.*, a.account_number
            FROM loans l
            JOIN accounts a ON a.id = l.account_id
            WHERE l.id = ?
            """,
            (loan_id,),
        ).fetchone()
        return dict(row)
    finally:
        conn.close()


def admin_apply_savings_interest(
    admin_user: Dict[str, Any],
    period: str = "monthly",
    db_path=None,
) -> Dict[str, Any]:
    _require_admin(admin_user)
    p = str(period or "monthly").lower()
    if p not in ("monthly", "annual"):
        raise ValidationError("Interest period must be 'monthly' or 'annual'.")
    divisor = 12.0 if p == "monthly" else 1.0

    conn = get_connection(db_path)
    try:
        credited_accounts = 0
        total_interest = 0.0
        with conn:
            rows = conn.execute(
                """
                SELECT * FROM accounts
                WHERE account_type = 'savings' AND status = 'active' AND balance > 0
                """
            ).fetchall()
            for acc in rows:
                bal = float(acc["balance"])
                rate = float(acc["interest_rate"])
                interest = round(bal * (rate / divisor), 2)
                if interest <= 0:
                    continue
                new_bal = round(bal + interest, 2)
                conn.execute(
                    "UPDATE accounts SET balance = ?, updated_at = datetime('now') WHERE id = ?",
                    (new_bal, acc["id"]),
                )
                ref = _generate_reference("INT")
                _record_transaction(
                    conn,
                    ref,
                    acc["id"],
                    "interest",
                    interest,
                    new_bal,
                    f"{p.capitalize()} savings interest @ {rate * 100:.2f}% p.a.",
                )
                credited_accounts += 1
                total_interest = round(total_interest + interest, 2)

            _log_audit(
                conn,
                admin_user["id"],
                "interest_batch_run",
                "system",
                p,
                f"Credited {credited_accounts} accounts totaling {total_interest:.2f}",
            )
        return {
            "period": p,
            "credited_accounts": credited_accounts,
            "total_interest": total_interest,
        }
    finally:
        conn.close()
