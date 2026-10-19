FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY agent.py executor.py main.py ./

ENV A2A_HOST=0.0.0.0 \
    A2A_PORT=8004

EXPOSE 8004
CMD ["python", "main.py"]