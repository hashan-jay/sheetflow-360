# Sheetflow 360

Sheetflow 360 is a private operations console for live deposits, withdrawals, customer records, bank balances, and bank transfers. It reads brand transaction data into PostgreSQL and writes completed rows to the Google Sheet configured for the selected group.

## Tech stack

| Layer | Technology |
| --- | --- |
| Frontend | React 19 and Vite 6 |
| Backend | Django 6 and Django REST Framework |
| API docs | OpenAPI 3 via `drf-spectacular`, UI via Scalar |
| Database | PostgreSQL 19, database `finance_sheet` |
| Cache | Redis, database `2` |
| Sheets | Google Sheets API through a per-group service-account JSON key |
| Auth | Token authentication for the console users |

The interface is served by Vite. The API is served by Django. PostgreSQL stores brands, transactions, customers, bank ledgers, and sheet settings. Redis holds the live dashboard snapshot so the screen can refresh without rereading the whole day from the database on every tick.

## How it is built

The React app in `frontend` is the console: sign-in, the transaction dashboard, System Settings, customers, bank transfers, and users. It talks only to the Django API under `/api`. On phones, the header uses a hamburger menu; desktop keeps the full top bar.

The Django project in `backend` is split into `accounts` and `brands`. `accounts` handles sign-in and console users. `brands` loads each day's transactions, keeps the bank ledger, and writes to the Google Sheet slots saved for that group. A background poller and sheet writer start only when the Django development server is running.

Completed deposits are written when they are stored. A deposit whose remark is CLAIMED DEPOSIT, or whose date, bank, customer, and amount match one open UNCLAIM row, is not written on the day tab. That row is filled instead: New STATUS becomes Claimed Depo, ID becomes the deposit id, Date becomes the deposit day, PLAYER becomes the player id, and COMPANY becomes the brand name. Staff is left for finance. Rows that finance mark Unclaim, NF, or HOLD on the day tab are copied to UNCLAIM with date, time, bank, customer, amount, status, and that NF or HOLD id. Withdrawals stay in **Processing to the sheet** until an operator sends or splits them. The Bank cell is the bank name and the account name together, or the payment method when the row uses a gateway. Matching ignores registration filler words, then writes the dropdown entry itself, including any spaces the sheet uses, so that entry is the one selected.

Sheet writing keeps normal deposits and claimed deposits apart. **Deposit** lists deposits that are not marked CLAIMED DEPOSIT. **Claimed Deposit** uses the same three columns for the marked transactions. Statistics uses that same split. **Completed deposits** counts only normal completed deposits. **Claimed deposits** is its own card; selecting it lists those transactions for the day. The full transaction list still includes them. Net completed is the completed deposit total plus the completed withdrawal total.

The writing progress on the dashboard keeps a short-lived copy of the transaction ids already on the sheet and adds an id as soon as its row is placed. That refresh does not read the whole sheet on every tick, so it does not hold up the next deposit. A new row is written with every cashbook field. After that ID is on the sheet, Bank, name, amount, status, owner, and the other cells stay as edited. If that ID is removed or changed to a value this system does not have, the transaction is written again with all of its fields.

Below Statistics, **Claim deposits** lists the detected CLAIMED DEPOSIT transactions for the selected date, with the processing count and the count already written on UNCLAIM. The date control opens on the current Sydney date, and its calendar opens fully above that section. Under it, the dashboard shows the group's **UNCLAIM** tab. The table lists sheet, name, date, time, bank, customer, amount, status, new status, id, player, company, and staff. It is display only and does not change the sheet.

Each group keeps its own sheet links, row ranges, service-account file name, and brand API keys. Groups can be added, renamed, or removed from the console. Removing a group deletes that group's brands, transactions, customers, and sheet settings in this database. The last remaining group is kept so the console always has one group. Sheet writes run only for groups that have a valid credentials file under `secrets`.

## API documentation (Scalar)

Interactive API docs are served by the backend with Scalar, generated from the live OpenAPI schema.

| Resource | Address |
| --- | --- |
| Scalar UI | `http://127.0.0.1:8021/api/docs/` |
| OpenAPI schema (JSON) | `http://127.0.0.1:8021/api/schema/?format=json` |

Most endpoints need a token from `POST /api/auth/login/`. In Scalar, set the Authorization header to `Token <your-token>`.

With the Vite frontend running, the same paths are also reachable through the proxy, for example `http://127.0.0.1:5177/api/docs/`.

## Clone and run on a new PC

Install Git, Python 3, Node.js, PostgreSQL, and Redis first. Then clone the repository and install the project dependencies:

```powershell
git clone https://github.com/hashan-jay/sheetflow-360.git
cd sheetflow-360
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

`setup.ps1` creates `backend\.venv`, installs the Python and frontend packages, creates `backend\.env` from `backend\.env.example` when that file is missing, creates the `finance_sheet` database when it is missing, and applies migrations. It leaves an existing `backend\.env` file unchanged. After setup, set `POSTGRES_PASSWORD` and the brand keys in `backend\.env` if this PC needs different values.

Start the four services from the project folder, each in its own terminal:

```powershell
powershell -ExecutionPolicy Bypass -File .\start-postgres.ps1
powershell -ExecutionPolicy Bypass -File .\start-redis.ps1
powershell -ExecutionPolicy Bypass -File .\start-backend.ps1
powershell -ExecutionPolicy Bypass -File .\start-frontend.ps1
```

If a service is already running, its start script reports that and exits without restarting it. Open `http://127.0.0.1:5177`. Sign in with `ADMIN_USERNAME` and `ADMIN_PASSWORD` from `backend/.env`.

| Service | Address |
| --- | --- |
| Frontend | `127.0.0.1:5177` |
| API | `127.0.0.1:8021` |
| Scalar API docs | `127.0.0.1:8021/api/docs/` |
| PostgreSQL | `127.0.0.1:5432`, database `finance_sheet` |
| Redis | `127.0.0.1:6379`, database `2` |

Vite proxies `/api` to `127.0.0.1:8021`. On a machine that is already set up, run the four start scripts again after a reboot.

## How to use it

1. Sign in on the console.
2. Choose the group tab (on mobile, open the menu first). The white header shows that group name.
3. Open **System Settings**.
4. Enter the service-account JSON file name that exists in the `secrets` folder, then save it.
5. Share each Google Sheet with that service account as an editor.
6. Paste the sheet link, set the deposit and withdrawal row ranges, and save both.
7. Leave **Auto Sync** on to write new completed rows, or use **Sync with Google Sheet** for the selected sync date.
8. Return to the dashboard, pick the date and brand, and review deposits, withdrawals, and the status log.
9. Use **Sheet writing** to see rows received from the API, rows still being written, and rows already on the sheet. **Deposit** shows normal deposits. **Claimed Deposit** uses those same three columns for transactions marked CLAIMED DEPOSIT.
10. Review **Statistics** under the transaction list. **Completed deposits** counts normal completed deposits. **Claimed deposits** counts the marked transactions; select that card to list them. **Claim deposits**, directly beneath Statistics, lists that date's detected CLAIMED DEPOSIT transactions and how many are still processing or already written on UNCLAIM. The date selector opens on the current Sydney date. **UNCLAIM**, under that section, shows the UNCLAIM tab.

The status log keeps three lines visible. Scroll inside the box to read older lines. Each line has the Sydney date and time.

## Credentials and local files

Brand API keys, the admin password, and the Django secret live in `backend/.env`. Google service-account files live in `secrets` and are named from System Settings. Do not commit `.env` or the `secrets` folder. If a password contains `#`, keep the whole value in quotes so it is read in full.

## Legal use

Sheetflow 360 is an internal operations tool. Use it only for brands, bank accounts, customer records, and spreadsheets that you are authorized to access and update.

You are responsible for:

- the brand API credentials stored in this system
- sharing Google Sheets only with a service account you control
- the accuracy of deposits, withdrawals, and bank totals written to those sheets
- complying with the contracts and privacy rules that apply to the customer and payment data you process

Do not use this system to access an account, spreadsheet, or database you are not allowed to use. The software records and displays data supplied by the configured APIs and by the people who operate the console. It does not grant any right to a third-party brand, bank, or Google account.

## Copyright

Copyright © 2026 Sheetflow 360. All rights reserved.

This console, including its Django API, React interface, and operating workflow, is the work of the Sheetflow 360 developer who commissioned and operates this system. No part of this project may be copied, republished, or presented as another product without that developer's permission.
