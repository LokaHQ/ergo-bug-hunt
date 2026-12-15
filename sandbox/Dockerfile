# Agent and grading image for one Medplum task snapshot.
# Build context: sandbox/build/<parent12>/ with the snapshot in src/ (see build_snapshot.sh).
FROM node:24-bookworm

ARG PI_VERSION=1.8.0

ENV TURBO_TELEMETRY_DISABLED=1 \
    DO_NOT_TRACK=1 \
    NODE_OPTIONS=--max-old-space-size=6144

RUN apt-get update \
 && apt-get install -y --no-install-recommends git ripgrep \
 && rm -rf /var/lib/apt/lists/*

# The harness. --ignore-scripts as pi's containerization doc recommends.
RUN npm install -g --ignore-scripts "@earendil-works/pi-coding-agent@${PI_VERSION}" && pi --version

WORKDIR /workspace
COPY src/ /workspace/

# Dependencies and the server's workspace dependencies are baked in, because the sandbox has no npm access.
RUN npm ci --no-audit --no-fund
RUN npx turbo run build --filter=@medplum/server^... --output-logs=errors-only

# pi's find tool runs fd and cannot download it in the sandbox. Debian bookworm's fd-find 8.6.0 lacks the
# --no-require-git flag pi passes, so install a pinned upstream release (the one pi would download), checked
# against GitHub's published SHA-256. Same block in Dockerfile.toy. Kept after the build so an existing image
# rebuilds from cache and /workspace, the diff base in baseline.git, stays byte-identical.
RUN set -eu; \
    case "$(dpkg --print-architecture)" in \
      arm64) a=aarch64 s=63ea52cb31586e6d98efa2f06d73d542f16c7d0c4af0f07b579aaf9714cf907a ;; \
      amd64) a=x86_64  s=7e2d07fa2b8807642aaec67b7e2972a9fbe4db26fcb340a7372392db42b26694 ;; \
      *) echo "no pinned fd for this architecture" >&2; exit 1 ;; \
    esac; \
    f="fd-v10.5.2-$a-unknown-linux-musl"; \
    curl -fsSL -o /tmp/fd.tgz "https://github.com/sharkdp/fd/releases/download/v10.5.2/$f.tar.gz"; \
    echo "$s  /tmp/fd.tgz" | sha256sum -c -; \
    tar -xzf /tmp/fd.tgz -C /usr/local/bin --strip-components=1 "$f/fd"; \
    rm /tmp/fd.tgz; \
    fd --version

CMD ["sleep", "infinity"]
