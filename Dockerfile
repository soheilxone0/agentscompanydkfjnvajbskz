FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY ai_company ./ai_company
COPY knowledge ./knowledge
COPY agents ./agents
COPY integrations ./integrations
COPY pyproject.toml README.md ./

RUN mkdir -p /app/data && useradd -m company && chown -R company:company /app
USER company

EXPOSE 8088
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8088/api/health').status==200 else 1)"

CMD ["python", "-m", "ai_company.server"]
