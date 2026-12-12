# OCEANIS Developer Setup

## Prerequisites

- Python 3.11+ (use the version supported by your deployment environment)
- Node.js and npm
- PostgreSQL with PostGIS for geospatial database features

## 1. Configure the backend

Open a terminal in `backend/`.

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `backend/.env` with your local database URL and provider credentials. Do not commit this file.

Start the API from the `backend/` directory:

```bash
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

API documentation is normally available at `http://127.0.0.1:8000/docs`.

## 2. Configure the frontend

Open another terminal in `frontend/`:

```bash
npm ci
npm run dev
```

Vite runs on `http://localhost:5173`. The `/api` development proxy targets the backend at `http://127.0.0.1:8000`.

## 3. Checks

Backend:

```bash
cd backend
pytest
```

Frontend:

```bash
cd frontend
npm run build
```

## Notes

- Install dependencies locally; `node_modules/` and `.venv/` are intentionally not included in the clean project archive.
- Configure PostgreSQL/PostGIS and external provider credentials before testing data-connected features.
- Some tests may require environment variables, a running database, or external services.
- Temporary audit and generated report artifacts from the original archive are retained under `archive/development-artifacts/`.
