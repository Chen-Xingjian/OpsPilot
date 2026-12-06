#!/usr/bin/env bash
# Source from project scripts; changes affect only the current process.
OPSPILOT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$OPSPILOT_ROOT"
if [[ -x "$OPSPILOT_ROOT/qa/tooling/bin/uv" ]]; then
  export PATH="$OPSPILOT_ROOT/qa/tooling/bin:$PATH"
fi
if [[ -x "$OPSPILOT_ROOT/qa/tools/node-v24.22.1-darwin-arm64/bin/node" ]]; then
  export PATH="$OPSPILOT_ROOT/qa/tools/node-v24.22.1-darwin-arm64/bin:$PATH"
fi
export UV_CACHE_DIR="${UV_CACHE_DIR:-$OPSPILOT_ROOT/qa/uv-cache}"
export UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$OPSPILOT_ROOT/qa/python}"
export UV_PYTHON_BIN_DIR="${UV_PYTHON_BIN_DIR:-$OPSPILOT_ROOT/qa/bin}"
export npm_config_cache="${npm_config_cache:-$OPSPILOT_ROOT/qa/npm-cache}"

# uv may include upstream build metadata; the numeric version must remain exact.
opspilot_check_uv_version() {
  local actual expected pattern
  actual="$(uv --version)" || return 1
  expected="$(cat "$OPSPILOT_ROOT/.uv-version")" || return 1
  pattern='^uv ([0-9]+\.[0-9]+\.[0-9]+)( \([0-9a-f]{7,40} [0-9]{4}-[0-9]{2}-[0-9]{2}( [A-Za-z0-9_]+(-[A-Za-z0-9_]+)*)?\))?$'
  [[ "$actual" =~ $pattern ]] && [[ "${BASH_REMATCH[1]}" == "$expected" ]]
}
