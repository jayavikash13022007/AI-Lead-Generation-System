# LeadSphere LinkedIn Discovery

LeadSphere is a LinkedIn lead discovery tool. It searches real LinkedIn/profile results through Serper, extracts candidate lead data, scores each candidate with local deterministic rules, displays scored leads, and can export them to CSV.

## Flow

1. Enter search criteria in the right-side settings panel.
2. Click `LinkedIn Discovery`.
3. The backend searches Serper for LinkedIn profile and company results.
4. Local rules score each real candidate lead.
5. Scored leads appear in the CRM-style table.
6. Click `Export To CSV` to append scored leads to a local CSV file.

## Required Environment

Backend `.env`:

```env
SERPER_API_KEY=your_serper_key
CSV_EXPORT_FILE=exports/linkedin_leads.csv
```

Frontend `.env`:

```env
VITE_API_URL=http://localhost:8000
```

`VITE_API_URL` is optional during local development because Vite proxies `/api` to the backend.

## Run Locally

Backend:

```bash
cd backend
.\venv\Scripts\activate
pip install -r requirements.txt
python run.py --host 127.0.0.1 --port 8000
```

Frontend:

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:3000.

## CSV Export

CSV export writes to `backend/exports/linkedin_leads.csv` by default. Set `CSV_EXPORT_FILE` in `backend/.env` to override the path. Export appends rows and skips duplicates by LinkedIn Profile URL.
