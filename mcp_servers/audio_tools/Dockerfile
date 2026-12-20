FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# spend_caps.py is the twin of gateway/services/spend_caps.py; see either file.
COPY main.py metrics.py fake.py spend_caps.py ./


ENV MCP_HOST=0.0.0.0 \
    MCP_PORT=9004
EXPOSE 9004

CMD ["python", "main.py"]