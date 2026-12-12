# Setup Guide

## Prerequisites

- Python **3.12+**
- Git
- Optional: Docker & Docker Compose (for containerized runs)
- Optional: PostgreSQL 15+ (SQLite works out of the box)

## Local Setup

1. Create and activate a virtual environment:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   # macOS/Linux:
   source .venv/bin/activate
   ```
2. Install packages:
   ```bash
   pip install -r requirements.txt
   pip install -e ".[dev]"
   ```
3. Copy environment configuration:
   ```bash
   cp .env.example .env
   ```
4. Initialize the database:
   ```bash
   python -m src.main init-db
   ```
5. Verify configuration and tests:
   ```bash
   python -m src.main config
   pytest
   ```

## PostgreSQL Setup (Optional)

Set `RII_DATABASE_URL` in `.env`:
```env
RII_DATABASE_URL=postgresql+psycopg://rii_user:rii_pass@localhost:5432/rii
```
Install the PostgreSQL driver extra:
```bash
pip install -e ".[postgres]"
python -m src.main init-db
```

## Docker Setup

```bash
cp .env.example .env
docker compose up --build
```
The API will be available at `http://localhost:8000/docs`.
