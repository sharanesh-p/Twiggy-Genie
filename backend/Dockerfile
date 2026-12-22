FROM python:3.12-slim

WORKDIR /app

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend /app/backend
COPY dataset /app/dataset

ENV PYTHONPATH=/app/backend
ENV APP_ENV=production
ENV APP_DEBUG=false

EXPOSE 8000

CMD ["sh", "-c", "python dataset/seed.py && cd backend && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
