FROM ubuntu:25.10 AS tools
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash ca-certificates curl git xz-utils \
    && rm -rf /var/lib/apt/lists/* \
    && userdel ubuntu \
    && useradd --uid 1000 --create-home --shell /bin/bash wruh \
    && mkdir -p /nix /workspace /etc/nix \
    && chown -R wruh:wruh /nix /workspace \
    && printf '%s\n' 'sandbox = false' 'build-users-group =' > /etc/nix/nix.conf
# Single-user Nix works without systemd, a host daemon, or privileged containers.
ENV USER=wruh HOME=/home/wruh NIX_REMOTE=local
COPY nix/cache.conf /etc/nix/wruh-cache.conf
RUN printf '%s\n' 'include /etc/nix/wruh-cache.conf' >> /etc/nix/nix.conf
USER wruh
RUN curl -fsSL https://releases.nixos.org/nix/nix-2.35.6/install -o /tmp/nix-install \
    && echo "6f7bf206efb54cd4941fb274930dbc74fdfc16fcb06757ef261c8d7d69cfd60e  /tmp/nix-install" | sha256sum -c - \
    && sh /tmp/nix-install --no-daemon --yes --no-modify-profile \
    && rm /tmp/nix-install
ENV PATH="/home/wruh/.nix-profile/bin:$PATH" NIX_SSL_CERT_FILE="/etc/ssl/certs/ca-certificates.crt"
WORKDIR /workspace
RUN nix-store --init
CMD ["bash"]

FROM tools AS source
# Build context is one clean WRUH clone, including usable Git metadata.
COPY --chown=wruh:wruh . /workspace
CMD ["bash", "--noprofile", "--norc"]
