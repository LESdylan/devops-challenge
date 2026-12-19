FROM hashicorp/terraform:1.12.2@sha256:f5ac787eee9d292b6a3b97d40f04019ce08189d356233fc73d5ec7ef8529cce2 AS terraform
FROM ghcr.io/terraform-linters/tflint:v0.66.0@sha256:65b9944a9274c4989492c1d79998c2801664bf8a55fddb4bd3a9e6d73a006ddc AS tflint
FROM rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667 AS actionlint
FROM aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 AS trivy

# Stand-in EC2 host: the Ubuntu 24.04 cloud image's root filesystem, booted under systemd.
FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS cloudimg
SHELL ["/bin/ash", "-eo", "pipefail", "-c"]
ARG TARGETARCH
ARG CLOUDIMG_URL=https://cloud-images.ubuntu.com/releases/noble/release-20261017
ARG CLOUDIMG=ubuntu-24.04-server-cloudimg-${TARGETARCH}-root.tar.xz
ARG CLOUDIMG_SHA256_AMD64=ec6972af8ea2bd05c55299d204e5ae3f91769b84cfaec7395639d236a39f9a03
ARG CLOUDIMG_SHA256_ARM64=b68ef0444ca56ce4f00ae7e8ccfb0c553ffbc92e4a1b14ed7dd8aa18c6d68652
# hadolint ignore=DL3018,DL3003
RUN case "${TARGETARCH}" in \
      amd64) sum="${CLOUDIMG_SHA256_AMD64}" ;; \
      arm64) sum="${CLOUDIMG_SHA256_ARM64}" ;; \
      *) echo "no pinned sha256 for ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
 && apk add --no-cache tar xz \
 && cd /tmp \
 && wget -q "${CLOUDIMG_URL}/${CLOUDIMG}" \
 && echo "${sum}  ${CLOUDIMG}" | sha256sum -c - \
 && mkdir /rootfs \
 && tar -xJf "${CLOUDIMG}" -C /rootfs --numeric-owner --xattrs --xattrs-include='*' \
 && rm -f "${CLOUDIMG}"

FROM scratch AS instance
COPY --from=cloudimg /rootfs/ /
ENV container=docker
RUN systemctl mask snapd.service snapd.socket snapd.seeded.service multipathd.service \
      multipathd.socket systemd-networkd-wait-online.service getty@tty1.service \
      serial-getty@ttyS0.service \
 && printf 'datasource_list: [NoCloud, None]\nnetwork: {config: disabled}\n' \
      > /etc/cloud/cloud.cfg.d/99-intern-task-instance.cfg
# Inner Docker can't run overlay on this image's own overlay.
VOLUME ["/var/lib/docker", "/var/lib/containerd"]
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS toolbox
SHELL ["/bin/ash", "-eo", "pipefail", "-c"]
ARG TARGETARCH
ARG ACT_VERSION=v0.2.99
ARG ACT_URL=https://github.com/nektos/act/releases/download/${ACT_VERSION}
ARG ACT_SHA256_AMD64=244abf6b011257ae959be907d618a8243863991020190c9107e151b545e32cdd
ARG ACT_SHA256_ARM64=e7544abd0d74a06fd63a158a45c0f935c54a3f8759bf4c615034b1eb66d3a950

# hadolint ignore=DL3018,DL3003
RUN apk add --no-cache bash jq nmap shellcheck 'zizmor=~1.25' \
 && arch=$([ "$TARGETARCH" = amd64 ] && echo x86_64 || echo "$TARGETARCH") \
 && cd /tmp \
 && wget -q "${ACT_URL}/act_Linux_${arch}.tar.gz" \
 && case "${TARGETARCH}" in \
      amd64) sum="${ACT_SHA256_AMD64}" ;; \
      arm64) sum="${ACT_SHA256_ARM64}" ;; \
      *) echo "no pinned sha256 for ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
 && echo "${sum}  act_Linux_${arch}.tar.gz" | sha256sum -c - \
 && tar -xzf "act_Linux_${arch}.tar.gz" -C /usr/local/bin act \
 && rm -f /tmp/act_*

COPY --from=terraform /bin/terraform /usr/local/bin/
COPY --from=tflint /usr/local/bin/tflint /usr/local/bin/
COPY --from=actionlint /usr/local/bin/actionlint /usr/local/bin/
COPY --from=trivy /usr/local/bin/trivy /usr/local/bin/

WORKDIR /work
