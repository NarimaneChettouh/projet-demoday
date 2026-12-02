# Construire depuis la racine du depot : docker build -t demoday-api .
FROM python:3.14-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Bibliotheque systeme necessaire a XGBoost sous Linux.
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Installer les dependances avant de copier le code pour reutiliser le cache.
COPY api/requirements_api.txt api/requirements_api.txt
RUN pip install --no-cache-dir -r api/requirements_api.txt

COPY api/api.py api/api.py
COPY models/*.joblib models/

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "api.api:app", "--host", "0.0.0.0", "--port", "8000"]
