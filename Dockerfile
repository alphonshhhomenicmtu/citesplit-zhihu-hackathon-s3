# Public live demo from 12-05: FastAPI + zhihu-cli retriever, one container.
# The pre-12-05 GitHub Pages site is a separate static snapshot and does not use this.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 PORT=8791 \
    ZHIHU_RETRIEVER_MODE=offline CITESPLIT_RATE_PER_MIN=20
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py ./
COPY zhihu_s3 ./zhihu_s3
COPY web ./web
COPY docs/architecture.svg ./docs/architecture.svg
# zhihu-cli is installed on 12-05 once the official package is published, e.g.
#   RUN pip install --no-cache-dir <official zhihu-cli package>
# The token is injected at runtime by the host's secret/env settings, never baked in.
RUN useradd --create-home --uid 10001 app
USER app
EXPOSE 8791
CMD ["python", "app.py"]
