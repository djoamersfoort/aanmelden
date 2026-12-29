FROM python:3.14-alpine

COPY requirements.txt /srv/aanmelden/requirements.txt

RUN apk update && \
    apk add --no-cache nginx mariadb-dev zlib-dev gcc musl-dev sqlite build-base && \
    pip install -U pip setuptools && \
    pip install --no-cache-dir -r /srv/aanmelden/requirements.txt && \
    apk --purge del gcc musl-dev build-base && \
    adduser -D -H app && \
    mkdir -p /srv/static /srv/logs /var/lib/nginx/logs && \
    chown -R app:app /srv /var/lib/nginx /var/log/nginx

COPY --chown=app:app aanmelden/ /srv/aanmelden/
COPY --chown=app:app manage.py /srv/manage.py
COPY deploy/nginx.conf /etc/nginx/nginx.conf
COPY --chown=app:app deploy/start.sh deploy/jobs.sh /srv/deploy/

WORKDIR /srv
USER app

EXPOSE 8080
ENTRYPOINT ["sh", "/srv/deploy/start.sh"]
