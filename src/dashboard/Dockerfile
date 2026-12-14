FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY src/dashboard/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY src/dashboard/ /app/
RUN python manage.py collectstatic --noinput
EXPOSE 8000
CMD ["gunicorn", "news_dashboard.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "60"]
