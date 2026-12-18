FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV STREAMLIT_BROWSER_GATHER_USAGE_STATS=false PYTHONDONTWRITEBYTECODE=1
CMD ["streamlit","run","streamlit_app.py","--server.address=0.0.0.0","--server.port=8501","--server.headless=true"]
