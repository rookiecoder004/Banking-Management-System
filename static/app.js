(() => {
  "use strict";

  const TOKEN_KEY = "aurora_bank_token";

  const state = {
    token: localStorage.getItem(TOKEN_KEY) || "",
    user: null,
    rates: {
      loan_rates: { education: 0.075, home: 0.085, vehicle: 0.095, personal: 0.115 },
      fd_rates: { "6": 0.06, "12": 0.0675, "24": 0.0725, "36": 0.0775 },
      account_rates: { savings: 0.04, checking: 0.005 },
    },
    accounts: [],
    selectedAccountId: null,
    transactions: [],
    loans: [],
    fixedDeposits: [],
    adminOverview: null,
    activeTab: "overview",
    txFilters: { type: "all", q: "", from: "", to: "" },
  };

  const CREDIT_TYPES = new Set(["deposit", "transfer_in", "interest", "loan_disbursement", "fd_mature"]);

  // ---------- Helpers ----------
  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function money(val) {
    const n = Number(val || 0);
    return "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function pct(rate) {
    return (Number(rate || 0) * 100).toFixed(2) + "%";
  }

  function calcEMI(principal, annualRate, months) {
    const p = Number(principal || 0);
    const n = Number(months || 0);
    const r = Number(annualRate || 0) / 12;
    if (p <= 0 || n <= 0) return 0;
    if (r === 0) return p / n;
    const f = Math.pow(1 + r, n);
    return (p * r * f) / (f - 1);
  }

  function calcFDMaturity(principal, annualRate, months) {
    const p = Number(principal || 0);
    const r = Number(annualRate || 0);
    const years = Number(months || 0) / 12;
    if (p <= 0 || years <= 0) return 0;
    return p * Math.pow(1 + r / 4, 4 * years);
  }

  function toast(message, isError = false) {
    const box = document.getElementById("toast-container");
    const el = document.createElement("div");
    el.className = "toast" + (isError ? " error" : "");
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => el.remove(), 4000);
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (state.token) {
      headers["Authorization"] = `Bearer ${state.token}`;
    }
    const res = await fetch(path, Object.assign({}, options, { headers }));
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { error: text || "Unexpected server response." };
    }
    if (!res.ok) {
      if (res.status === 401 && state.token && !path.includes("/auth/login")) {
        clearSession();
      }
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  function setSession(token, user) {
    state.token = token;
    state.user = user;
    localStorage.setItem(TOKEN_KEY, token);
    state.activeTab = user.role === "admin" ? "admin_overview" : "overview";
  }

  function clearSession() {
    state.token = "";
    state.user = null;
    state.accounts = [];
    state.transactions = [];
    state.loans = [];
    state.fixedDeposits = [];
    state.adminOverview = null;
    localStorage.removeItem(TOKEN_KEY);
    renderAuth();
  }

  // ---------- Modal ----------
  function openModal(title, html) {
    document.getElementById("modal-title").textContent = title;
    const body = document.getElementById("modal-body");
    body.innerHTML = html;
    document.getElementById("modal-backdrop").classList.remove("hidden");
    return body;
  }

  function closeModal() {
    document.getElementById("modal-backdrop").classList.add("hidden");
    document.getElementById("modal-body").innerHTML = "";
  }

  // ---------- Data Loading ----------
  async function loadAppData() {
    if (!state.user) return;
    const ratesRes = await api("/api/rates");
    state.rates = ratesRes;

    if (state.user.role === "admin") {
      state.adminOverview = await api("/api/admin/overview");
    } else {
      const [accRes, loanRes, fdRes] = await Promise.all([
        api("/api/accounts"),
        api("/api/loans"),
        api("/api/fixed-deposits"),
      ]);
      state.accounts = accRes.accounts || [];
      state.loans = loanRes.loans || [];
      state.fixedDeposits = fdRes.fixed_deposits || [];

      if (
        !state.selectedAccountId ||
        !state.accounts.some((a) => a.id === state.selectedAccountId)
      ) {
        const firstActive = state.accounts.find((a) => a.status === "active") || state.accounts[0];
        state.selectedAccountId = firstActive ? firstActive.id : null;
      }

      await loadSelectedTransactions();
    }
  }

  async function loadSelectedTransactions() {
    if (!state.selectedAccountId) {
      state.transactions = [];
      return;
    }
    const params = new URLSearchParams({ limit: "100" });
    if (state.txFilters.type && state.txFilters.type !== "all") params.set("type", state.txFilters.type);
    if (state.txFilters.q) params.set("q", state.txFilters.q);
    if (state.txFilters.from) params.set("from", state.txFilters.from);
    if (state.txFilters.to) params.set("to", state.txFilters.to);
    const res = await api(`/api/accounts/${state.selectedAccountId}/transactions?${params.toString()}`);
    state.transactions = res.transactions || [];
  }

  // ---------- Auth Rendering ----------
  function renderAuth() {
    document.getElementById("auth-view").classList.remove("hidden");
    document.getElementById("app-shell").classList.add("hidden");
  }

  function renderApp() {
    document.getElementById("auth-view").classList.add("hidden");
    document.getElementById("app-shell").classList.remove("hidden");

    const u = state.user;
    document.getElementById("role-badge").textContent = u.role === "admin" ? "Bank Admin" : "Customer";
    document.getElementById("user-fullname").textContent = u.full_name;
    document.getElementById("user-username").textContent = "@" + u.username;
    const initials = u.full_name
      .split(/\s+/)
      .slice(0, 2)
      .map((s) => s[0] || "")
      .join("")
      .toUpperCase();
    document.getElementById("user-initials").textContent = initials || "U";

    renderSidebar();
    renderActiveTab();
  }

  function renderSidebar() {
    const nav = document.getElementById("sidebar-nav");
    let items = [];
    if (state.user.role === "admin") {
      const s = (state.adminOverview && state.adminOverview.stats) || {};
      items = [
        { id: "admin_overview", label: "Bank Overview" },
        { id: "admin_accounts", label: "Account Approvals", badge: s.pending_accounts || 0 },
        { id: "admin_loans", label: "Loan Underwriting", badge: s.pending_loans || 0 },
        { id: "admin_customers", label: "Customers & FDs" },
        { id: "admin_audit", label: "Audit Trail" },
      ];
    } else {
      items = [
        { id: "overview", label: "Overview" },
        { id: "transfers", label: "Accounts & Transfers" },
        { id: "statements", label: "Statements & Export" },
        { id: "fd", label: "Fixed Deposits" },
        { id: "loans", label: "Loans & EMI" },
        { id: "profile", label: "Profile & Security" },
      ];
    }

    nav.innerHTML = items
      .map((it) => {
        const active = it.id === state.activeTab ? " active" : "";
        const badge = it.badge ? `<span class="nav-badge">${it.badge}</span>` : "";
        return `<button class="nav-item${active}" data-tab="${it.id}" type="button">
          <span>${esc(it.label)}</span>${badge}
        </button>`;
      })
      .join("");

    nav.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeTab = btn.dataset.tab;
        renderSidebar();
        renderActiveTab();
      });
    });
  }

  function setHeader(title, subtitle) {
    document.getElementById("page-title").textContent = title;
    document.getElementById("page-subtitle").textContent = subtitle;
  }

  function renderActiveTab() {
    const root = document.getElementById("view-content");
    if (state.user.role === "admin") {
      switch (state.activeTab) {
        case "admin_accounts":
          setHeader("Account Approvals & Control", "Approve pending applications, freeze/unfreeze, or close accounts.");
          renderAdminAccounts(root);
          break;
        case "admin_loans":
          setHeader("Loan Underwriting", "Review customer loan applications and monitor active repayments.");
          renderAdminLoans(root);
          break;
        case "admin_customers":
          setHeader("Customers & Fixed Deposits", "Manage customer access and simulate FD maturities.");
          renderAdminCustomersAndFDs(root);
          break;
        case "admin_audit":
          setHeader("System Audit Trail", "Chronological log of banking and administrative actions.");
          renderAdminAudit(root);
          break;
        default:
          setHeader("Bank Operations Overview", "Institutional portfolio metrics and savings interest operations.");
          renderAdminOverview(root);
      }
      return;
    }

    switch (state.activeTab) {
      case "transfers":
        setHeader("Accounts & Money Movement", "Deposit, withdraw, transfer funds, or open a new account.");
        renderCustomerTransfers(root);
        break;
      case "statements":
        setHeader("Transaction History & Statements", "Filter ledger records, export CSV, or print a PDF statement.");
        renderCustomerStatements(root);
        break;
      case "fd":
        setHeader("Fixed Deposits & Interest", "Lock funds at guaranteed quarterly-compounded FD rates.");
        renderCustomerFDs(root);
        break;
      case "loans":
        setHeader("Loans & EMI Center", "Calculate monthly EMIs, apply for loans, and pay installments.");
        renderCustomerLoans(root);
        break;
      case "profile":
        setHeader("Profile & Security", "Keep your contact info, login password, and 4-digit PIN updated.");
        renderCustomerProfile(root);
        break;
      default:
        setHeader("Customer Overview", `Welcome back, ${state.user.full_name}.`);
        renderCustomerOverview(root);
    }
  }

  // ---------- Customer Views ----------
  function selectedAccount() {
    return state.accounts.find((a) => a.id === state.selectedAccountId) || null;
  }

  function accountOptionsHtml(onlyActive = true) {
    const list = onlyActive ? state.accounts.filter((a) => a.status === "active") : state.accounts;
    if (!list.length) return `<option value="">No eligible accounts</option>`;
    return list
      .map(
        (a) =>
          `<option value="${a.id}" ${a.id === state.selectedAccountId ? "selected" : ""}>${esc(a.account_number)} (${esc(
            a.account_type
          )} — ${money(a.balance)})</option>`
      )
      .join("");
  }

  function renderTxRows(txs) {
    if (!txs.length) {
      return `<tr><td colspan="6" style="text-align:center;color:var(--muted);padding:24px;">No transactions match the current filter.</td></tr>`;
    }
    return txs
      .map((tx) => {
        const isCredit = CREDIT_TYPES.has(tx.tx_type);
        const sign = isCredit ? "+" : "-";
        const cls = isCredit ? "amt-credit" : "amt-debit";
        const label = tx.tx_type.replace(/_/g, " ");
        return `<tr>
          <td class="num">${esc(tx.created_at)}</td>
          <td><code>${esc(tx.reference_id)}</code></td>
          <td><span class="badge ${isCredit ? "badge-success" : "badge-info"}">${esc(label)}</span></td>
          <td>${esc(tx.description)}${tx.counterparty_account ? ` <small style="color:var(--muted)">(${esc(tx.counterparty_account)})</small>` : ""}</td>
          <td class="num ${cls}">${sign}${money(tx.amount)}</td>
          <td class="num">${money(tx.balance_after)}</td>
        </tr>`;
      })
      .join("");
  }

  function renderCustomerOverview(root) {
    const totalBalance = state.accounts
      .filter((a) => a.status !== "closed")
      .reduce((sum, a) => sum + Number(a.balance || 0), 0);
    const activeAccounts = state.accounts.filter((a) => a.status === "active").length;
    const activeFDTotal = state.fixedDeposits
      .filter((f) => f.status === "active")
      .reduce((s, f) => s + Number(f.principal || 0), 0);
    const activeLoanBal = state.loans
      .filter((l) => l.status === "active")
      .reduce((s, l) => s + Number(l.remaining_balance || 0), 0);

    let inflow = 0;
    let outflow = 0;
    state.transactions.forEach((tx) => {
      if (CREDIT_TYPES.has(tx.tx_type)) inflow += Number(tx.amount);
      else outflow += Number(tx.amount);
    });
    const flowTotal = inflow + outflow || 1;
    const inflowPct = Math.round((inflow / flowTotal) * 100);
    const outflowPct = 100 - inflowPct;

    root.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">Total Liquid Balance</div>
          <div class="kpi-value num">${money(totalBalance)}</div>
          <div class="kpi-note">${activeAccounts} active account(s)</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Fixed Deposits</div>
          <div class="kpi-value num">${money(activeFDTotal)}</div>
          <div class="kpi-note">${state.fixedDeposits.filter((f) => f.status === "active").length} active FD(s)</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Loan Remaining</div>
          <div class="kpi-value num">${money(activeLoanBal)}</div>
          <div class="kpi-note">${state.loans.filter((l) => l.status === "active").length} active loan(s)</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Selected Ledger Count</div>
          <div class="kpi-value num">${state.transactions.length}</div>
          <div class="kpi-note">${esc((selectedAccount() || {}).account_number || "None")}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Your Bank Accounts</h3>
          <div class="action-row">
            <button class="btn btn-primary btn-sm" id="qa-deposit" type="button">+ Deposit</button>
            <button class="btn btn-outline btn-sm" id="qa-withdraw" type="button">- Withdraw</button>
            <button class="btn btn-outline btn-sm" id="qa-transfer" type="button">Transfer Funds</button>
          </div>
        </div>
        <div class="account-cards">
          ${state.accounts
            .map((a) => {
              const sel = a.id === state.selectedAccountId ? " selected" : "";
              return `<div class="account-card${sel}">
                <div class="account-top">
                  <span class="account-no">${esc(a.account_number)}</span>
                  <span class="badge badge-${esc(a.status)}">${esc(a.status)}</span>
                </div>
                <div class="account-bal num">${money(a.balance)}</div>
                <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.82rem;color:var(--muted);">
                  <span>${esc(a.account_type.toUpperCase())} &bull; ${pct(a.interest_rate)} p.a.</span>
                  <div class="action-row">
                    <button class="btn btn-outline btn-sm copy-acc-btn" data-accno="${esc(a.account_number)}" type="button">Copy #</button>
                    <button class="btn btn-outline btn-sm select-acc-btn" data-accid="${a.id}" type="button">${
                      a.id === state.selectedAccountId ? "Selected" : "View Ledger"
                    }</button>
                  </div>
                </div>
              </div>`;
            })
            .join("")}
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Cashflow Summary (${esc((selectedAccount() || {}).account_number || "No Account")})</h3>
        </div>
        <div class="cashflow-bars">
          <div class="bar-box">
            <div style="display:flex;justify-content:space-between;font-size:0.85rem;">
              <span>Total Inflows</span>
              <strong class="amt-credit num">+${money(inflow)} (${inflowPct}%)</strong>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${inflowPct}%;background:var(--success);"></div></div>
          </div>
          <div class="bar-box">
            <div style="display:flex;justify-content:space-between;font-size:0.85rem;">
              <span>Total Outflows</span>
              <strong class="amt-debit num">-${money(outflow)} (${outflowPct}%)</strong>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${outflowPct}%;background:var(--danger);"></div></div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Mini-Statement (Recent 8 Transactions)</h3>
          <button class="btn btn-outline btn-sm" id="goto-statements" type="button">Full Statement &amp; Export</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Date (UTC)</th><th>Reference</th><th>Type</th><th>Description</th><th>Amount</th><th>Balance After</th></tr>
            </thead>
            <tbody>${renderTxRows(state.transactions.slice(0, 8))}</tbody>
          </table>
        </div>
      </div>
    `;

    root.querySelectorAll(".copy-acc-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        navigator.clipboard?.writeText(btn.dataset.accno);
        toast(`Copied account number ${btn.dataset.accno}`);
      });
    });

    root.querySelectorAll(".select-acc-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.selectedAccountId = Number(btn.dataset.accid);
        await loadSelectedTransactions();
        renderActiveTab();
      });
    });

    document.getElementById("goto-statements")?.addEventListener("click", () => {
      state.activeTab = "statements";
      renderSidebar();
      renderActiveTab();
    });

    document.getElementById("qa-deposit")?.addEventListener("click", () => showQuickActionModal("deposit"));
    document.getElementById("qa-withdraw")?.addEventListener("click", () => showQuickActionModal("withdraw"));
    document.getElementById("qa-transfer")?.addEventListener("click", () => showQuickActionModal("transfer"));
  }

  function showQuickActionModal(mode) {
    const activeAccs = state.accounts.filter((a) => a.status === "active");
    if (!activeAccs.length) {
      toast("You need an active account before transacting.", true);
      return;
    }

    if (mode === "deposit") {
      const body = openModal(
        "Deposit Funds",
        `<form id="modal-tx-form">
          <div class="field"><label>Account</label><select name="account_id">${accountOptionsHtml(true)}</select></div>
          <div class="field"><label>Amount (₹)</label><input name="amount" type="number" min="0.01" step="0.01" required /></div>
          <div class="field"><label>Description</label><input name="description" type="text" placeholder="Cash / Cheque deposit" /></div>
          <button class="btn btn-primary btn-full" type="submit">Confirm Deposit</button>
        </form>`
      );
      body.querySelector("form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const res = await api("/api/transactions/deposit", {
            method: "POST",
            body: JSON.stringify({
              account_id: Number(fd.get("account_id")),
              amount: fd.get("amount"),
              description: fd.get("description"),
            }),
          });
          closeModal();
          toast(`Deposited successfully (${res.reference_id})`);
          await loadAppData();
          renderApp();
        } catch (err) {
          toast(err.message, true);
        }
      });
      return;
    }

    if (mode === "withdraw") {
      const body = openModal(
        "Withdraw Funds",
        `<form id="modal-tx-form">
          <div class="field"><label>Account</label><select name="account_id">${accountOptionsHtml(true)}</select></div>
          <div class="field"><label>Amount (₹)</label><input name="amount" type="number" min="0.01" step="0.01" required /></div>
          <div class="field"><label>4-Digit Transaction PIN</label><input name="pin" type="password" pattern="\\d{4}" maxlength="4" required /></div>
          <div class="field"><label>Description</label><input name="description" type="text" placeholder="ATM / Cash withdrawal" /></div>
          <button class="btn btn-primary btn-full" type="submit">Confirm Withdrawal</button>
        </form>`
      );
      body.querySelector("form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const res = await api("/api/transactions/withdraw", {
            method: "POST",
            body: JSON.stringify({
              account_id: Number(fd.get("account_id")),
              amount: fd.get("amount"),
              pin: fd.get("pin"),
              description: fd.get("description"),
            }),
          });
          closeModal();
          toast(`Withdrawn successfully (${res.reference_id})`);
          await loadAppData();
          renderApp();
        } catch (err) {
          toast(err.message, true);
        }
      });
      return;
    }

    const body = openModal(
      "Transfer Funds",
      `<form id="modal-tx-form">
        <div class="field"><label>From Account</label><select name="from_account_id">${accountOptionsHtml(true)}</select></div>
        <div class="field"><label>Recipient Account Number</label><input name="to_account_number" type="text" placeholder="e.g. BMS..." required /></div>
        <div class="field"><label>Amount (₹)</label><input name="amount" type="number" min="0.01" step="0.01" required /></div>
        <div class="field"><label>4-Digit Transaction PIN</label><input name="pin" type="password" pattern="\\d{4}" maxlength="4" required /></div>
        <div class="field"><label>Transfer Note</label><input name="description" type="text" placeholder="Rent, tuition, bill split..." /></div>
        <button class="btn btn-primary btn-full" type="submit">Send Transfer</button>
      </form>`
    );
    body.querySelector("form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api("/api/transactions/transfer", {
          method: "POST",
          body: JSON.stringify({
            from_account_id: Number(fd.get("from_account_id")),
            to_account_number: fd.get("to_account_number"),
            amount: fd.get("amount"),
            pin: fd.get("pin"),
            description: fd.get("description"),
          }),
        });
        closeModal();
        toast(`Transfer complete (${res.reference_id})`);
        await loadAppData();
        renderApp();
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  function renderCustomerTransfers(root) {
    root.innerHTML = `
      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Transfer Funds</h3></div>
          <form id="form-transfer">
            <div class="field"><label>From Account</label><select name="from_account_id">${accountOptionsHtml(true)}</select></div>
            <div class="field"><label>Recipient Account Number</label><input name="to_account_number" placeholder="BMS..." required /></div>
            <div class="grid-2">
              <div class="field"><label>Amount (₹)</label><input name="amount" type="number" min="0.01" step="0.01" required /></div>
              <div class="field"><label>4-Digit PIN</label><input name="pin" type="password" pattern="\\d{4}" maxlength="4" required /></div>
            </div>
            <div class="field"><label>Remark</label><input name="description" placeholder="Optional reference note" /></div>
            <button class="btn btn-primary btn-full" type="submit">Confirm Fund Transfer</button>
          </form>
        </div>

        <div class="card">
          <div class="card-header"><h3 class="card-title">Deposit &amp; Withdrawal</h3></div>
          <form id="form-deposit" style="margin-bottom:18px;padding-bottom:16px;border-bottom:1px solid var(--border);">
            <div class="grid-2">
              <div class="field"><label>Deposit Into</label><select name="account_id">${accountOptionsHtml(true)}</select></div>
              <div class="field"><label>Deposit Amount (₹)</label><input name="amount" type="number" min="0.01" step="0.01" required /></div>
            </div>
            <div class="field"><label>Description</label><input name="description" placeholder="Cash / Online Deposit" /></div>
            <button class="btn btn-primary btn-sm" type="submit">Deposit Funds</button>
          </form>

          <form id="form-withdraw">
            <div class="grid-3">
              <div class="field"><label>Withdraw From</label><select name="account_id">${accountOptionsHtml(true)}</select></div>
              <div class="field"><label>Amount (₹)</label><input name="amount" type="number" min="0.01" step="0.01" required /></div>
              <div class="field"><label>4-Digit PIN</label><input name="pin" type="password" pattern="\\d{4}" maxlength="4" required /></div>
            </div>
            <button class="btn btn-outline btn-sm" type="submit">Withdraw Funds</button>
          </form>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Request Additional Account</h3></div>
          <form id="form-open-account">
            <div class="grid-2">
              <div class="field">
                <label>Account Type</label>
                <select name="account_type">
                  <option value="savings">Savings (4.00% p.a.)</option>
                  <option value="checking">Checking (0.50% p.a.)</option>
                </select>
              </div>
              <div class="field">
                <label>Initial Deposit (₹)</label>
                <input name="initial_deposit" type="number" min="0" step="0.01" value="0" />
              </div>
            </div>
            <p class="hint">Additional accounts require Bank Admin approval before transacting.</p>
            <button class="btn btn-primary" type="submit">Submit Account Request</button>
          </form>
        </div>

        <div class="card">
          <div class="card-header"><h3 class="card-title">Close an Account</h3></div>
          <form id="form-close-account">
            <div class="grid-2">
              <div class="field"><label>Account to Close (Balance must be ₹0.00)</label><select name="account_id">${accountOptionsHtml(false)}</select></div>
              <div class="field"><label>4-Digit PIN</label><input name="pin" type="password" pattern="\\d{4}" maxlength="4" required /></div>
            </div>
            <button class="btn btn-danger" type="submit">Close Selected Account</button>
          </form>
        </div>
      </div>
    `;

    document.getElementById("form-transfer").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api("/api/transactions/transfer", {
          method: "POST",
          body: JSON.stringify({
            from_account_id: Number(fd.get("from_account_id")),
            to_account_number: fd.get("to_account_number"),
            amount: fd.get("amount"),
            pin: fd.get("pin"),
            description: fd.get("description"),
          }),
        });
        toast(`Transfer complete (${res.reference_id})`);
        await loadAppData();
        renderActiveTab();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("form-deposit").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api("/api/transactions/deposit", {
          method: "POST",
          body: JSON.stringify({
            account_id: Number(fd.get("account_id")),
            amount: fd.get("amount"),
            description: fd.get("description"),
          }),
        });
        toast(`Deposited (${res.reference_id})`);
        await loadAppData();
        renderActiveTab();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("form-withdraw").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api("/api/transactions/withdraw", {
          method: "POST",
          body: JSON.stringify({
            account_id: Number(fd.get("account_id")),
            amount: fd.get("amount"),
            pin: fd.get("pin"),
          }),
        });
        toast(`Withdrawn (${res.reference_id})`);
        await loadAppData();
        renderActiveTab();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("form-open-account").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api("/api/accounts", {
          method: "POST",
          body: JSON.stringify({
            account_type: fd.get("account_type"),
            initial_deposit: fd.get("initial_deposit"),
          }),
        });
        toast(`Account ${res.account.account_number} requested (pending approval).`);
        await loadAppData();
        renderActiveTab();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("form-close-account").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api(`/api/accounts/${fd.get("account_id")}/close`, {
          method: "POST",
          body: JSON.stringify({ pin: fd.get("pin") }),
        });
        toast(`Account ${res.account.account_number} closed.`);
        await loadAppData();
        renderActiveTab();
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  function renderCustomerStatements(root) {
    const acc = selectedAccount();
    root.innerHTML = `
      <div class="card">
        <div class="print-only-header">
          <h2>Aurora Bank — Official Account Statement</h2>
          <p>Customer: <strong>${esc(state.user.full_name)}</strong> &bull; Account: <strong>${esc(acc ? acc.account_number : "N/A")}</strong> &bull; Balance: <strong>${money(acc ? acc.balance : 0)}</strong></p>
        </div>

        <div class="toolbar no-print">
          <select id="stmt-account">${accountOptionsHtml(false)}</select>
          <select id="stmt-type">
            <option value="all">All Transaction Types</option>
            <option value="deposit">Deposit</option>
            <option value="withdrawal">Withdrawal</option>
            <option value="transfer_in">Transfer In</option>
            <option value="transfer_out">Transfer Out</option>
            <option value="interest">Interest</option>
            <option value="loan_disbursement">Loan Disbursement</option>
            <option value="loan_repayment">Loan Repayment</option>
            <option value="fd_open">FD Opened</option>
            <option value="fd_mature">FD Payout</option>
          </select>
          <input id="stmt-q" type="text" placeholder="Search ref / description..." value="${esc(state.txFilters.q)}" />
          <input id="stmt-from" type="date" value="${esc(state.txFilters.from)}" title="From Date" />
          <input id="stmt-to" type="date" value="${esc(state.txFilters.to)}" title="To Date" />
          <button id="stmt-apply" class="btn btn-primary btn-sm" type="button">Filter</button>
          <button id="stmt-csv" class="btn btn-outline btn-sm" type="button">Export CSV</button>
          <button id="stmt-print" class="btn btn-outline btn-sm" type="button">Print / Save PDF</button>
        </div>

        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Date (UTC)</th><th>Reference</th><th>Type</th><th>Description</th><th>Amount</th><th>Balance After</th></tr>
            </thead>
            <tbody>${renderTxRows(state.transactions)}</tbody>
          </table>
        </div>
      </div>
    `;

    document.getElementById("stmt-type").value = state.txFilters.type;

    document.getElementById("stmt-apply").addEventListener("click", async () => {
      state.selectedAccountId = Number(document.getElementById("stmt-account").value);
      state.txFilters.type = document.getElementById("stmt-type").value;
      state.txFilters.q = document.getElementById("stmt-q").value.trim();
      state.txFilters.from = document.getElementById("stmt-from").value;
      state.txFilters.to = document.getElementById("stmt-to").value;
      await loadSelectedTransactions();
      renderActiveTab();
    });

    document.getElementById("stmt-csv").addEventListener("click", () => {
      if (!state.selectedAccountId) return;
      const params = new URLSearchParams({ token: state.token });
      if (state.txFilters.type !== "all") params.set("type", state.txFilters.type);
      if (state.txFilters.from) params.set("from", state.txFilters.from);
      if (state.txFilters.to) params.set("to", state.txFilters.to);
      window.location.href = `/api/accounts/${state.selectedAccountId}/statement.csv?${params.toString()}`;
    });

    document.getElementById("stmt-print").addEventListener("click", () => window.print());
  }

  function renderCustomerFDs(root) {
    const fdRates = state.rates.fd_rates || {};
    root.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Open Fixed Deposit (FD)</h3></div>
        <form id="form-open-fd">
          <div class="grid-2">
            <div class="field"><label>Source Account</label><select name="account_id">${accountOptionsHtml(true)}</select></div>
            <div class="field"><label>Principal Amount (₹)</label><input id="fd-principal" name="principal" type="number" min="100" step="0.01" value="2000" required /></div>
          </div>
          <div class="grid-2">
            <div class="field">
              <label>Tenure &amp; Annual Rate</label>
              <select id="fd-tenure" name="tenure_months">
                <option value="6">6 Months (${pct(fdRates["6"])} p.a.)</option>
                <option value="12" selected>12 Months (${pct(fdRates["12"])} p.a.)</option>
                <option value="24">24 Months (${pct(fdRates["24"])} p.a.)</option>
                <option value="36">36 Months (${pct(fdRates["36"])} p.a.)</option>
              </select>
            </div>
            <div class="field"><label>4-Digit PIN</label><input name="pin" type="password" pattern="\\d{4}" maxlength="4" required /></div>
          </div>
          <div id="fd-preview" class="calc-preview"></div>
          <button class="btn btn-primary" type="submit">Create Fixed Deposit</button>
        </form>
      </div>

      <div class="card">
        <div class="card-header"><h3 class="card-title">Your Fixed Deposits</h3></div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>FD #</th><th>Account</th><th>Principal</th><th>Rate</th><th>Tenure</th><th>Maturity Value</th><th>Matures At</th><th>Status</th><th>Action</th></tr>
            </thead>
            <tbody>
              ${
                state.fixedDeposits.length
                  ? state.fixedDeposits
                      .map(
                        (fd) => `<tr>
                          <td>#${fd.id}</td>
                          <td class="num">${esc(fd.account_number)}</td>
                          <td class="num">${money(fd.principal)}</td>
                          <td class="num">${pct(fd.annual_rate)}</td>
                          <td>${fd.tenure_months} mo</td>
                          <td class="num"><strong>${money(fd.maturity_amount)}</strong></td>
                          <td class="num">${esc(fd.matures_at)}</td>
                          <td><span class="badge badge-${esc(fd.status)}">${esc(fd.status)}</span></td>
                          <td>${
                            fd.status === "active"
                              ? `<button class="btn btn-outline btn-sm redeem-fd-btn" data-fdid="${fd.id}" type="button">Break / Redeem</button>`
                              : "—"
                          }</td>
                        </tr>`
                      )
                      .join("")
                  : `<tr><td colspan="9" style="text-align:center;color:var(--muted);padding:20px;">No fixed deposits yet.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    `;

    const updatePreview = () => {
      const p = Number(document.getElementById("fd-principal").value || 0);
      const t = document.getElementById("fd-tenure").value;
      const r = Number(fdRates[t] || 0);
      const mat = calcFDMaturity(p, r, Number(t));
      const gain = Math.max(0, mat - p);
      document.getElementById("fd-preview").innerHTML = `
        <div class="calc-item"><span>Interest Rate</span><strong>${pct(r)} p.a.</strong></div>
        <div class="calc-item"><span>Estimated Interest</span><strong class="amt-credit num">+${money(gain)}</strong></div>
        <div class="calc-item"><span>Maturity Payout</span><strong class="num">${money(mat)}</strong></div>
      `;
    };
    document.getElementById("fd-principal").addEventListener("input", updatePreview);
    document.getElementById("fd-tenure").addEventListener("change", updatePreview);
    updatePreview();

    document.getElementById("form-open-fd").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api("/api/fixed-deposits", {
          method: "POST",
          body: JSON.stringify({
            account_id: Number(fd.get("account_id")),
            principal: fd.get("principal"),
            tenure_months: Number(fd.get("tenure_months")),
            pin: fd.get("pin"),
          }),
        });
        toast("Fixed Deposit created!");
        await loadAppData();
        renderActiveTab();
      } catch (err) {
        toast(err.message, true);
      }
    });

    root.querySelectorAll(".redeem-fd-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/fixed-deposits/${btn.dataset.fdid}/redeem`, {
            method: "POST",
            body: JSON.stringify({}),
          });
          toast(`FD #${btn.dataset.fdid} ${res.fixed_deposit.status}. Funds credited.`);
          await loadAppData();
          renderActiveTab();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  function renderCustomerLoans(root) {
    const loanRates = state.rates.loan_rates || {};
    root.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">EMI Calculator &amp; Loan Application</h3></div>
        <form id="form-loan-apply">
          <div class="grid-2">
            <div class="field"><label>Disbursement Account</label><select name="account_id">${accountOptionsHtml(true)}</select></div>
            <div class="field">
              <label>Loan Category</label>
              <select id="loan-type" name="loan_type">
                <option value="education">Education Loan (${pct(loanRates.education)} p.a.)</option>
                <option value="home">Home Loan (${pct(loanRates.home)} p.a.)</option>
                <option value="vehicle">Vehicle Loan (${pct(loanRates.vehicle)} p.a.)</option>
                <option value="personal">Personal Loan (${pct(loanRates.personal)} p.a.)</option>
              </select>
            </div>
          </div>
          <div class="grid-3">
            <div class="field"><label>Principal (₹)</label><input id="loan-principal" name="principal" type="number" min="100" step="0.01" value="5000" required /></div>
            <div class="field"><label>Tenure (Months)</label><input id="loan-tenure" name="tenure_months" type="number" min="3" max="360" value="24" required /></div>
            <div class="field"><label>Purpose</label><input name="purpose" type="text" placeholder="Tuition, vehicle, home repair..." /></div>
          </div>
          <div id="loan-preview" class="calc-preview"></div>
          <button class="btn btn-primary" type="submit">Submit Loan Application</button>
        </form>
      </div>

      <div class="card">
        <div class="card-header"><h3 class="card-title">Your Loans</h3></div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Loan #</th><th>Type &amp; Account</th><th>Principal / Rate</th><th>Monthly EMI</th><th>Remaining</th><th>Status</th><th>Action</th></tr>
            </thead>
            <tbody>
              ${
                state.loans.length
                  ? state.loans
                      .map((l) => {
                        const totalPayable = Number(l.emi_amount) * Number(l.tenure_months);
                        const paidPct = totalPayable > 0 ? Math.min(100, Math.round(((totalPayable - Number(l.remaining_balance)) / totalPayable) * 100)) : 0;
                        return `<tr>
                          <td>#${l.id}</td>
                          <td><strong style="text-transform:capitalize;">${esc(l.loan_type)}</strong><br><small style="color:var(--muted)">${esc(l.account_number)}</small></td>
                          <td class="num">${money(l.principal)}<br><small style="color:var(--muted)">${pct(l.annual_rate)} &bull; ${l.tenure_months}m</small></td>
                          <td class="num">${money(l.emi_amount)}/mo</td>
                          <td class="num">
                            <strong>${money(l.remaining_balance)}</strong>
                            <div class="progress-track"><div class="progress-fill" style="width:${paidPct}%"></div></div>
                          </td>
                          <td><span class="badge badge-${esc(l.status)}">${esc(l.status)}</span><br><small style="color:var(--muted)">${esc(l.admin_remark || "")}</small></td>
                          <td>${
                            l.status === "active"
                              ? `<button class="btn btn-primary btn-sm pay-loan-btn" data-loanid="${l.id}" data-emi="${l.emi_amount}" data-rem="${l.remaining_balance}" type="button">Pay EMI</button>`
                              : "—"
                          }</td>
                        </tr>`;
                      })
                      .join("")
                  : `<tr><td colspan="7" style="text-align:center;color:var(--muted);padding:20px;">No loan applications yet.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    `;

    const updateLoanPreview = () => {
      const type = document.getElementById("loan-type").value;
      const p = Number(document.getElementById("loan-principal").value || 0);
      const t = Number(document.getElementById("loan-tenure").value || 0);
      const r = Number(loanRates[type] || 0);
      const emi = calcEMI(p, r, t);
      const total = emi * t;
      const interest = Math.max(0, total - p);
      document.getElementById("loan-preview").innerHTML = `
        <div class="calc-item"><span>Monthly EMI</span><strong class="num">${money(emi)}</strong></div>
        <div class="calc-item"><span>Total Interest</span><strong class="num">${money(interest)}</strong></div>
        <div class="calc-item"><span>Total Payable</span><strong class="num">${money(total)}</strong></div>
      `;
    };
    document.getElementById("loan-type").addEventListener("change", updateLoanPreview);
    document.getElementById("loan-principal").addEventListener("input", updateLoanPreview);
    document.getElementById("loan-tenure").addEventListener("input", updateLoanPreview);
    updateLoanPreview();

    document.getElementById("form-loan-apply").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api("/api/loans/apply", {
          method: "POST",
          body: JSON.stringify({
            account_id: Number(fd.get("account_id")),
            loan_type: fd.get("loan_type"),
            principal: fd.get("principal"),
            tenure_months: Number(fd.get("tenure_months")),
            purpose: fd.get("purpose"),
          }),
        });
        toast("Loan application submitted for Admin approval.");
        await loadAppData();
        renderActiveTab();
      } catch (err) {
        toast(err.message, true);
      }
    });

    root.querySelectorAll(".pay-loan-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const loanId = btn.dataset.loanid;
        const suggested = Math.min(Number(btn.dataset.emi), Number(btn.dataset.rem)).toFixed(2);
        const body = openModal(
          `Repay Loan #${loanId}`,
          `<form id="modal-repay-form">
            <div class="field"><label>Repayment Amount (₹) — Remaining: ${money(btn.dataset.rem)}</label><input name="amount" type="number" min="0.01" max="${esc(btn.dataset.rem)}" step="0.01" value="${esc(suggested)}" required /></div>
            <div class="field"><label>4-Digit Transaction PIN</label><input name="pin" type="password" pattern="\\d{4}" maxlength="4" required /></div>
            <button class="btn btn-primary btn-full" type="submit">Pay Installment</button>
          </form>`
        );
        body.querySelector("form").addEventListener("submit", async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api(`/api/loans/${loanId}/repay`, {
              method: "POST",
              body: JSON.stringify({ amount: fd.get("amount"), pin: fd.get("pin") }),
            });
            closeModal();
            toast(`Repayment applied to Loan #${loanId}.`);
            await loadAppData();
            renderActiveTab();
          } catch (err) {
            toast(err.message, true);
          }
        });
      });
    });
  }

  function renderCustomerProfile(root) {
    const u = state.user;
    root.innerHTML = `
      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Personal Details</h3></div>
          <form id="form-profile">
            <div class="field"><label>Full Name</label><input name="full_name" value="${esc(u.full_name)}" required /></div>
            <div class="field"><label>Email</label><input name="email" type="email" value="${esc(u.email)}" required /></div>
            <div class="field"><label>Phone</label><input name="phone" value="${esc(u.phone)}" required /></div>
            <div class="field"><label>Address</label><input name="address" value="${esc(u.address)}" /></div>
            <button class="btn btn-primary" type="submit">Save Profile</button>
          </form>
        </div>

        <div class="card">
          <div class="card-header"><h3 class="card-title">Security &amp; Transaction PIN</h3></div>
          <form id="form-creds">
            <div class="field"><label>Current Password</label><input name="current_password" type="password" required /></div>
            <div class="field"><label>New Password (leave blank to keep)</label><input name="new_password" type="password" minlength="6" /></div>
            <div class="field"><label>New 4-Digit PIN (leave blank to keep)</label><input name="new_pin" type="password" pattern="\\d{4}" maxlength="4" /></div>
            <button class="btn btn-outline" type="submit">Update Credentials</button>
          </form>
        </div>
      </div>
    `;

    document.getElementById("form-profile").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api("/api/profile", {
          method: "POST",
          body: JSON.stringify(Object.fromEntries(fd.entries())),
        });
        state.user = res.user;
        toast("Profile updated.");
        renderApp();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("form-creds").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api("/api/profile/credentials", {
          method: "POST",
          body: JSON.stringify(Object.fromEntries(fd.entries())),
        });
        e.target.reset();
        toast("Password / PIN updated.");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  // ---------- Admin Views ----------
  function renderAdminOverview(root) {
    const ov = state.adminOverview;
    const s = ov.stats;
    root.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Total Bank Deposits</div><div class="kpi-value num">${money(s.total_deposits)}</div><div class="kpi-note">${s.active_accounts} active accounts</div></div>
        <div class="kpi-card"><div class="kpi-label">Pending Account Approvals</div><div class="kpi-value num">${s.pending_accounts}</div><div class="kpi-note">${s.total_customers} registered customers</div></div>
        <div class="kpi-card"><div class="kpi-label">Active Loan Portfolio</div><div class="kpi-value num">${money(s.active_loan_portfolio)}</div><div class="kpi-note">${s.pending_loans} pending loan(s)</div></div>
        <div class="kpi-card"><div class="kpi-label">Active FD Pool</div><div class="kpi-value num">${money(s.active_fd_total)}</div><div class="kpi-note">${s.total_transactions} total ledger entries</div></div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Savings Interest Distribution</h3>
        </div>
        <p style="color:var(--muted);margin-bottom:14px;font-size:0.92rem;">
          Calculate and credit interest across all active Savings accounts based on each account's annual rate (4.00% p.a.).
        </p>
        <div class="action-row">
          <button id="btn-int-monthly" class="btn btn-primary" type="button">Apply Monthly Interest (rate / 12)</button>
          <button id="btn-int-annual" class="btn btn-outline" type="button">Apply Annual Interest (full rate)</button>
        </div>
      </div>
    `;

    const runInterest = async (period) => {
      try {
        const res = await api("/api/admin/interest/apply", {
          method: "POST",
          body: JSON.stringify({ period }),
        });
        toast(`Credited ${money(res.total_interest)} across ${res.credited_accounts} savings account(s).`);
        await loadAppData();
        renderApp();
      } catch (err) {
        toast(err.message, true);
      }
    };
    document.getElementById("btn-int-monthly").addEventListener("click", () => runInterest("monthly"));
    document.getElementById("btn-int-annual").addEventListener("click", () => runInterest("annual"));
  }

  function renderAdminAccounts(root) {
    const accounts = state.adminOverview.accounts;
    root.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">All Customer Accounts (${accounts.length})</h3></div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Account #</th><th>Customer</th><th>Type</th><th>Balance</th><th>Status</th><th>Actions</th></tr>
            </thead>
            <tbody>
              ${accounts
                .map((a) => {
                  let actions = "";
                  if (a.status === "pending") {
                    actions = `
                      <button class="btn btn-primary btn-sm adm-acc-btn" data-id="${a.id}" data-status="active" type="button">Approve</button>
                      <button class="btn btn-danger btn-sm adm-acc-btn" data-id="${a.id}" data-status="closed" type="button">Reject</button>
                    `;
                  } else if (a.status === "active") {
                    actions = `
                      <button class="btn btn-warn btn-sm adm-acc-btn" data-id="${a.id}" data-status="frozen" type="button">Freeze</button>
                      <button class="btn btn-outline btn-sm adm-acc-btn" data-id="${a.id}" data-status="closed" type="button">Close</button>
                    `;
                  } else if (a.status === "frozen") {
                    actions = `
                      <button class="btn btn-primary btn-sm adm-acc-btn" data-id="${a.id}" data-status="active" type="button">Unfreeze</button>
                      <button class="btn btn-outline btn-sm adm-acc-btn" data-id="${a.id}" data-status="closed" type="button">Close</button>
                    `;
                  } else {
                    actions = "—";
                  }
                  return `<tr>
                    <td class="num"><code>${esc(a.account_number)}</code></td>
                    <td><strong>${esc(a.full_name)}</strong><br><small style="color:var(--muted)">@${esc(a.username)}</small></td>
                    <td style="text-transform:capitalize;">${esc(a.account_type)}</td>
                    <td class="num"><strong>${money(a.balance)}</strong></td>
                    <td><span class="badge badge-${esc(a.status)}">${esc(a.status)}</span></td>
                    <td><div class="action-row">${actions}</div></td>
                  </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;

    root.querySelectorAll(".adm-acc-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/admin/accounts/${btn.dataset.id}/status`, {
            method: "POST",
            body: JSON.stringify({ status: btn.dataset.status }),
          });
          toast(`Account status updated to '${btn.dataset.status}'.`);
          await loadAppData();
          renderApp();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  function renderAdminLoans(root) {
    const loans = state.adminOverview.loans;
    root.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Loan Applications &amp; Portfolio (${loans.length})</h3></div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>ID</th><th>Applicant</th><th>Loan Details</th><th>EMI / Tenure</th><th>Remaining</th><th>Status</th><th>Decision</th></tr>
            </thead>
            <tbody>
              ${loans
                .map((l) => {
                  const actions =
                    l.status === "pending"
                      ? `<div class="action-row">
                          <button class="btn btn-primary btn-sm adm-loan-btn" data-id="${l.id}" data-dec="approve" type="button">Approve &amp; Disburse</button>
                          <button class="btn btn-danger btn-sm adm-loan-btn" data-id="${l.id}" data-dec="reject" type="button">Reject</button>
                        </div>`
                      : esc(l.admin_remark || "—");
                  return `<tr>
                    <td>#${l.id}</td>
                    <td><strong>${esc(l.full_name)}</strong><br><small style="color:var(--muted)">${esc(l.account_number)}</small></td>
                    <td><strong style="text-transform:capitalize;">${esc(l.loan_type)}</strong> — <span class="num">${money(l.principal)}</span><br><small style="color:var(--muted)">${esc(l.purpose)}</small></td>
                    <td class="num">${money(l.emi_amount)}/mo<br><small style="color:var(--muted)">${l.tenure_months} mo @ ${pct(l.annual_rate)}</small></td>
                    <td class="num">${money(l.remaining_balance)}</td>
                    <td><span class="badge badge-${esc(l.status)}">${esc(l.status)}</span></td>
                    <td>${actions}</td>
                  </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;

    root.querySelectorAll(".adm-loan-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const decision = btn.dataset.dec;
        const remark =
          decision === "approve" ? "Approved after underwriting check" : "Declined by bank review";
        try {
          await api(`/api/admin/loans/${btn.dataset.id}/decide`, {
            method: "POST",
            body: JSON.stringify({ decision, remark }),
          });
          toast(`Loan #${btn.dataset.id} ${decision}d.`);
          await loadAppData();
          renderApp();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  function renderAdminCustomersAndFDs(root) {
    const { customers, fixed_deposits } = state.adminOverview;
    root.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Customer Directory (${customers.length})</h3></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Name</th><th>Username</th><th>Email</th><th>Phone</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>
              ${customers
                .map(
                  (c) => `<tr>
                    <td><strong>${esc(c.full_name)}</strong></td>
                    <td>@${esc(c.username)}</td>
                    <td>${esc(c.email)}</td>
                    <td>${esc(c.phone)}</td>
                    <td><span class="badge ${c.is_active ? "badge-active" : "badge-closed"}">${c.is_active ? "Active" : "Disabled"}</span></td>
                    <td><button class="btn btn-outline btn-sm adm-cust-btn" data-id="${c.id}" data-next="${c.is_active ? "0" : "1"}" type="button">${
                      c.is_active ? "Disable" : "Enable"
                    }</button></td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h3 class="card-title">Fixed Deposits (${fixed_deposits.length})</h3></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>FD #</th><th>Customer</th><th>Account</th><th>Principal</th><th>Maturity Value</th><th>Status</th><th>Demo Payout</th></tr></thead>
            <tbody>
              ${fixed_deposits
                .map(
                  (f) => `<tr>
                    <td>#${f.id}</td>
                    <td>${esc(f.full_name)}</td>
                    <td class="num">${esc(f.account_number)}</td>
                    <td class="num">${money(f.principal)}</td>
                    <td class="num"><strong>${money(f.maturity_amount)}</strong></td>
                    <td><span class="badge badge-${esc(f.status)}">${esc(f.status)}</span></td>
                    <td>${
                      f.status === "active"
                        ? `<button class="btn btn-primary btn-sm adm-fd-btn" data-id="${f.id}" type="button">Simulate Maturity &amp; Payout</button>`
                        : "—"
                    }</td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;

    root.querySelectorAll(".adm-cust-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/admin/customers/${btn.dataset.id}/active`, {
            method: "POST",
            body: JSON.stringify({ is_active: btn.dataset.next === "1" }),
          });
          toast("Customer access updated.");
          await loadAppData();
          renderApp();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    root.querySelectorAll(".adm-fd-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/fixed-deposits/${btn.dataset.id}/redeem`, {
            method: "POST",
            body: JSON.stringify({ force_mature: true }),
          });
          toast(`FD #${btn.dataset.id} matured and credited.`);
          await loadAppData();
          renderApp();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  function renderAdminAudit(root) {
    const logs = state.adminOverview.audit_logs;
    root.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Recent Audit Logs (Last 50)</h3></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Timestamp (UTC)</th><th>Actor</th><th>Action</th><th>Target</th><th>Details</th></tr></thead>
            <tbody>
              ${logs
                .map(
                  (l) => `<tr>
                    <td class="num">${esc(l.created_at)}</td>
                    <td>@${esc(l.actor_username || "system")}</td>
                    <td><code>${esc(l.action)}</code></td>
                    <td>${esc(l.target_type)} #${esc(l.target_id)}</td>
                    <td>${esc(l.details)}</td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  // ---------- Event Wiring & Boot ----------
  function bindGlobalEvents() {
    const tabLogin = document.getElementById("tab-login");
    const tabReg = document.getElementById("tab-register");
    const loginForm = document.getElementById("login-form");
    const regForm = document.getElementById("register-form");

    tabLogin.addEventListener("click", () => {
      tabLogin.classList.add("active");
      tabReg.classList.remove("active");
      loginForm.classList.remove("hidden");
      regForm.classList.add("hidden");
    });

    tabReg.addEventListener("click", () => {
      tabReg.classList.add("active");
      tabLogin.classList.remove("active");
      regForm.classList.remove("hidden");
      loginForm.classList.add("hidden");
    });

    document.querySelectorAll(".btn-demo").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api("/api/auth/login", {
            method: "POST",
            body: JSON.stringify({
              identifier: btn.dataset.demoUser,
              password: btn.dataset.demoPass,
            }),
          });
          setSession(res.token, res.user);
          await loadAppData();
          renderApp();
          toast(`Signed in as ${res.user.full_name}`);
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({
            identifier: document.getElementById("login-identifier").value,
            password: document.getElementById("login-password").value,
          }),
        });
        setSession(res.token, res.user);
        await loadAppData();
        renderApp();
        toast(`Welcome back, ${res.user.full_name}`);
      } catch (err) {
        toast(err.message, true);
      }
    });

    regForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/auth/register", {
          method: "POST",
          body: JSON.stringify({
            full_name: document.getElementById("reg-fullname").value,
            username: document.getElementById("reg-username").value,
            email: document.getElementById("reg-email").value,
            phone: document.getElementById("reg-phone").value,
            address: document.getElementById("reg-address").value,
            account_type: document.getElementById("reg-account-type").value,
            initial_deposit: document.getElementById("reg-deposit").value,
            password: document.getElementById("reg-password").value,
            pin: document.getElementById("reg-pin").value,
          }),
        });
        toast(`Registered! Account ${res.account.account_number} is pending admin approval.`);
        regForm.reset();
        tabLogin.click();
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("logout-btn").addEventListener("click", async () => {
      try {
        await api("/api/auth/logout", { method: "POST", body: "{}" });
      } catch {
        // ignore
      }
      clearSession();
      toast("Signed out.");
    });

    document.getElementById("refresh-btn").addEventListener("click", async () => {
      try {
        await loadAppData();
        renderApp();
        toast("Dashboard refreshed.");
      } catch (err) {
        toast(err.message, true);
      }
    });

    document.getElementById("modal-close").addEventListener("click", closeModal);
    document.getElementById("modal-backdrop").addEventListener("click", (e) => {
      if (e.target.id === "modal-backdrop") closeModal();
    });
  }

  async function boot() {
    bindGlobalEvents();
    if (!state.token) {
      renderAuth();
      return;
    }
    try {
      const me = await api("/api/auth/me");
      state.user = me.user;
      state.activeTab = me.user.role === "admin" ? "admin_overview" : "overview";
      await loadAppData();
      renderApp();
    } catch {
      clearSession();
    }
  }

  boot();
})();
