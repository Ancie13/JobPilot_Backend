FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    DJANGO_DEBUG=0 \
    STATIC_ROOT=/app/staticfiles

WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt

COPY . ./

# Collect static assets at image build time. This build-only key is not used at runtime.
RUN DJANGO_SECRET_KEY=collectstatic-build-only-not-a-runtime-secret \
    python manage.py collectstatic --noinput

RUN groupadd --system app && useradd --system --gid app --home-dir /app app \
    && mkdir -p /app/private_media \
    && chown app:app /app/private_media

USER app:app
EXPOSE 8000

CMD ["sh", "-c", "gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-3} --access-logfile - --error-logfile - --timeout ${GUNICORN_TIMEOUT:-120}"]
