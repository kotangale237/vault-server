# Vault Server

An isolated, independent copy of Fusion's critical records. It receives periodic database dumps from
Fusion, compares them with its own trusted copy (the *baseline*), and lets two different people review
every difference before anything changes. It also checks that the baseline itself was never altered
outside that review.

- **Backend:** Django 4.2 + Django REST framework (`Backend/`)
- **Frontend:** React + Mantine (`Frontend/`)
- **Database:** PostgreSQL (two databases: the Vault's own data, and the baseline)

## First-time setup (fresh install)

1. **PostgreSQL.** Create a login role that may create databases, and the two databases:
   ```sql
   CREATE ROLE vault_admin LOGIN PASSWORD 'choose-a-password' CREATEDB;
   CREATE DATABASE vault_db OWNER vault_admin;
   CREATE DATABASE vault_baseline OWNER vault_admin;
   ```
   `psql`, `pg_dump` and `pg_restore` must be on the `PATH`: the Vault uses them to load and export dumps. Use
   client tools at least as new as the PostgreSQL that makes Fusion's dumps, or `pg_restore` may refuse them.
2. **Python environment** (Python 3.8):
   ```
   cd Backend
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. **Settings.** Copy `Backend\.env.example` to `Backend\.env` and fill it in (`SECRET_KEY`, `DB_PASSWORD`,
   and `INTEGRITY_KEY`). Keep a copy of `INTEGRITY_KEY` somewhere outside the database and never change it
   afterwards: it signs the baseline's integrity ledger.
4. **Run `setup.bat`** (in this folder). It applies the database migrations (which also create the default
   tiers: Critical, Sensitive, Routine) and creates the starting admin account. It is safe to run again;
   if any user already exists it changes nothing.
5. **Start the servers.**
   ```
   cd Backend
   venv\Scripts\python manage.py runserver          (the Vault backend, port 8000)

   cd Frontend
   npm install
   npm run dev                                       (the web page, port 5173)
   ```
6. **Sign in** at http://localhost:5173 with username `admin` and password `admin123`. You are asked straight
   away to enter your name, choose your own username, and replace that password. Until you do, the server
   refuses everything else.
7. **Add your people** on the *Users* page: name, username, role (Admin, Reviewer or Auditor) and a temporary
   password. Each person must choose their own password the first time they sign in. Keep at least two people
   who can vote: every change needs two different approvers.

> If Fusion's own backend is running on the same machine it also uses port 8000. Run the Vault backend on
> another port (`runserver 8001`) and put `VITE_API_BASE_URL=http://127.0.0.1:8001` in `Frontend\.env.local`.

## Everyday operations

| Task | How |
|---|---|
| Dump files from Fusion | Either format works, chosen by what is *inside* the file, not its name. **Archives** (`pg_dump -Fc -f fusion.dump <database>`, usually `*.dump`) are recommended: smaller, and they record the date they were made and the database they came from, so the Vault fills in the dump date itself and warns if a file came from a different database than last time. **Plain SQL** (`pg_dump -f fusion.sql <database>`) also works; for those, the Vault uses the file's last-modified date (the Uploads page says "from the file's date"). Do not use PowerShell's `>` to write a dump (it makes UTF-16 text); use `-f`. |
| Upgrade to a new version | Pull the code, `pip install -r requirements.txt`, run `setup.bat` again, restart the servers. |
| Someone forgot their password | An admin resets it on the *Users* page. |
| The only admin forgot theirs | `venv\Scripts\python manage.py create_first_admin --reset --username <name>` (run on the server). The password goes back to `admin123` and must be changed at next sign-in. |
| Check the baseline was not altered | *Integrity* page, or schedule `venv\Scripts\python manage.py verify_baseline` (exits non-zero on a problem). Set up the integrity ledger once, when you trust the baseline. |
| Run the tests | `cd Backend`, then `venv\Scripts\python manage.py test vault_review` |

## Security notes

- `admin123` is only a starting password, and only meant for an isolated server that nobody else can reach
  before the first sign-in. It stops working the moment the first admin completes setup.
- Sign-ins end after 8 idle hours (`AUTH_IDLE_TIMEOUT_HOURS` in `Backend/vault_server/settings/common.py`).
- Uploaded dumps are scanned for hidden psql commands before they are loaded, and odd-looking uploads are held
  for an admin's confirmation before they reach review.
