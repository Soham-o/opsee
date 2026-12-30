ARG BUILDER
ARG RUNTIME
FROM ${BUILDER} AS build
USER 0
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m pip install --no-cache-dir --disable-pip-version-check --no-compile \
      --require-hashes --only-binary :all: --target /opt/site -r /tmp/requirements.txt
ARG SERVICE
COPY src/${SERVICE} /opt/app/${SERVICE}

FROM ${RUNTIME}
ENV HOST=0.0.0.0 PORT=8080 PYTHONPATH=/opt/app:/opt/site PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=build /opt/site /opt/site
COPY --from=build /opt/app /opt/app
USER 10001:10001
ENTRYPOINT ["python3", "-m"]
