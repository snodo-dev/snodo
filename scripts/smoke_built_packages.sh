#!/usr/bin/env bash
# Smoke-test the packages built into dist before they are published.
#
# Installs the built artifacts from dist into a fresh virtual environment
# outside the checkout, then does what the published-package install smoke
# (install-smoke.yml) does: imports, checks the version, creates a project and
# runs a task with the mock coder. Running against dist catches a release whose
# workspace packages or internal version pins are wrong before PyPI sees it.
#
# Usage:
#   scripts/smoke_built_packages.sh --dist dist --version v0.43.0
#   scripts/smoke_built_packages.sh --dist dist --version v0.43.0 --check-only
set -euo pipefail

DIST="dist"
VERSION=""
CHECK_ONLY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dist)
      DIST="${2:?--dist needs a value}"
      shift 2
      ;;
    --version|--tag)
      VERSION="${2:?$1 needs a value}"
      shift 2
      ;;
    --check-only)
      CHECK_ONLY=1
      shift
      ;;
    -h|--help)
      sed -n '2,13p' "$0"
      exit 0
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

VERSION="${VERSION#refs/tags/}"
VERSION="${VERSION#v}"
if [ -z "$VERSION" ]; then
  echo "error: --version or --tag is required" >&2
  exit 1
fi

# Every Python package built by `uv build --all-packages`. A release must not
# reach PyPI with one of them missing from dist; pip would otherwise fill the
# gap from an older release or not find it at all.
PACKAGES=(
  snodo
  snodo-core
  snodo-engine
  snodo-foundation
  snodo-mcp
  snodo-provider-github
  snodo-provider-gitlab
  snodo-source-github
  snodo-tools
  snodo-tracker-jira
  snodo-tracker-linear
  snodo-tracker-notion
  snodo-validator-tool-jev
)

if [ ! -d "$DIST" ]; then
  echo "error: distribution directory not found: $DIST" >&2
  exit 1
fi

shopt -s nullglob
WHEELS=()
SNODO_WHEEL=""
for package in "${PACKAGES[@]}"; do
  normalized="${package//-/_}"
  artifacts=(
    "$DIST"/"${normalized}"-*.whl
    "$DIST"/"${normalized}"-*.tar.gz
    "$DIST"/"${normalized}"-*.zip
  )
  if [ "${#artifacts[@]}" -eq 0 ]; then
    echo "error: missing built package ${package} (expected version ${VERSION}) in ${DIST}" >&2
    exit 1
  fi

  matching_wheel=""
  for artifact in "${artifacts[@]}"; do
    filename="$(basename "$artifact")"
    stem="$filename"
    case "$filename" in
      *.whl) stem="${filename%.whl}" ;;
      *.tar.gz) stem="${filename%.tar.gz}" ;;
      *.zip) stem="${filename%.zip}" ;;
    esac
    rest="${stem#"${normalized}"-}"
    artifact_version="${rest%%-*}"
    if [ "$artifact_version" != "$VERSION" ]; then
      echo "error: version mismatch for ${package} in ${DIST}: found ${artifact_version}, expected ${VERSION} (${filename})" >&2
      exit 1
    fi
    case "$filename" in
      *.whl) matching_wheel="$artifact" ;;
    esac
  done
  if [ -z "$matching_wheel" ]; then
    echo "error: missing wheel for ${package} at version ${VERSION} in ${DIST}" >&2
    exit 1
  fi
  WHEELS+=("$matching_wheel")
  if [ "$package" = "snodo" ]; then
    SNODO_WHEEL="$matching_wheel"
  fi
done
shopt -u nullglob

echo "Verified ${#PACKAGES[@]} built packages in ${DIST} at version ${VERSION}."
if [ "$CHECK_ONLY" -eq 1 ]; then
  exit 0
fi

SMOKE_ROOT="$(mktemp -d "${RUNNER_TEMP:-/tmp}/snodo-built-smoke.XXXXXX")"
cleanup() {
  rm -rf "$SMOKE_ROOT"
}
trap cleanup EXIT

VENV_BIN="$SMOKE_ROOT/venv/bin"
python3 -m venv "$SMOKE_ROOT/venv"
"$VENV_BIN/python" -m pip install --quiet --upgrade pip

# Install every first-party package from dist with --no-deps first, so no
# snodo package can ever be fetched from PyPI for this version. The root
# package then pulls only its third-party dependencies from the index; its
# snodo-* dependencies are already satisfied by the local wheels.
"$VENV_BIN/pip" install --quiet --no-cache-dir --no-deps --no-index "${WHEELS[@]}"
"$VENV_BIN/pip" install --quiet --no-cache-dir "$SNODO_WHEEL"

echo "Verify critical imports"
"$VENV_BIN/python" - <<'PYIMPORTS'
import importlib
import sys

for module in ("litellm", "snodo"):
    try:
        importlib.import_module(module)
    except Exception as exc:
        print(f"error: failed to import {module}: {exc}", file=sys.stderr)
        raise
    print(f"successfully imported {module}")
PYIMPORTS

echo "Report installed version"
"$VENV_BIN/snodo" --version
"$VENV_BIN/snodo" --version | grep -qF "$VERSION" \
  || { echo "error: installed version does not match expected ${VERSION}" >&2; exit 1; }

PROJECT="$SMOKE_ROOT/proj"
mkdir -p "$PROJECT"
cd "$PROJECT"
# The default branch must be main: task isolation creates a worktree off it,
# and `git worktree add ... main` fails outright on master.
git init -q -b main
git config user.email "smoke@snodo.dev"
git config user.name "snodo built package smoke"
echo "# built package smoke" > README.md
git add -A
git commit -qm "init"
# SNODO_HOME redirects the whole snodo home, so this run touches no state
# belonging to anything else on the runner. test_command is `true`: the quality
# validator executes it for real even under --mock, and this project has no
# test suite of its own.
SNODO_HOME="$SMOKE_ROOT/home" "$VENV_BIN/snodo" init \
  --template solo --yes --no-input --test-command "true"
test -f .snodo/protocol.yml || { echo "error: init did not write .snodo/protocol.yml" >&2; exit 1; }

echo "Run a task with the mock coder"
SNODO_HOME="$SMOKE_ROOT/home" "$VENV_BIN/snodo" run \
  "add a hello world function" --mock

echo "Assert the task actually landed on main"
git log --oneline | head -5
current_branch="$(git branch --show-current)"
if [ "$current_branch" != "main" ]; then
  echo "error: task left the project on ${current_branch:-detached HEAD}, not main" >&2
  exit 1
fi
for f in src/hello.py tests/test_hello.py; do
  git ls-files --error-unmatch "$f" >/dev/null 2>&1 \
    || { echo "error: ${f} was not committed to main" >&2; exit 1; }
done
"$VENV_BIN/python" - <<'PY'
import json, sys
types = [json.loads(line)["event_type"] for line in open(".snodo/audit.log")]
for required in ("task_complete", "task_merged"):
    if required not in types:
        print(f"error: no {required} event in the audit log; saw {sorted(set(types))}", file=sys.stderr)
        sys.exit(1)
print("audit log records:", ", ".join(sorted(set(types))))
PY
