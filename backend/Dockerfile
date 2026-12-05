FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-dev.txt requirements-encoder.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt -r requirements-encoder.txt
COPY tools/fetch_lesson_encoder.py ./tools/fetch_lesson_encoder.py
RUN python tools/fetch_lesson_encoder.py /opt/lesson-encoder

COPY manage.py pytest.ini ./
COPY core ./core
COPY adapters ./adapters
COPY entrypoints ./entrypoints
COPY config ./config
COPY tests ./tests
COPY fixtures ./fixtures
COPY examples ./examples
COPY examples ./examples
COPY tools ./tools

EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--access-logfile", "-"]
