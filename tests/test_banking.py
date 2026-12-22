"""End-to-end unit and HTTP API tests for Aurora Banking Management System."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bank import services
from bank.db import init_db
from bank.seed import seed_demo_data
from bank.server import BankingHTTPServer, BankingRequestHandler


class BankingSystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_bank.db"
        init_db(self.db_path)
        seed_demo_data(self.db_path)

        self.server = BankingHTTPServer(("127.0.0.1", 0), BankingRequestHandler, db_path=self.db_path)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmpdir.cleanup()

    def _http(self, method: str, path: str, body=None, token=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                ctype = resp.headers.get("Content-Type", "")
                if "application/json" in ctype:
                    return resp.status, json.loads(raw)
                return resp.status, raw
        except HTTPError as err:
            raw = err.read().decode("utf-8")
            return err.code, json.loads(raw)

    def test_auth_and_registration_pending_approval(self):
        status, reg = self._http(
            "POST",
            "/api/auth/register",
            {
                "username": "diana",
                "full_name": "Diana Prince",
                "email": "diana@university.edu",
                "phone": "+1-555-0155",
                "password": "password123",
                "pin": "2468",
                "account_type": "savings",
                "initial_deposit": 1000,
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(reg["account"]["status"], "pending")

        # Customer logs in and cannot deposit into pending account
        status, login = self._http(
            "POST", "/api/auth/login", {"identifier": "diana", "password": "password123"}
        )
        self.assertEqual(status, 200)
        diana_token = login["token"]

        status, err = self._http(
            "POST",
            "/api/transactions/deposit",
            {"account_id": reg["account"]["id"], "amount": 100},
            token=diana_token,
        )
        self.assertEqual(status, 400)
        self.assertIn("pending", err["error"].lower())

        # Admin approves account
        _, admin_login = self._http(
            "POST", "/api/auth/login", {"identifier": "admin", "password": "admin123"}
        )
        status, updated = self._http(
            "POST",
            f"/api/admin/accounts/{reg['account']['id']}/status",
            {"status": "active"},
            token=admin_login["token"],
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["account"]["status"], "active")

        # Now deposit succeeds
        status, dep = self._http(
            "POST",
            "/api/transactions/deposit",
            {"account_id": reg["account"]["id"], "amount": 250},
            token=diana_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(dep["account"]["balance"], 1250.0)

    def test_atomic_transfer_pin_and_overdraft_guards(self):
        _, alice_login = self._http(
            "POST", "/api/auth/login", {"identifier": "alice", "password": "alice123"}
        )
        _, bob_login = self._http(
            "POST", "/api/auth/login", {"identifier": "bob", "password": "bob123"}
        )
        alice_token = alice_login["token"]

        _, alice_accs = self._http("GET", "/api/accounts", token=alice_token)
        _, bob_accs = self._http("GET", "/api/accounts", token=bob_login["token"])
        alice_sav = alice_accs["accounts"][0]
        bob_sav = bob_accs["accounts"][0]

        # Wrong PIN rejected
        status, err = self._http(
            "POST",
            "/api/transactions/transfer",
            {
                "from_account_id": alice_sav["id"],
                "to_account_number": bob_sav["account_number"],
                "amount": 100,
                "pin": "9999",
            },
            token=alice_token,
        )
        self.assertEqual(status, 401)
        self.assertIn("pin", err["error"].lower())

        # Overdraft rejected
        status, _ = self._http(
            "POST",
            "/api/transactions/transfer",
            {
                "from_account_id": alice_sav["id"],
                "to_account_number": bob_sav["account_number"],
                "amount": 999999,
                "pin": "1234",
            },
            token=alice_token,
        )
        self.assertEqual(status, 400)

        # Valid transfer updates both balances atomically
        status, trf = self._http(
            "POST",
            "/api/transactions/transfer",
            {
                "from_account_id": alice_sav["id"],
                "to_account_number": bob_sav["account_number"],
                "amount": 200,
                "pin": "1234",
                "description": "Unit test transfer",
            },
            token=alice_token,
        )
        self.assertEqual(status, 200)
        self.assertAlmostEqual(trf["account"]["balance"], alice_sav["balance"] - 200.0, places=2)

        _, bob_after = self._http("GET", "/api/accounts", token=bob_login["token"])
        self.assertAlmostEqual(bob_after["accounts"][0]["balance"], bob_sav["balance"] + 200.0, places=2)

        # CSV export check
        status, csv_text = self._http(
            "GET", f"/api/accounts/{alice_sav['id']}/statement.csv", token=alice_token
        )
        self.assertEqual(status, 200)
        self.assertIn("Amount (INR)", csv_text)
        self.assertIn("Unit test transfer", csv_text)

    def test_loan_lifecycle_and_fd_and_interest_batch(self):
        _, admin_login = self._http(
            "POST", "/api/auth/login", {"identifier": "admin", "password": "admin123"}
        )
        _, bob_login = self._http(
            "POST", "/api/auth/login", {"identifier": "bob", "password": "bob123"}
        )
        admin_token = admin_login["token"]
        bob_token = bob_login["token"]

        _, bob_loans = self._http("GET", "/api/loans", token=bob_token)
        pending_loan = bob_loans["loans"][0]
        self.assertEqual(pending_loan["status"], "pending")

        # Admin approves Bob's pending loan -> disburses principal
        _, bob_accs_before = self._http("GET", "/api/accounts", token=bob_token)
        bal_before = bob_accs_before["accounts"][0]["balance"]

        status, approved = self._http(
            "POST",
            f"/api/admin/loans/{pending_loan['id']}/decide",
            {"decision": "approve", "remark": "Approved"},
            token=admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(approved["loan"]["status"], "active")

        _, bob_accs_after = self._http("GET", "/api/accounts", token=bob_token)
        self.assertAlmostEqual(
            bob_accs_after["accounts"][0]["balance"], bal_before + pending_loan["principal"], places=2
        )

        # Bob pays full remaining balance -> loan closes
        status, repaid = self._http(
            "POST",
            f"/api/loans/{pending_loan['id']}/repay",
            {"amount": pending_loan["remaining_balance"], "pin": "4321"},
            token=bob_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(repaid["loan"]["status"], "closed")
        self.assertEqual(repaid["loan"]["remaining_balance"], 0.0)

        # Admin runs monthly savings interest batch
        status, summary = self._http(
            "POST",
            "/api/admin/interest/apply",
            {"period": "monthly"},
            token=admin_token,
        )
        self.assertEqual(status, 200)
        self.assertGreaterEqual(summary["credited_accounts"], 2)
        self.assertGreater(summary["total_interest"], 0)

        # Customer cannot access admin endpoints
        status, _ = self._http("GET", "/api/admin/overview", token=bob_token)
        self.assertEqual(status, 403)

    def test_emi_and_fd_math(self):
        emi = services.calculate_emi(12000, 0.12, 12)
        self.assertAlmostEqual(emi, 1066.19, places=2)
        maturity = services.calculate_fd_maturity(10000, 0.08, 12)
        self.assertAlmostEqual(maturity, 10824.32, places=2)

    def test_fd_redemption_freeze_close_and_static_ui(self):
        # Verify static frontend is served
        status, html = self._http("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Aurora Bank", html)

        _, admin_login = self._http(
            "POST", "/api/auth/login", {"identifier": "admin", "password": "admin123"}
        )
        _, alice_login = self._http(
            "POST", "/api/auth/login", {"identifier": "alice", "password": "alice123"}
        )
        admin_token = admin_login["token"]
        alice_token = alice_login["token"]

        _, alice_accs = self._http("GET", "/api/accounts", token=alice_token)
        checking = next(a for a in alice_accs["accounts"] if a["account_type"] == "checking")

        # Open FD from checking
        status, fd_res = self._http(
            "POST",
            "/api/fixed-deposits",
            {"account_id": checking["id"], "principal": 1000, "tenure_months": 12, "pin": "1234"},
            token=alice_token,
        )
        self.assertEqual(status, 201)
        fd_id = fd_res["fixed_deposit"]["id"]

        # Admin force-matures FD
        status, matured = self._http(
            "POST",
            f"/api/fixed-deposits/{fd_id}/redeem",
            {"force_mature": True},
            token=admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(matured["fixed_deposit"]["status"], "matured")

        # Freeze checking blocks withdrawal, unfreeze restores it
        self._http(
            "POST",
            f"/api/admin/accounts/{checking['id']}/status",
            {"status": "frozen"},
            token=admin_token,
        )
        status, _ = self._http(
            "POST",
            "/api/transactions/withdraw",
            {"account_id": checking["id"], "amount": 50, "pin": "1234"},
            token=alice_token,
        )
        self.assertEqual(status, 400)

        self._http(
            "POST",
            f"/api/admin/accounts/{checking['id']}/status",
            {"status": "active"},
            token=admin_token,
        )

        # Cannot close non-zero balance account
        status, _ = self._http(
            "POST", f"/api/accounts/{checking['id']}/close", {"pin": "1234"}, token=alice_token
        )
        self.assertEqual(status, 400)

        # Withdraw full remaining balance and close checking account
        _, accs_now = self._http("GET", "/api/accounts", token=alice_token)
        checking_now = next(a for a in accs_now["accounts"] if a["id"] == checking["id"])
        status, _ = self._http(
            "POST",
            "/api/transactions/withdraw",
            {"account_id": checking["id"], "amount": checking_now["balance"], "pin": "1234"},
            token=alice_token,
        )
        self.assertEqual(status, 200)

        status, closed = self._http(
            "POST", f"/api/accounts/{checking['id']}/close", {"pin": "1234"}, token=alice_token
        )
        self.assertEqual(status, 200)
        self.assertEqual(closed["account"]["status"], "closed")


if __name__ == "__main__":
    unittest.main()
