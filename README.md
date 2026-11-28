# Sheetflow 360

Django and React copy of the live KABOOM automation. This project is separate from `D:\kaboom-automation` and does not change that running system.

## What it includes

- Django API in `backend`
- React app in `frontend`
- PostgreSQL database `finance_sheet`
- Redis database `2`
- Brand credentials in `backend/.env`

## Ports

| Service | Live app | This copy |
| --- | --- | --- |
| API | `127.0.0.1:8010` | `127.0.0.1:8020` |
| Frontend | `5176` | `5177` |
| PostgreSQL | `5432` / database `kaboom` | `5432` / database `finance_sheet` |
| Redis | database `1` | database `2` |

Do not run this copy while the live app is writing the same Google Sheet. Both use the same brand API credentials.

## First-time setup

PostgreSQL and Redis only need to be started if they are not already running:

```powershell
.\start-postgres.ps1
.\start-redis.ps1
```

Backend:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py bootstrap
```

Frontend:

```powershell
cd frontend
npm install
```

`migrate` and `bootstrap` have already been run for the `finance_sheet` database. The admin user comes from `ADMIN_USERNAME` and `ADMIN_PASSWORD` in `backend/.env`.

## Run

Backend:

```powershell
cd backend
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8020
```

Frontend, in a second terminal:

```powershell
cd frontend
npm run dev
```

Open `http://127.0.0.1:5177` and sign in with the admin user from `backend/.env`.
