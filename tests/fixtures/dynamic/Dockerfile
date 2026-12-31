# escape=\
FROM python:3.12-slim AS base
ARG APP_HOME=/app
ENV DATA_DIR=data \
    EXTRA="extra files"
COPY ${DATA_DIR}/seed.json ${APP_HOME}/seed.json
COPY $UNKNOWN_DIR/file.txt /opt/
ARG CI_TAG
COPY dist/$CI_TAG/app.whl /wheels/
COPY <<EOF /app/hello.txt
COPY this-is-heredoc-content.txt /not-real
EOF
RUN <<EOF
this line is shell, not a Dockerfile
COPY also-not-real /nope
EOF
COPY "extra files/note.txt" /notes/
