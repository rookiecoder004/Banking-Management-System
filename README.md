# Aurora Bank — Banking Management System

A full-stack university mini-project built with **Python 3**, **SQLite**, and a responsive **HTML/CSS/Vanilla JS** web dashboard — with **zero external dependencies**.

## Features
- **Customer Accounts & Auth**: Self-registration, PBKDF2-SHA256 hashed passwords and 4-digit transaction PINs, profile updates, credential rotation, multiple accounts (Savings & Checking), and account closure checks.
- **Core Banking Transactions**: Atomic Deposits, PIN-verified Withdrawals, and atomic Fund Transfers with overdraft protection and unique transaction reference IDs.
- **Statements & Export**: Filterable transaction ledger (type, search, date range), mini-statement, downloadable **CSV export**, and print-ready **PDF statement** layout.
- **Fixed Deposits & Interest Engine**: Quarterly-compounded FD creation/redemption and an Admin batch job for monthly/annual Savings interest calculation.
- **Loans & EMI Management**: Live reducing-balance EMI calculator, loan application workflow, Admin underwriting & automatic disbursement, and installment repayments until closure.
- **Admin / Staff Dashboard**: Bank-wide KPIs, account approval/freeze/close controls, loan approval/rejection, customer enable/disable, FD maturity simulation, and an audit log trail.

## Quick Start

- **Windows:** Double-click `start.bat` (or run `start.bat` in PowerShell/CMD)
- **macOS / Linux:** Run `chmod +x start.sh && ./start.sh` (or `bash start.sh`)
- **Manual:**
  ```bash
  python run.py
  ```

Open your browser at `http://127.0.0.1:8000` (the launcher opens it automatically).

### Demo Credentials (Auto-Seeded on First Run)
| Role | Username | Password | Transaction PIN |
|---|---|---|---|
| **Bank Admin** | `admin` | `admin123` | `0000` |
| **Customer (Alice)** | `alice` | `alice123` | `1234` |
| **Customer (Bob)** | `bob` | `bob123` | `4321` |
| **Pending Customer (Charlie)** | `charlie` | `charlie123` | `1111` |

## Running Automated Tests

```bash
python -m unittest discover -s tests -v
```

## Project Structure
- `run.py` — Application entry point (`--host`, `--port`, `--db`, `--no-seed`)
- `bank/db.py` — SQLite schema (`users`, `sessions`, `accounts`, `transactions`, `loans`, `fixed_deposits`, `audit_logs`)
- `bank/security.py` — PBKDF2-SHA256 hashing and session token helpers
- `bank/services.py` — Atomic banking business logic and CSV export
- `bank/seed.py` — Idempotent demo data seeder
- `bank/server.py` — Threaded HTTP REST API and static file server
- `static/` — Web dashboard (`index.html`, `styles.css`, `app.js`)
- `tests/test_banking.py` — Unit and end-to-end HTTP API tests


//successfully made, deployed and tested By
Faiz Ahmed 
Debanjan Datta
Sayantan Halder//
