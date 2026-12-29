FROM python:3.13-slim

ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/huggingface

WORKDIR /app

# CPU-only torch first, at the version requirements.txt pins, so that the second
# install does not pull the CUDA build from PyPI.
COPY requirements.txt .
RUN pip install "$(grep -E '^torch==' requirements.txt)" \
        --index-url https://download.pytorch.org/whl/cpu \
    && pip install -r requirements.txt

# Bake both models into the image; nothing is downloaded at run time.
RUN python -c "from sentence_transformers import CrossEncoder, SentenceTransformer; \
    SentenceTransformer('BAAI/bge-small-en-v1.5'); \
    CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')"
ENV HF_HUB_OFFLINE=1

# .dockerignore is an allowlist: no .env, no raw filings, no notes.
COPY . .

# A small invented corpus, served when SECRAG_FIXTURES=1 (smoke tests, first run).
RUN python -m secrag.store build --variant v2u --fixtures \
    && python -m secrag.factstore build --fixtures

# store.build creates index directories with mode 0700 (a mkdtemp staging dir
# renamed into place), so open them up for the unprivileged user.
RUN useradd --create-home --uid 10001 app \
    && chmod -R a+rX /app /opt/huggingface
USER app

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=90s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=4)"]

# --no-proxy-headers: the app decides itself whether to trust X-Forwarded-For.
CMD ["uvicorn", "secrag.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
