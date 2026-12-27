FROM python:3.12-slim

WORKDIR /app
COPY perch/ ./perch/
COPY ui/ ./ui/
COPY assets/ ./assets/

ENV PERCH_DATA_DIR=/data
ENV PERCH_SECRET_DIR=/data/secrets
ENV PERCH_HOST=0.0.0.0
ENV PERCH_PORT=18968
ENV PYTHONUNBUFFERED=1

EXPOSE 18968
VOLUME ["/data"]

CMD ["python", "-X", "utf8", "perch/cli.py", "serve", "--host", "0.0.0.0", "--port", "18968"]
