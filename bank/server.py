"""Threaded HTTP server exposing REST API endpoints and static frontend."""

import json
import mimetypes
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import services
from .services import BankingError

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class BankingHTTPServer(ThreadingHTTPServer):
    """HTTP server carrying configurable db_path for production and tests."""

    def __init__(self, server_address: Tuple[str, int], RequestHandlerClass, db_path=None):
        self.db_path = db_path
        super().__init__(server_address, RequestHandlerClass)


class BankingRequestHandler(BaseHTTPRequestHandler):
    """Handles /api/* JSON/CSV routes and static frontend assets."""

    server_version = "AuroraBankHTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        # Keep console output clean; override in verbose mode if desired.
        return

    @property
    def db_path(self):
        return getattr(self.server, "db_path", None)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_csv(self, filename: str, csv_text: str) -> None:
        body = csv_text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise services.ValidationError("Invalid JSON request body.") from exc
        if not isinstance(data, dict):
            raise services.ValidationError("JSON body must be an object.")
        return data

    def _extract_token(self, query_params: Dict[str, list]) -> Optional[str]:
        auth_header = self.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            return auth_header[7:].strip()
        if "token" in query_params and query_params["token"]:
            return query_params["token"][0]
        return None

    def _require_user(self, query_params: Optional[Dict[str, list]] = None) -> Dict[str, Any]:
        token = self._extract_token(query_params or {})
        return services.get_user_by_token(token, db_path=self.db_path)

    def _handle_exception(self, exc: Exception) -> None:
        if isinstance(exc, BankingError):
            self._send_json(exc.status_code, {"error": str(exc)})
        else:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Internal error: {exc}"})

    def _serve_static(self, req_path: str) -> None:
        clean_path = req_path.lstrip("/") or "index.html"
        target = (STATIC_DIR / clean_path).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            target = STATIC_DIR / "index.html"
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Frontend assets not found.")
            return

        mime_type, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime_type or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    # ---------- HTTP Verbs ----------

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        try:
            if path == "/api/health":
                self._send_json(200, {"status": "ok"})
                return

            if path == "/api/rates":
                self._send_json(
                    200,
                    {
                        "loan_rates": services.LOAN_RATES,
                        "fd_rates": services.FD_RATES,
                        "account_rates": services.ACCOUNT_DEFAULT_RATES,
                    },
                )
                return

            if path == "/api/auth/me":
                user = self._require_user(qs)
                self._send_json(200, {"user": user})
                return

            if path == "/api/accounts":
                user = self._require_user(qs)
                accounts = services.list_user_accounts(user["id"], db_path=self.db_path)
                self._send_json(200, {"accounts": accounts})
                return

            m_tx = re.fullmatch(r"/api/accounts/(\d+)/transactions", path)
            if m_tx:
                user = self._require_user(qs)
                account_id = int(m_tx.group(1))
                txs = services.get_account_transactions(
                    user,
                    account_id,
                    tx_type=qs.get("type", [None])[0],
                    search=qs.get("q", [None])[0],
                    date_from=qs.get("from", [None])[0],
                    date_to=qs.get("to", [None])[0],
                    limit=int(qs.get("limit", ["50"])[0]),
                    db_path=self.db_path,
                )
                self._send_json(200, {"transactions": txs})
                return

            m_csv = re.fullmatch(r"/api/accounts/(\d+)/statement\.csv", path)
            if m_csv:
                user = self._require_user(qs)
                account_id = int(m_csv.group(1))
                csv_data = services.export_statement_csv(
                    user,
                    account_id,
                    tx_type=qs.get("type", [None])[0],
                    date_from=qs.get("from", [None])[0],
                    date_to=qs.get("to", [None])[0],
                    db_path=self.db_path,
                )
                self._send_csv(f"statement_account_{account_id}.csv", csv_data)
                return

            if path == "/api/loans":
                user = self._require_user(qs)
                loans = services.list_user_loans(user["id"], db_path=self.db_path)
                self._send_json(200, {"loans": loans})
                return

            if path == "/api/fixed-deposits":
                user = self._require_user(qs)
                fds = services.list_user_fixed_deposits(user["id"], db_path=self.db_path)
                self._send_json(200, {"fixed_deposits": fds})
                return

            if path == "/api/admin/overview":
                user = self._require_user(qs)
                overview = services.get_admin_overview(user, db_path=self.db_path)
                self._send_json(200, overview)
                return

            self._send_json(404, {"error": "API endpoint not found."})
        except (TypeError, ValueError) as exc:
            self._handle_exception(services.ValidationError(f"Invalid query parameter: {exc}"))
        except Exception as exc:
            self._handle_exception(exc)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._send_json(404, {"error": "Endpoint not found."})
            return

        try:
            body = self._read_json_body()

            if path == "/api/auth/register":
                res = services.register_customer(body, db_path=self.db_path, auto_approve=False)
                self._send_json(201, res)
                return

            if path == "/api/auth/login":
                res = services.login_user(
                    body.get("identifier", ""),
                    body.get("password", ""),
                    db_path=self.db_path,
                )
                self._send_json(200, res)
                return

            if path == "/api/auth/logout":
                token = self._extract_token(qs)
                services.logout_user(token or "", db_path=self.db_path)
                self._send_json(200, {"ok": True})
                return

            if path == "/api/profile":
                user = self._require_user(qs)
                updated = services.update_profile(user, body, db_path=self.db_path)
                self._send_json(200, {"user": updated})
                return

            if path == "/api/profile/credentials":
                user = self._require_user(qs)
                services.update_credentials(user, body, db_path=self.db_path)
                self._send_json(200, {"ok": True})
                return

            if path == "/api/accounts":
                user = self._require_user(qs)
                acc = services.open_additional_account(
                    user,
                    body.get("account_type", "savings"),
                    body.get("initial_deposit", 0),
                    db_path=self.db_path,
                )
                self._send_json(201, {"account": acc})
                return

            m_close = re.fullmatch(r"/api/accounts/(\d+)/close", path)
            if m_close:
                user = self._require_user(qs)
                acc = services.close_customer_account(
                    user, int(m_close.group(1)), body.get("pin", ""), db_path=self.db_path
                )
                self._send_json(200, {"account": acc})
                return

            if path == "/api/transactions/deposit":
                user = self._require_user(qs)
                res = services.deposit_funds(
                    user,
                    int(body.get("account_id")),
                    body.get("amount"),
                    body.get("description", ""),
                    db_path=self.db_path,
                )
                self._send_json(200, res)
                return

            if path == "/api/transactions/withdraw":
                user = self._require_user(qs)
                res = services.withdraw_funds(
                    user,
                    int(body.get("account_id")),
                    body.get("amount"),
                    body.get("pin", ""),
                    body.get("description", ""),
                    db_path=self.db_path,
                )
                self._send_json(200, res)
                return

            if path == "/api/transactions/transfer":
                user = self._require_user(qs)
                res = services.transfer_funds(
                    user,
                    int(body.get("from_account_id")),
                    body.get("to_account_number", ""),
                    body.get("amount"),
                    body.get("pin", ""),
                    body.get("description", ""),
                    db_path=self.db_path,
                )
                self._send_json(200, res)
                return

            if path == "/api/fixed-deposits":
                user = self._require_user(qs)
                fd = services.create_fixed_deposit(
                    user,
                    int(body.get("account_id")),
                    body.get("principal"),
                    body.get("tenure_months"),
                    body.get("pin", ""),
                    db_path=self.db_path,
                )
                self._send_json(201, {"fixed_deposit": fd})
                return

            m_fd_redeem = re.fullmatch(r"/api/fixed-deposits/(\d+)/redeem", path)
            if m_fd_redeem:
                user = self._require_user(qs)
                fd = services.redeem_fixed_deposit(
                    user,
                    int(m_fd_redeem.group(1)),
                    force_mature=bool(body.get("force_mature", False)),
                    db_path=self.db_path,
                )
                self._send_json(200, {"fixed_deposit": fd})
                return

            if path == "/api/loans/apply":
                user = self._require_user(qs)
                loan = services.apply_for_loan(user, body, db_path=self.db_path)
                self._send_json(201, {"loan": loan})
                return

            m_loan_repay = re.fullmatch(r"/api/loans/(\d+)/repay", path)
            if m_loan_repay:
                user = self._require_user(qs)
                loan = services.repay_loan(
                    user,
                    int(m_loan_repay.group(1)),
                    body.get("amount"),
                    body.get("pin", ""),
                    db_path=self.db_path,
                )
                self._send_json(200, {"loan": loan})
                return

            # Admin routes
            m_acc_status = re.fullmatch(r"/api/admin/accounts/(\d+)/status", path)
            if m_acc_status:
                user = self._require_user(qs)
                acc = services.admin_update_account_status(
                    user,
                    int(m_acc_status.group(1)),
                    body.get("status", ""),
                    db_path=self.db_path,
                )
                self._send_json(200, {"account": acc})
                return

            m_cust_toggle = re.fullmatch(r"/api/admin/customers/(\d+)/active", path)
            if m_cust_toggle:
                user = self._require_user(qs)
                cust = services.admin_toggle_customer_active(
                    user,
                    int(m_cust_toggle.group(1)),
                    bool(body.get("is_active", True)),
                    db_path=self.db_path,
                )
                self._send_json(200, {"customer": cust})
                return

            m_loan_decide = re.fullmatch(r"/api/admin/loans/(\d+)/decide", path)
            if m_loan_decide:
                user = self._require_user(qs)
                loan = services.admin_decide_loan(
                    user,
                    int(m_loan_decide.group(1)),
                    body.get("decision", ""),
                    body.get("remark", ""),
                    db_path=self.db_path,
                )
                self._send_json(200, {"loan": loan})
                return

            if path == "/api/admin/interest/apply":
                user = self._require_user(qs)
                summary = services.admin_apply_savings_interest(
                    user,
                    body.get("period", "monthly"),
                    db_path=self.db_path,
                )
                self._send_json(200, summary)
                return

            self._send_json(404, {"error": "API endpoint not found."})
        except (TypeError, ValueError) as exc:
            self._handle_exception(services.ValidationError(f"Invalid input parameter: {exc}"))
        except Exception as exc:
            self._handle_exception(exc)
