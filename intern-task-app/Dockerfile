FROM python:3.15.2-alpine3.24@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd

# pip goes, with the packages it vendors: the app imports only the stdlib.
RUN apk upgrade --no-cache \
 && python3 -m pip uninstall --yes --quiet pip \
 && rm -r /usr/local/lib/python3*/ensurepip

# The one place the port is set. test/policy fails when containerPort differs.
ENV PORT=8080
EXPOSE ${PORT}

WORKDIR /app
COPY app/app.py ./

# Numeric, so the kubelet can enforce runAsNonRoot. app.py stays root-owned.
USER 10001:10001

CMD ["python3", "app.py"]
