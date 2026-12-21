#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Creates the tool environment behind every number in the README. Needs git and
# micromamba (or set MAMBA=mamba / MAMBA=conda). Nothing here needs a licence key.
set -euo pipefail

mamba=${MAMBA:-micromamba}
name=${ENV_NAME:-fpga-safety-monitor}
here=$(cd "$(dirname "$0")/.." && pwd)
sby_commit=b21f778333efc1e7c33fe22b56d43f87e4f759d4      # the SymbiYosys used here

"$mamba" create -y -n "$name" -f "$here/environment.yml"
prefix=$("$mamba" run -n "$name" printenv CONDA_PREFIX)

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp"
git -C "$tmp" fetch -q --depth 1 https://github.com/YosysHQ/sby "$sby_commit"
git -C "$tmp" checkout -q FETCH_HEAD
make -s -C "$tmp" install PREFIX="$prefix"

echo "ready: $mamba activate $name && make all"
