# Imagem de produção/staging. A base de dados e os segredos vêm do ambiente, nunca da imagem.
FROM python:3.11-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY migrations ./migrations
COPY frontend ./frontend
# editável: o código fica em /app/src, por isso migrations/ e frontend/ estão onde o código os espera
# (o pip e o setuptools da imagem base têm falhas conhecidas: atualizam-se primeiro)
RUN pip install --upgrade pip setuptools && pip install -e . && useradd --system --uid 10001 --no-create-home lacatoni && mkdir -p /app/var/storage \
    && chown -R lacatoni /app/var
USER lacatoni
ENV LACATONI_ENV=prod LACATONI_STORAGE_DIR=/app/var/storage
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"
CMD ["uvicorn", "lacatoni_ops.web:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-access-log"]
