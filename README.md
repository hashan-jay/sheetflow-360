# Sheetflow 360

Sheetflow 360 is a private operations console for live deposits, withdrawals, customer records, bank balances, and bank transfers. It reads brand transaction data into PostgreSQL and writes completed rows to the Google Sheet configured for the selected group.

This README is the full path from a blank Windows PC to a running console: what the system is, what to install, how to clone and set it up, how to start it, and how to use it.

## Contents

1. [What this system does](#what-this-system-does)
2. [Tech stack](#tech-stack)
3. [How it is built](#how-it-is-built)
4. [Prepare a new Windows PC](#prepare-a-new-windows-pc)
5. [Clone the repository](#clone-the-repository)
6. [Copy private files onto the PC](#copy-private-files-onto-the-pc)
7. [First-time setup](#first-time-setup)
8. [Start the system](#start-the-system)
9. [Open the console](#open-the-console)
10. [How to use it](#how-to-use-it)
11. [Dashboard and sheet writing](#dashboard-and-sheet-writing)
12. [API documentation (Scalar)](#api-documentation-scalar)
13. [Daily restart](#daily-restart)
14. [Credentials and local files](#credentials-and-local-files)
15. [If setup or start fails](#if-setup-or-start-fails)
16. [Legal use](#legal-use)
17. [Copyright](#copyright)

## What this system does

The React console is the screen operators use. The Django API loads each day's brand transactions, stores them in PostgreSQL, keeps bank ledgers, and writes completed rows to Google Sheets. Redis holds the live dashboard snapshot so the screen can refresh without rereading the whole day from the database on every tick.

Each PC runs its own local copy:

- its own PostgreSQL database
- its own Redis cache
- its own `backend\.env` and `secrets` files

Copying the code onto another PC does not copy that PC's transaction history. Each machine starts with its own empty `finance_sheet` database unless you restore a PostgreSQL backup.

## Tech stack

| Layer | Technology |
| --- | --- |
| Frontend | React 19 and Vite 6 |
| Backend | Django 6 and Django REST Framework |
| API docs | OpenAPI 3 via `drf-spectacular`, UI via Scalar |
| Database | PostgreSQL 19, database `finance_sheet` |
| Cache | Redis 5, database `2` |
| Sheets | Google Sheets API through a per-group service-account JSON key |
| Auth | Token authentication for the console users |

The interface is served by Vite. The API is served by Django. PostgreSQL stores brands, transactions, customers, bank ledgers, and sheet settings.

## How it is built

The React app in `frontend` is the console: sign-in, the transaction dashboard, System Settings, customers, bank transfers, and users. It talks only to the Django API under `/api`. On phones, the header uses a hamburger menu; desktop keeps the full top bar.

The Django project in `backend` is split into `accounts` and `brands`. `accounts` handles sign-in and console users. `brands` loads each day's transactions, keeps the bank ledger, and writes to the Google Sheet slots saved for that group. A background poller and sheet writer start only when the Django development server is running.

Each group keeps its own sheet links, row ranges, service-account file name, and brand API keys. Groups can be added, renamed, or removed from the console. Removing a group deletes that group's brands, transactions, customers, and sheet settings in this database. The last remaining group is kept so the console always has one group. Sheet writes run only for groups that have a valid credentials file under `secrets`.

The start and setup scripts are PowerShell files in the project root. They expect a 64-bit Windows PC with Git, Python, Node.js, PostgreSQL, and Redis already installed.

## Prepare a new Windows PC

Install the software in this section **before** cloning the repository. Django, React, and the Python and npm packages are installed later by `setup.ps1`. An IDE is optional for running the console.

These instructions match the project's start scripts, which look for Windows services and for Redis in folders such as `C:\Redis` and `D:\Redis`.

### PC requirements

| Requirement | Needed for |
| --- | --- |
| 64-bit Windows 10 or Windows 11 | The PowerShell start scripts |
| Administrator rights | Installing Git, Python, Node.js, PostgreSQL, and Redis |
| Internet access | Clone, `pip`, `npm`, brand APIs, and Google Sheets |
| PowerShell | `setup.ps1` and the four start scripts |
| A current browser | Opening the console |

The following ports must be free on that PC:

| Port | Used by |
| --- | --- |
| `5432` | PostgreSQL |
| `6379` | Redis |
| `8021` | Django API |
| `5177` | React frontend |

### Must install

| Software | Version | Why it is needed | Where to get it |
| --- | --- | --- | --- |
| Git for Windows | Latest | Clone the repository | [git-scm.com/download/win](https://git-scm.com/download/win) |
| Python | **3.14**, 64-bit | Django backend. This project installs Django 6.0, which supports Python 3.12, 3.13, and 3.14 | [python.org/downloads](https://www.python.org/downloads/) |
| Node.js | **26 LTS**, 64-bit, includes npm | React and Vite frontend | [nodejs.org](https://nodejs.org/) |
| PostgreSQL | **19**, 64-bit | Main database `finance_sheet` | [postgresql.org/download/windows](https://www.postgresql.org/download/windows/) |
| Redis for Windows | **5.0.14.1** | Live dashboard cache. The backend connects with Redis protocol 2, which matches Redis 5 | [Redis-x64-5.0.14.1.msi](https://github.com/tporadowski/redis/releases/download/v5.0.14.1/Redis-x64-5.0.14.1.msi) |
| Browser | Chrome, Edge, or Firefox | Open `http://127.0.0.1:5177` | Already on most PCs |

Windows already includes PowerShell. You do not need to install Django, React, Vite, Docker, Java, Visual Studio, or a database GUI to run this software.

### Install settings that prevent errors

**Python**

- Tick **Add python.exe to PATH**.
- Leave **pip** and **venv** enabled.
- After install, close PowerShell, open a new window, and run `python --version`.

**Node.js**

- Use the LTS installer.
- Leave **Add to PATH** enabled.
- After install, close PowerShell, open a new window, and run `node --version` and `npm --version`.

**PostgreSQL 19**

- Keep the default port **5432**.
- Keep **Command Line Tools** installed.
- Set a password for the `postgres` user and write it down. The same password goes in `backend\.env` as `POSTGRES_PASSWORD`.
- Leave the Windows service installed so PostgreSQL can start with Windows.
- pgAdmin is optional. The console does not need it to run.

**Redis 5.0.14.1**

- Install Redis 5. The backend is written for Redis 5.
- If the installer offers a Windows service, install it and leave it set to start automatically.
- Prefer `C:\Redis` or `D:\Redis`. `start-redis.ps1` looks on PATH, then in `D:\Redis`, `C:\Redis`, Program Files, and Local AppData.
- Keep port **6379**.

**Git**

- Default installer options are fine.
- After install, run `git --version`.

### Optional: IDE and extensions

The console runs from the start scripts and a browser. An IDE is only needed if someone will edit the code on that PC.

If you want an editor, install one of these:

- [Visual Studio Code](https://code.visualstudio.com/)
- Cursor

Useful extensions, all optional:

- **Python** from Microsoft
- **Pylance**
- **ESLint** or **Prettier**, if you will edit the React files

### Check the installs before cloning

Open a **new** PowerShell window and run:

```powershell
git --version
python --version
node --version
npm --version
Get-Service postgresql*
Get-Service redis
```

You want Git, Python 3.14.x, Node 26.x, npm, a PostgreSQL 19 service, and Redis. If `python` or `node` is not recognized, PATH was not set. Reinstall with PATH enabled, then open a new terminal.

## Clone the repository

From the folder where this PC should keep the project:

```powershell
git clone https://github.com/hashan-jay/sheetflow-360.git
cd sheetflow-360
```

Git does **not** download these local files:

- `backend\.env`
- the `secrets` folder
- `backend\.venv`
- `frontend\node_modules`

`setup.ps1` creates the virtual environment and installs packages. You still need to copy `.env` and the Google service-account files, as described in the next section.

## Copy private files onto the PC

Do this after cloning and **before** `setup.ps1` if you already have a working `.env` from another PC.

1. Copy `backend\.env` into `backend\`.
2. Copy the Google service-account JSON files into the `secrets` folder, for example `secrets\google-sheets.json`.
3. Set `POSTGRES_PASSWORD` in `backend\.env` to **this PC's** PostgreSQL password.

If this is a brand-new install and you do not yet have a `.env` file, `setup.ps1` will create one from `backend\.env.example`. After that, fill in `POSTGRES_PASSWORD`, `ADMIN_PASSWORD`, and the brand keys, then run setup again.

If a password contains `#`, keep the whole value in quotes so it is read in full.

`setup.ps1` leaves an existing `backend\.env` file unchanged. Copy the real `.env` first so setup does not create a blank one from the example.

## First-time setup

From the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

`setup.ps1` does the following:

- checks that `python`, `node`, and `npm` are available
- creates `backend\.venv` and installs the Python packages from `backend\requirements.txt`
- installs the frontend packages from `frontend\package.json`
- creates `backend\.env` from `backend\.env.example` when `.env` is missing
- creates the `secrets` folder when it is missing
- starts PostgreSQL and Redis if they are not already running
- creates the `finance_sheet` database when it is missing
- applies migrations
- creates the first admin user from `ADMIN_USERNAME` and `ADMIN_PASSWORD` when the user table is empty

You do not install Django, React, Vite, or the other project libraries by hand.

If setup reports that PostgreSQL could not be opened, set `POSTGRES_PASSWORD` in `backend\.env` to this PC's password and run `setup.ps1` again.

## Start the system

Start the four services from the project folder, each in its own terminal:

```powershell
powershell -ExecutionPolicy Bypass -File .\start-postgres.ps1
powershell -ExecutionPolicy Bypass -File .\start-redis.ps1
powershell -ExecutionPolicy Bypass -File .\start-backend.ps1
powershell -ExecutionPolicy Bypass -File .\start-frontend.ps1
```

If a service is already running, its start script reports that and exits without restarting it.

`start-backend.ps1` also starts PostgreSQL and Redis when they are stopped, then applies migrations and runs the Django development server on `127.0.0.1:8021`. Leave the backend and frontend terminals open while the console is in use.

## Open the console

Open [http://127.0.0.1:5177](http://127.0.0.1:5177). Sign in with `ADMIN_USERNAME` and `ADMIN_PASSWORD` from `backend\.env`.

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

## Dashboard and sheet writing

Sheet writing keeps normal deposits and claimed deposits apart. **Deposit** lists deposits that are not marked CLAIMED DEPOSIT. **Claimed Deposit** uses the same three columns for the marked transactions. Statistics uses that same split. **Completed deposits** counts only normal completed deposits. **Claimed deposits** is its own card; selecting it lists those transactions for the day. The full transaction list still includes them. Net completed is the completed deposit total plus the completed withdrawal total.

The writing progress on the dashboard keeps a short-lived copy of the transaction ids already on the sheet and adds an id as soon as its row is placed. That refresh does not read the whole sheet on every tick, so it does not hold up the next deposit. A new row is written with every cashbook field. After that ID is on the sheet, Bank, name, amount, status, owner, and the other cells stay as edited. If that ID is removed or changed to a value this system does not have, the transaction is written again with all of its fields.

Below Statistics, **Claim deposits** lists the detected CLAIMED DEPOSIT transactions for the selected date, with the processing count and the count already written on UNCLAIM. The date control opens on the current Sydney date, and its calendar opens fully above that section. Under it, the dashboard shows the group's **UNCLAIM** tab. The table lists sheet, name, date, time, bank, customer, amount, status, new status, id, player, company, and staff. It is display only and does not change the sheet.

## API documentation (Scalar)

Interactive API docs are served by the backend with Scalar, generated from the live OpenAPI schema.

| Resource | Address |
| --- | --- |
| Scalar UI | `http://127.0.0.1:8021/api/docs/` |
| OpenAPI schema (JSON) | `http://127.0.0.1:8021/api/schema/?format=json` |

Most endpoints need a token from `POST /api/auth/login/`. In Scalar, set the Authorization header to `Token <your-token>`.

With the Vite frontend running, the same paths are also reachable through the proxy, for example `http://127.0.0.1:5177/api/docs/`.

## Daily restart

After the PC has been set up once, a reboot only needs the four start scripts:

```powershell
powershell -ExecutionPolicy Bypass -File .\start-postgres.ps1
powershell -ExecutionPolicy Bypass -File .\start-redis.ps1
powershell -ExecutionPolicy Bypass -File .\start-backend.ps1
powershell -ExecutionPolicy Bypass -File .\start-frontend.ps1
```

Run `setup.ps1` again after a fresh clone, or when Python or frontend packages need to be installed again. Setup does not replace an existing `backend\.env` file.

## Credentials and local files

Brand API keys, the admin password, and the Django secret live in `backend/.env`. Google service-account files live in `secrets` and are named from System Settings. Do not commit `.env` or the `secrets` folder. If a password contains `#`, keep the whole value in quotes so it is read in full.

Keep a private copy of `.env` and the `secrets` JSON files for each PC that will run this console. Those files are required for sign-in, brand API reads, and Google Sheet writes.

## If setup or start fails

| Message or symptom | What to check |
| --- | --- |
| `Python was not found` | Install Python 3.14, tick **Add python.exe to PATH**, then open a new PowerShell window |
| `Node.js was not found` | Install Node.js 26 LTS, then open a new PowerShell window |
| `PostgreSQL was not found` | Install PostgreSQL 19 and keep the Windows service |
| `Could not open PostgreSQL` | Set `POSTGRES_PASSWORD` in `backend\.env` to this PC's `postgres` password, then run `setup.ps1` again |
| `Redis was not found` | Install Redis 5.0.14.1 into `C:\Redis` or `D:\Redis`, or install it as a Windows service named `redis` |
| `Backend dependencies are not installed yet` | Run `.\setup.ps1` first |
| `Frontend dependencies are not installed yet` | Run `.\setup.ps1` first |
| The browser cannot open the console | Confirm the frontend is running on port `5177` and the backend is running on port `8021` |
| Sign-in fails | Check `ADMIN_USERNAME` and `ADMIN_PASSWORD` in `backend\.env` |
| Sheet writes do not start | Put the service-account JSON file in `secrets`, enter that file name in System Settings, and share the sheet with that service account as an editor |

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
