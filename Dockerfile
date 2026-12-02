FROM python:3.12-slim-bookworm

WORKDIR /project

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

COPY documents/ ./documents/

CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
