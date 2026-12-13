FROM node:22-bookworm AS node
FROM python:3.12-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && apt-get update && apt-get install -y --no-install-recommends ca-certificates curl util-linux libstdc++6 libgcc-s1 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY . .
RUN chmod +x install.sh start.sh && ./install.sh \
 && useradd --create-home --uid 10001 tester && chown -R tester:tester /app
USER tester
# Media ports are allocated at startup by Vast; request identity allocations
# in the template. Local docker run must explicitly publish manual RTC ports.
EXPOSE 10200/tcp 7880/tcp
CMD ["./start.sh"]
