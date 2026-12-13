# Alpine, because the app is a single file using only the standard library:
# there is nothing to compile against musl, and the image is a third of the
# Debian slim one, so it pulls, loads into kind and builds on a small
# instance that much faster. Pinned by digest so every build starts from the
# same bytes.
FROM python:3.14-alpine@sha256:fc403c2c50f4565c87acd31ec1c134cd3bbd7819a35f3018307515d7ed1f6c86

# PID 1 has two jobs the app was never written for: pass SIGTERM on and reap
# orphaned processes. Python as PID 1 does neither (measured: killed after
# the 10 s stop timeout, every orphan left as a zombie). tini does both in
# 30 kB. Installed with apk rather than copied in as a bare binary so image
# scanners can see the package and its version.
RUN apk add --no-cache 'tini=~0.19'

# The image's port. The Terraform module reads it from this line; the
# Deployment sets PORT itself, next to its containerPort. Not the app's
# default 5000: macOS keeps that port busy, and the README already runs the
# image on 8080.
ENV PORT=8080
EXPOSE ${PORT}

WORKDIR /app
COPY app/app.py .

# Numeric, so Kubernetes can check runAsNonRoot without resolving a name.
USER 10001:10001

ENTRYPOINT ["/sbin/tini", "--"]
CMD ["python", "app.py"]
