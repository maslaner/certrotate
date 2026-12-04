FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /opt/certrotate
COPY backend/requirements.txt .
RUN pip install -r requirements.txt
COPY backend/app ./app
COPY frontend ./frontend
COPY docker-entrypoint.sh /opt/certrotate/docker-entrypoint.sh
RUN useradd -u 1001 -g 0 -m -d /home/app app \
 && mkdir -p /data \
 && chgrp -R 0 /data /opt/certrotate /home/app \
 && chmod -R g=u /data /opt/certrotate /home/app
ENV FRONTEND_DIR=/opt/certrotate/frontend DATA_DIR=/data HOME=/home/app
USER 1001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import os,ssl,sys,urllib.request as u; tls=os.environ.get('TLS_CERT_FILE'); sys.exit(0 if u.urlopen(('https' if tls else 'http')+'://127.0.0.1:'+os.environ.get('PORT','8080')+'/api/health', timeout=3, context=ssl._create_unverified_context() if tls else None).status == 200 else 1)"
CMD ["/opt/certrotate/docker-entrypoint.sh"]
