FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive \
    LLVM_CONFIG=/usr/bin/llvm-config-20 \
    PATH=/usr/lib/llvm-20/bin:$PATH
WORKDIR /work
RUN apt-get update -qq && apt-get install -y --no-install-recommends \
    git patch flex bison bzip2 cpio rsync curl wget ca-certificates tcsh unifdef \
    cmake clang-20 lld-20 mtools build-essential pkg-config ninja-build python3 \
    python3-dev xz-utils libssl-dev zlib1g-dev libbsd-dev uuid-dev llvm-20-dev \
    libclang-20-dev device-tree-compiler
CMD ["sleep", "infinity"]
