FROM docker:27-cli
RUN apk add --no-cache git jq
COPY updater.sh /updater.sh
RUN chmod +x /updater.sh
ENTRYPOINT ["/bin/sh", "/updater.sh"]
