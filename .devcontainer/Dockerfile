# Ubuntu 26.04 (Resolute Raccoon) ships Python 3.14 in its default apt repositories
FROM ubuntu:26.04

ARG USERNAME=vscode
ARG USER_UID=1000
ARG USER_GID=$USER_UID

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3.14 \
    python3.14-venv \
    python3.14-dev \
    unzip \
    curl \
    jq \
    locales \
    nano \
    openssl \
    rsync \
    sudo \
    v4l-utils \
    wget \
    zstd \
    git \
    less \
    groff \
    && rm -rf /var/lib/apt/lists/* \
    && locale-gen en_US.UTF-8

ENV LANG=en_US.UTF-8 \
    LANGUAGE=en_US:en \
    LC_ALL=en_US.UTF-8

# AWS CLI v2 has no arm64/amd64 apt package; install the official arch-aware installer directly
# rather than relying on the ghcr.io feature's pinned build.
RUN ARCH=$(uname -m) && \
    if [ "$ARCH" = "x86_64" ]; then \
        AWS_CLI_URL="https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip"; \
    elif [ "$ARCH" = "aarch64" ]; then \
        AWS_CLI_URL="https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip"; \
    else \
        echo "Unsupported architecture: $ARCH" && exit 1; \
    fi && \
    curl -fsSL "$AWS_CLI_URL" -o awscliv2.zip && \
    unzip -q awscliv2.zip && \
    ./aws/install && \
    rm -rf awscliv2.zip aws

# The base image's default non-root user may not match $USER_UID/$USER_GID; recreate it so
# bind-mounted host paths (e.g. ~/.aws) keep sane ownership, and grant passwordless sudo.
# Ubuntu base images also ship a stock "ubuntu" user/group at uid/gid 1000, which collides
# with the common default $USER_UID/$USER_GID even when $USERNAME differs, so drop it too.
RUN (getent passwd ubuntu >/dev/null 2>&1 && userdel -r ubuntu || true) \
    && (getent group ubuntu >/dev/null 2>&1 && groupdel ubuntu || true) \
    && (getent passwd $USERNAME >/dev/null 2>&1 && userdel -r $USERNAME || true) \
    && (getent group $USERNAME >/dev/null 2>&1 && groupdel $USERNAME || true) \
    && groupadd --gid $USER_GID $USERNAME \
    && useradd --uid $USER_UID --gid $USER_GID -m -s /bin/bash $USERNAME \
    && echo "$USERNAME ALL=(root) NOPASSWD:ALL" > /etc/sudoers.d/$USERNAME \
    && chmod 0440 /etc/sudoers.d/$USERNAME

# Persist bash history across container rebuilds via the volume mounted in devcontainer.json.
RUN SNIPPET="export PROMPT_COMMAND='history -a' && export HISTFILE=/commandhistory/.bash_history" \
    && mkdir /commandhistory \
    && touch /commandhistory/.bash_history \
    && chown -R $USERNAME /commandhistory \
    && echo "$SNIPPET" >> "/home/$USERNAME/.bashrc"

USER $USERNAME
# Docker doesn't record HOME in image env metadata for the USER directive, so
# devcontainer.json's remoteEnv "${containerEnv:HOME}" would otherwise resolve to empty.
ENV HOME=/home/$USERNAME

RUN mkdir -p "/home/$USERNAME/.docker-devcontainer" \
    && printf '{}\n' > "/home/$USERNAME/.docker-devcontainer/config.json"
