#!/usr/bin/env bash
# Resume the expensive upstream AArch64 Clang step across container restarts.
set -euo pipefail
cd /work
src=/work/llvm-project
prefix=/opt/unixnu-linux/llvm
pin=58c46bae21181fb4240cf964461bea738d96d50e
if [[ ! -e llvm.tar.gz ]]; then
    curl -fSL --retry 3 "https://codeload.github.com/llvm/llvm-project/tar.gz/$pin" -o llvm.tar.part
    mv llvm.tar.part llvm.tar.gz
fi
echo 'ffc45a85bb69ea5dfb91034f87a0d1f99a971e181d24cf6cff88bdab4fea2cf3  llvm.tar.gz' | sha256sum -c -
# GitHub embeds the source revision in a global pax header.
python3 - "$pin" <<'PY'
import sys, tarfile
with tarfile.open("llvm.tar.gz") as tar:
    if tar.pax_headers.get("comment") != sys.argv[1]:
        raise SystemExit("unexpected LLVM source revision")
PY
if [[ ! -f "$src/.unpacked" ]]; then
    mkdir -p "$src"
    tar xzf llvm.tar.gz -C "$src" --strip-components=1
    touch "$src/.unpacked"
fi
patch=/work/upstream/scripts/linux/llvm-xnu-builtin-type.patch
if ! git -C "$src" apply --reverse --check --quiet "$patch" 2>/dev/null; then
    git -C "$src" apply "$patch"
fi
bin=$("${LLVM_CONFIG:-llvm-config}" --bindir)
cmake -S "$src/llvm" -B "$src/build" -G Ninja \
    -DLLVM_ENABLE_PROJECTS=clang -DLLVM_TARGETS_TO_BUILD=AArch64 \
    -DCMAKE_BUILD_TYPE=Release -DLLVM_ENABLE_ASSERTIONS=ON \
    -DCMAKE_CXX_FLAGS_RELEASE="-O1 -DNDEBUG" -DCMAKE_C_FLAGS_RELEASE="-O1 -DNDEBUG" \
    -DLLVM_USE_LINKER=lld -DLLVM_PARALLEL_LINK_JOBS=1 \
    -DLLVM_INCLUDE_TESTS=OFF -DLLVM_INCLUDE_EXAMPLES=OFF -DLLVM_INCLUDE_BENCHMARKS=OFF \
    -DCLANG_ENABLE_STATIC_ANALYZER=OFF -DCLANG_ENABLE_ARCMT=OFF \
    -DCMAKE_C_COMPILER="$bin/clang" -DCMAKE_CXX_COMPILER="$bin/clang++" \
    -DCMAKE_INSTALL_PREFIX="$prefix"
ninja -C "$src/build" -j "${JOBS:-10}" install-clang install-clang-resource-headers
"$prefix/bin/clang" -target arm64-apple-ios17.0 -fsyntax-only -x c - <<'SRC'
#if !__has_builtin(__builtin_xnu_type_summary)
#error missing XNU type builtins
#endif
SRC
echo "Stallion XNU Clang ready"
