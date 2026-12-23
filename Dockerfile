FROM debian:trixie-20261218-slim@sha256:ce37a7687975666b0c8a9df65d81d466f03c8bc7296f4e1d36ecc5e4a592e0e7

RUN printf '%s\n' \
    'Types: deb' \
    'URIs: http://snapshot.debian.org/archive/debian/20261218T000000Z' \
    'Suites: trixie trixie-updates' \
    'Components: main' \
    'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
    'Check-Valid-Until: no' \
    '' \
    'Types: deb' \
    'URIs: http://snapshot.debian.org/archive/debian-security/20261218T000000Z' \
    'Suites: trixie-security' \
    'Components: main' \
    'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
    'Check-Valid-Until: no' > /etc/apt/sources.list.d/debian.sources \
    && printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        cups-daemon cups-client cups-ipp-utils cups-filters ghostscript python3 python3-cups \
    && test -x /usr/sbin/cupsd \
    && test -x /usr/sbin/lpadmin \
    && test -x /usr/sbin/cupsenable \
    && test -x /usr/sbin/cupsaccept \
    && test -x /usr/sbin/cupsfilter \
    && test -x /usr/bin/ipptool \
    && test -x /usr/lib/cups/backend/ipp \
    && test -x /usr/lib/cups/filter/rastertopwg \
    && test -x /usr/lib/cups/filter/pdftopdf \
    && (test -x /usr/lib/cups/filter/gstoraster || test -x /usr/lib/cups/filter/pdftoraster) \
    && rm -rf /var/lib/apt/lists/* /usr/sbin/policy-rc.d

COPY runtime/ /opt/ha-samsung-print/
RUN mv /usr/lib/cups/backend/ipp /usr/lib/cups/ipp-backend \
    && install -m 0755 /opt/ha-samsung-print/ipp-once /usr/lib/cups/backend/ipp \
    && /usr/bin/python3 -B -c 'import cups'
ENTRYPOINT ["/usr/bin/python3", "-B", "/opt/ha-samsung-print/addon.py"]
