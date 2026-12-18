FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ backend/
COPY tools.py docs_repository.py planned_contracts.py facilities_catalog.py invoice_ledger.py scheduled_inspections.py gemini_contract.py advisor_chat.py .
COPY demo_data/ demo_data/
COPY data/fixtures/layout_b_budget.csv data/fixtures/layout_b_budget.csv
RUN mkdir -p /data
CMD ["python","-m","uvicorn","backend.src.facilities.api.split_app:create_app","--factory","--host","0.0.0.0","--port","8000","--workers","1"]
