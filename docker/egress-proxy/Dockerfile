# Stage 2 · Egress proxy image · Member B
# Primary contributor for Stage 2: Arnab Patra (@arnabbyte)
# Development repository: https://github.com/arnabbyte/mesh-b

FROM ubuntu:24.04

RUN apt-get update \
    && apt-get install -y --no-install-recommends squid ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY allowlist.txt /etc/squid/allowlist.txt
COPY squid.conf /etc/squid/squid.conf

RUN chown -R proxy:proxy /etc/squid /var/log/squid /var/spool/squid

USER proxy
EXPOSE 3128
ENTRYPOINT ["squid", "-N", "-f", "/etc/squid/squid.conf"]
