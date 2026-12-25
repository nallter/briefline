FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    BRIEFLINE_DB=/state/db/briefline.db \
    BRIEFLINE_HOST=0.0.0.0 \
    BRIEFLINE_PORT=8765

WORKDIR /app
# Docker populates a fresh named volume from /state, including db's ownership.
RUN mkdir -p /state/db && chown 10001:10001 /state/db && chmod 0700 /state/db
COPY index.html server.py workflow.py engine.py pipeline.py provider.py quality.py retrieval.py privacy.py ./
USER 10001:10001
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os,http.client,urllib.parse; c=http.client.HTTPConnection('127.0.0.1',8765,timeout=3); host=urllib.parse.urlsplit(os.getenv('BRIEFLINE_ORIGIN','')).netloc or '127.0.0.1:8765'; c.request('GET','/api/me',headers={'Host':host}); r=c.getresponse(); r.read(); c.close(); raise SystemExit(r.status!=200)"]
CMD ["python", "server.py"]
