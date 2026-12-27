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
        cups cups-ipp-utils python3 python3-cups python3-pypdf libreoffice-writer-nogui poppler-utils \
        fonts-liberation fonts-crosextra-carlito fonts-dejavu-core libseccomp2 passwd \
    && /usr/sbin/useradd --system --user-group --no-create-home --shell /usr/sbin/nologin samsung-docs \
    && for executable in /usr/sbin/cupsd /usr/sbin/lpadmin /usr/sbin/cupsenable \
        /usr/sbin/cupsaccept /usr/sbin/cupsfilter /usr/bin/ipptool \
        /usr/lib/cups/backend/ipp /usr/lib/cups/filter/rastertopwg \
        /usr/lib/cups/filter/pdftopdf /usr/bin/soffice /usr/bin/pdfinfo /usr/bin/pdftoppm; do \
        test -x "$executable" || { printf 'Missing required executable: %s\n' "$executable" >&2; exit 1; }; \
    done \
    && { test -x /usr/lib/cups/filter/gstoraster || test -x /usr/lib/cups/filter/pdftoraster \
        || { printf 'Missing PDF rasterizer: expected gstoraster or pdftoraster\n' >&2; exit 1; }; } \
    && rm -rf /var/lib/apt/lists/* /usr/sbin/policy-rc.d \
    && jail=/opt/samsung-docs \
    && test -x /usr/sbin/chroot \
    && mkdir -p "$jail/etc" "$jail/dev" "$jail/opt" "$jail/var/cache" "$jail/var/lib" \
    && touch "$jail/.samsung-root" \
    && cp -al /usr "$jail/" \
    && for path in /bin /sbin /lib /lib64 /etc/fonts /etc/libreoffice /etc/ld.so.cache \
        /etc/localtime /etc/group /etc/passwd /etc/papersize /var/cache/fontconfig /var/lib/libreoffice; do \
        if test -e "$path"; then cp -al "$path" "$jail$path"; fi; \
    done \
    && ln -s /work/null "$jail/dev/null" \
    && ln -s /work "$jail/tmp"

COPY runtime/ /opt/ha-samsung-print/
COPY custom_components/ha_samsung_ipp_print/ipp_wire.py custom_components/ha_samsung_ipp_print/prepare_protocol.py custom_components/ha_samsung_ipp_print/LICENSE.ipp-print /opt/ha-samsung-print/
RUN install -m 0755 /opt/ha-samsung-print/ipp-once /usr/lib/cups/backend/ipp \
    && ln -s urandom /opt/samsung-docs/dev/random \
    && cp -al /opt/ha-samsung-print /opt/samsung-docs/opt/ \
    && /usr/bin/python3 -B -c 'import cups' \
    && /usr/bin/python3 -B /opt/ha-samsung-print/pdf_layout.py \
    && /usr/bin/python3 -B /opt/ha-samsung-print/check_worker.py
ENTRYPOINT ["/usr/bin/python3", "-B", "/opt/ha-samsung-print/addon.py"]
