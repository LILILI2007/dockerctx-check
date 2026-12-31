FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
COPY scripts/check.py /opt/scripts/check.py
COPY scripts/other.py /opt/scripts/other.py
COPY app/main.py /app/main.py
COPY . /app
