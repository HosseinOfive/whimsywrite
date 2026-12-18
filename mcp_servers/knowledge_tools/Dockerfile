FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py metrics.py fake.py ./


ENV MCP_HOST=0.0.0.0 \
    MCP_PORT=9002
EXPOSE 9002

CMD ["python", "main.py"]