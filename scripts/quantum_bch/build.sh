#!/usr/bin/env bash
set -euo pipefail
umask 077
dest="${1:?supply a private workspace}"
src="$(cd "$(dirname "$0")" && pwd -P)"
ssl="${OPENSSL_PREFIX:-/opt/homebrew/opt/openssl@3}"
rocks="${ROCKSDB_PREFIX:-/opt/homebrew/opt/rocksdb}"
mkdir -p "$dest"
"${CXX:-clang++}" -O3 -std=c++20 -Wall -Wextra -I"$ssl/include" -L"$ssl/lib" "$src/fork.cpp" -lcrypto -o "$dest/fork"
"${CXX:-clang++}" -O3 -std=c++20 -Wall -Wextra -I"$rocks/include" -L"$rocks/lib" "$src/history.cpp" -lrocksdb -o "$dest/history"
