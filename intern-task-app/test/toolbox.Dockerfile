FROM hadolint/hadolint:v2.15.1@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d AS hadolint
FROM ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e AS kubeconform
FROM stackrox/kube-linter:v0.8.3@sha256:f2bfce7879206d32f69ab6572c376f916643f54ca291ac38cf7d01ef591ff3f9 AS kube-linter
FROM openpolicyagent/conftest:v0.71.1@sha256:0e77cdf7c1fcde035f3c579e4aaa6664ee2a8be5777eaa9af9f520cdd02280c0 AS conftest
FROM aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 AS trivy
FROM koalaman/shellcheck:v0.12.0@sha256:58f379f5dc85dd049c9795f66706745f7cf9c8638f5149f4a5b87c0d42de4149 AS shellcheck

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf
SHELL ["/bin/ash", "-eo", "pipefail", "-c"]
ARG TARGETARCH
ARG CST_VERSION=v1.22.1
ARG CST_URL=https://github.com/GoogleContainerTools/container-structure-test/releases/download/${CST_VERSION}
# Copied once from that release's checksums.txt, so a swapped release asset fails the build.
ARG CST_SHA256_AMD64=fa35e89512a8978585f76cf41397956d2e3a30c62c2ad3fb857b1597074d14ca
ARG CST_SHA256_ARM64=801826ed107222120eb6df8c143b7de752cfebbe3aebfeea576e7098486917c2

# hadolint ignore=DL3003
RUN case "${TARGETARCH}" in \
      amd64) sum="${CST_SHA256_AMD64}" ;; \
      arm64) sum="${CST_SHA256_ARM64}" ;; \
      *) echo "no pinned sha256 for ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
 && cd /tmp \
 && wget -q "${CST_URL}/container-structure-test-linux-${TARGETARCH}" \
 && echo "${sum}  container-structure-test-linux-${TARGETARCH}" | sha256sum -c - \
 && install -m 0755 "container-structure-test-linux-${TARGETARCH}" /usr/local/bin/container-structure-test \
 && rm -f /tmp/container-structure-test-*

COPY --from=hadolint /bin/hadolint /usr/local/bin/
COPY --from=kubeconform /kubeconform /usr/local/bin/
COPY --from=kube-linter /kube-linter /usr/local/bin/
COPY --from=conftest /conftest /usr/local/bin/
COPY --from=trivy /usr/local/bin/trivy /usr/local/bin/
COPY --from=shellcheck /bin/shellcheck /usr/local/bin/

WORKDIR /work
