FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /opt/dockerctx-check

COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/

RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 checker

USER checker

ENTRYPOINT ["dockerctx-check"]
CMD ["--help"]
