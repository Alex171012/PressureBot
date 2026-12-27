FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib

WORKDIR /app

RUN addgroup --system app \
    && adduser --system --ingroup app app \
    && mkdir -p /data /tmp/matplotlib \
    && chown -R app:app /data /tmp/matplotlib

COPY requirements.txt ./
RUN pip install --no-cache-dir --requirement requirements.txt

COPY pressurebot ./pressurebot

USER app
VOLUME ["/data"]

CMD ["python", "-m", "pressurebot"]
