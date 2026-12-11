FROM python:3.12-alpine
RUN apk add --no-cache tzdata \
 && adduser -D -u 10001 app \
 && mkdir /data && chown app:app /data
ENV TZ=UTC PORT=8080 DB_PATH=/data/activity.db WEB_DIR=/app/web PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY server.py /app/server.py
COPY web/ /app/web/
USER app
VOLUME /data
CMD ["python", "/app/server.py"]
