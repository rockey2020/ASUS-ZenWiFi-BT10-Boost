# Native arm64/amd64 persistent builder for ASUS ZenWiFi BT10 Boost.
# Runs SquashFS (bt10-mksquashfs multi-core XZ/ARM), FIT tools, ccache,
# host C/ASan/UBSan tests, Chromium Playwright UI tests and qemu-arm
# natively on Apple Silicon (arm64), while supporting the x86_64
# am-toolchains cross-compiler via Debian multiarch + Docker binfmt.
FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    LC_ALL=C.UTF-8 \
    LANG=C.UTF-8

RUN set -eux; \
    arch="$(dpkg --print-architecture)"; \
    if [ "$arch" = "arm64" ]; then \
        dpkg --add-architecture amd64; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        bash \
        bc \
        bison \
        build-essential \
        ca-certificates \
        ccache \
        chromium \
        clang \
        cpio \
        curl \
        device-tree-compiler \
        file \
        flex \
        fonts-wqy-zenhei \
        gawk \
        git \
        libcurl4-openssl-dev \
        libelf-dev \
        libjson-c-dev \
        liblzma-dev \
        liblzo2-dev \
        libncurses-dev \
        libsqlite3-dev \
        libssl-dev \
        nodejs \
        patch \
        perl \
        pkg-config \
        python3 \
        python3-pip \
        qemu-user \
        rsync \
        sqlite3 \
        squashfs-tools \
        u-boot-tools \
        unzip \
        uuid-dev \
        xxd \
        xz-utils \
        zlib1g-dev \
    ; \
    if [ "$arch" = "arm64" ]; then \
        apt-get install -y --no-install-recommends \
            libc6:amd64 \
            libgcc-s1:amd64 \
            libgmp10:amd64 \
            libmpc3:amd64 \
            libmpfr6:amd64 \
            libstdc++6:amd64 \
            zlib1g:amd64 \
        ; \
    fi; \
    pip3 install --no-cache-dir --break-system-packages playwright; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /work
