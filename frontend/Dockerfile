FROM python:3.11-slim

WORKDIR /app
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY backend /app/backend
COPY frontend /app/frontend
COPY backend/users.db /app/users.db

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/backend
ENV BACKEND_URL=http://nginx:80
ENV USERS_DB=/app/users.db
ENV PORT=5000
EXPOSE 5000

CMD ["python", "frontend/frontend.py"]
