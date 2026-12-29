#!/usr/bin/env bash
set -euo pipefail
umask 077
dest="${1:?supply a private build directory}"
v3="${2:?supply installed v3 headers}"
rocks="${ROCKSDB_PREFIX:-/opt/homebrew/opt/rocksdb}"
mkdir -p "$dest"
"${CXX:-clang++}" -O3 -std=c++20 -Wall -Wextra -I"$rocks/include" -I"$v3" -L"$rocks/lib" "$(dirname "$0")/balances.cpp" -lrocksdb -lz -o "$dest/balances"
