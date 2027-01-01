# The base image is pinned by digest: the same one the demo services use.
ARG BASE_IMAGE=python:3.12.16-alpine3.25@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc

FROM ${BASE_IMAGE} AS dashboard
RUN apk add --no-cache nodejs npm
WORKDIR /build
COPY dashboard/package.json dashboard/package-lock.json ./
# Install scripts of packages stay off.
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

FROM ${BASE_IMAGE} AS tools
WORKDIR /tools
COPY tools/checksums/tools.sha256 .
# curl tries every address of the download server, and tries again. BusyBox wget tries one address, once.
RUN apk add --no-cache curl \
    && curl --fail --silent --show-error --location --retry 6 --retry-all-errors --retry-max-time 300 --connect-timeout 10 --remote-name-all \
        https://github.com/cli/cli/releases/download/v2.107.0/gh_2.107.0_linux_amd64.tar.gz \
        https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_Linux-64bit.tar.gz \
    && sha256sum -c tools.sha256 \
    && tar xzf gh_2.107.0_linux_amd64.tar.gz --strip-components=2 gh_2.107.0_linux_amd64/bin/gh \
    && tar xzf trivy_0.77.0_Linux-64bit.tar.gz trivy

FROM ${BASE_IMAGE} AS python
WORKDIR /build
COPY requirements.txt .
RUN python -m venv --without-pip /opt/venv \
    && pip --python /opt/venv/bin/python install --no-cache-dir --disable-pip-version-check --require-hashes --only-binary :all: -r requirements.txt

FROM ${BASE_IMAGE}
RUN apk upgrade --no-cache && pip uninstall --yes --quiet --root-user-action ignore pip \
    && mkdir -p /var/cache/trivy && chown 10001:10001 /var/cache/trivy
COPY --from=tools /tools/gh /tools/trivy /usr/local/bin/
COPY --from=python /opt/venv /opt/venv
COPY --from=dashboard /build/dist /opt/dashboard
COPY src/opsee /opt/app/opsee
ENV PATH=/opt/venv/bin:$PATH PYTHONPATH=/opt/app PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp OPSEE_STATIC_DIR=/opt/dashboard
USER 10001:10001
ENTRYPOINT ["python", "-m", "opsee.cli"]
