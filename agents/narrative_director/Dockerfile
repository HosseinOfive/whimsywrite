FROM python:3.12-slim

WORKDIR /app

# Dependencies first: this layer is cached until requirements.txt changes
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY agent.py executor.py main.py ./

ENV A2A_HOST=0.0.0.0 \
    A2A_PORT=8003

EXPOSE 8003
CMD ["python", "main.py"]