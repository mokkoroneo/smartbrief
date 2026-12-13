FROM langgenius/dify-api:1.20.0 AS python-runtime
USER 0

# Assemble only CPython, the standard library and the installed pure-Python MySQL driver.
RUN set -eu; \
    python_path=$(readlink -f /app/api/.venv/bin/python); \
    stdlib=$(/app/api/.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))'); \
    driver=$(/app/api/.venv/bin/python -c 'import pathlib,pymysql; print(pathlib.Path(pymysql.__file__).parent)'); \
    mkdir -p /runtime/wikisource /runtime/driver /runtime/etc/ssl/certs \
        "/runtime$(dirname "$python_path")" "/runtime$(dirname "$stdlib")"; \
    cp -L "$python_path" "/runtime$python_path"; \
    ln -s "$python_path" /runtime/python; \
    cp -a "$stdlib" "/runtime$stdlib"; \
    cp -a "$driver" /runtime/driver/; \
    rm -rf "/runtime$stdlib/site-packages" "/runtime$stdlib/test" "/runtime$stdlib/ensurepip"; \
    { ldd "$python_path"; find "$stdlib/lib-dynload" -type f -name '*.so' -exec ldd {} \;; } \
        | awk '{ if ($2 == "=>" && $3 ~ /^\//) print $3; else if ($1 ~ /^\//) print $1 }' \
        | sort -u > /tmp/wikisource-libraries; \
    while IFS= read -r library; do \
        library=$(realpath -ms "$library"); \
        mkdir -p "/runtime$(dirname "$library")"; \
        cp -L "$library" "/runtime$library"; \
    done < /tmp/wikisource-libraries; \
    cp -L /etc/ssl/openssl.cnf /runtime/etc/ssl/; \
    cp -L /etc/ssl/certs/ca-certificates.crt /runtime/etc/ssl/certs/

FROM scratch
COPY --from=python-runtime /runtime /
COPY *.py /wikisource/
ENV PYTHONPATH=/driver PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LD_LIBRARY_PATH=/usr/local/lib
WORKDIR /wikisource
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["/python", "/wikisource/daily_bridge.py"]
