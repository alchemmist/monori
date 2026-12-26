FROM preview-sync
COPY --from=preview-front /srv/app /app/server/static
COPY deploy/beta/prepare.py /app/prepare.py
COPY deploy/beta/start.sh /app/start.sh
ARG SOURCE_SHA
RUN test "${#SOURCE_SHA}" = 40 && printf '%s\n' "$SOURCE_SHA" > /app/server/static/beta-revision.txt
ENV MONORI_DB=/tmp/monori/unused.sqlite MONORI_SYNC_URL=http://127.0.0.1:8010 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/browsers HOME=/tmp/monori
USER 65532:65532
CMD ["bash", "/app/start.sh"]
