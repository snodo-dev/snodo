#!/usr/bin/env bash
#
# The gate host's half of `make gate` / `make gate-ci`.
#
# Why this is a file and not one long ssh command: a remote command that
# outlives the client that started it is the fault this exists to remove. The
# Makefile runs the gate over a terminal (`ssh -tt`), so the command here is
# the leader of a session whose controlling terminal is the connection itself.
# An interrupted gate, a dropped link or a killed `make` hangs that session up,
# and the trap below takes the whole process group — pytest and every xdist
# worker — down with the leader. Inline in the Makefile there is nowhere to
# hold a trap, and an interrupted gate left the remote tree running with no
# parent watching it until the box stopped accepting a login shell.
#
# The gate's own output must stay what it was without a terminal. A pty makes
# pytest colour its output and draw progress; running the checks through
# `| cat` hands every tool a pipe instead, so they emit the plain lines they
# always did. The pty still needs its output post-processing: `ssh -tt` copies
# the OPERATOR's raw termios onto this end, which leaves `opost` off, and with
# `opost` off `onlcr` is inert, so a bare LF moves down a row without returning
# to column zero and every line of a run started where the previous one ended —
# the staircase. `stty opost onlcr` restores the CR that makes a line a row, and
# its failure is not swallowed because the output's readability depends on it.
# `pipefail` is what keeps a failing check's non-zero exit status from being
# replaced by `cat`'s, which is always zero.

set -o pipefail

# Run the checks for one target, in the order the target has always run them.
# `gate` and `gate-ci` differ only in pytest invocation. `gate-task` uses the
# affected-test selector, then shares every remaining check and its order.
gate_run() {
  local target="$1"
  local -a pytest_args task_tests
  local selection
  case "$target" in
    gate)
      pytest_args=(tests/ -q -n "$GATE_JOBS" --timeout=60 --timeout-method=signal)
      ;;
    gate-task)
      pytest_args=()
      ;;
    gate-ci)
      pytest_args=(tests/ -m "" -n "$GATE_JOBS" --tb=short --timeout=60 --timeout-method=signal \
        --cov --cov-report=term-missing --cov-fail-under=80)
      ;;
    *)
      echo "gate_remote.sh: unknown target: $target (expected gate, gate-ci, or gate-task)" >&2
      return 2
      ;;
  esac
  printf 'Gate: syncing dependencies.\n' >&3
  uv sync --all-extras -q || return $?
  if [ "$target" = gate-task ]; then
    # Test selection uses the task base (the local base branch's merge base)
    # when supplied; CHANGELOG_BASE remains the changelog comparison point.
    local selector_base="${GATE_TASK_BASE:-${CHANGELOG_BASE:?CHANGELOG_BASE must be set}}"
    selection=$(uv run python scripts/select_affected_tests.py --base "$selector_base") || return $?
    if [ "$selection" = tests/ ]; then
      pytest_args=(tests/ -q -n "$GATE_JOBS" --timeout=60 --timeout-method=signal)
      printf 'Gate: reduced test set: tests/ (full test suite); this gate does not decide.\n' >&3
    elif [ -n "$selection" ]; then
      while IFS= read -r test_path; do task_tests+=("$test_path"); done <<<"$selection"
      pytest_args=("${task_tests[@]}" -q -n "$GATE_JOBS" --timeout=60 --timeout-method=signal)
      printf 'Gate: reduced test set: %s; this gate does not decide.\n' "${task_tests[*]}" >&3
    else
      printf 'Gate: reduced test set: no tests selected; skipping pytest; this gate does not decide.\n' >&3
    fi
  fi
  if [ "$target" = gate-task ] && [ -z "$selection" ]; then
    :
  else
    printf 'Gate: starting test suite.\n' >&3
    if [ "$target" = gate-task ]; then
      local pytest_output pytest_status
      pytest_output=$(CI=true uv run pytest "${pytest_args[@]}" 2>&1)
      pytest_status=$?
      printf '%s\n' "$pytest_output"
      if [ "$pytest_status" -ne 0 ]; then
        if [ "$pytest_status" -eq 5 \
          ] && [[ "$pytest_output" =~ [0-9]+[[:space:]]+e2e[[:space:]]+tests?[[:space:]]+were[[:space:]]+deselected ]] \
          && [[ "$pytest_output" =~ no[[:space:]]+tests[[:space:]]+ran ]]; then
          printf 'Gate: all selected tests were deselected by the default e2e filter; the e2e set is not covered by this gate. Continuing with remaining checks.\n' >&3
        else
          return "$pytest_status"
        fi
      fi
    else
      CI=true uv run pytest "${pytest_args[@]}" || return $?
    fi
  fi
  uv run ruff check . \
    && uv run lint-imports \
    && uv run python scripts/enforce_file_length.py \
    && uv run python scripts/enforce_docs_coverage.py \
    && uv run python scripts/enforce_vocabularies.py \
    && uv run python scripts/enforce_changelog.py --mode gate \
    && uv run python scripts/enforce_release_package_docs.py \
    && uv run python scripts/enforce_cloud_schema.py \
    && uv run python scripts/enforce_audit_event_contract.py
}

# Take one of GATE_SLOTS flock slots for this host, or wait for one. The lock
# is held on an open file descriptor, so it vanishes with this process when an
# interrupted gate dies — there is no stale slot to reap. Where flock is absent
# the gate runs unbounded rather than refusing; the lifetime trap still holds.
gate_acquire_slot() {
  command -v flock >/dev/null 2>&1 || return 0
  local slots="${GATE_SLOTS:-2}" slot_dir="${GATE_ROOT:-$HOME/Dev/gates}/.gate-slots"
  mkdir -p "$slot_dir"
  local started=$SECONDS timeout="${GATE_SLOT_TIMEOUT:-600}" interval="${GATE_SLOT_PROGRESS_INTERVAL:-10}" announced=0
  while :; do
    local slot=0
    while [ "$slot" -lt "$slots" ]; do
      exec 9>"$slot_dir/slot$slot"
      if flock -n 9; then
        if [ "$announced" -eq 1 ]; then printf 'Gate: acquired a slot after %s seconds.\n' "$((SECONDS - started))" >&3; fi
        return 0
      fi
      exec 9>&-
      slot=$((slot + 1))
    done
    local elapsed=$((SECONDS - started))
    if [ "$announced" -eq 0 ]; then
      printf 'Gate: waiting for a slot (waited %s seconds).\n' "$elapsed" >&3
      announced=1
    elif [ "$((elapsed % interval))" -lt 2 ]; then
      printf 'Gate: still waiting for a slot (waited %s seconds).\n' "$elapsed" >&3
    fi
    if [ "$elapsed" -ge "$timeout" ]; then
      printf 'gate_remote.sh: timed out waiting for a slot after %s seconds.\n' "$elapsed" >&2
      return 1
    fi
    sleep 2
  done
}

# --- old gate copies ---------------------------------------------------------
#
# Each worktree gates in its own checkout under GATE_ROOT ($GATE_ROOT/$GATE_NAME).
# The checkout and its .venv are only a copy: the next run for the same worktree
# makes it again. Nothing removed them before, so every ticket left a copy behind
# until the disk filled. A gate marks its own copy in .git when it starts, then
# reaps marked siblings that are old enough to be abandoned. Failures here are
# swallowed: housekeeping must never stop or fail the gate.

GATE_MARK_NAME="gate-last-used"
GATE_COPY_OLD_SECONDS=$((24 * 60 * 60))
GATE_COPY_IDLE_SECONDS=$((2 * 60 * 60))
GATE_MIN_FREE_KIB=$((10 * 1024 * 1024))

gate_progress() {
  { printf '%s\n' "$*" >&3; } 2>/dev/null || true
}

gate_read_mark() {
  local folder="$1" marker="$1/.git/$GATE_MARK_NAME" stamp
  [ -f "$marker" ] && [ ! -L "$marker" ] || return 1
  stamp=$(cat "$marker" 2>/dev/null) || return 1
  case "$stamp" in
    ''|*[!0-9]*) return 1 ;;
  esac
  printf '%s\n' "$stamp"
}

gate_free_kib() {
  local dir="$1" out
  out=$(df -Pk "$dir" 2>/dev/null | awk '$4 ~ /^[0-9]+$/ { print $4; exit }') || return 1
  case "$out" in
    ''|*[!0-9]*) return 1 ;;
  esac
  printf '%s\n' "$out"
}

gate_free_label() {
  local kib="$1"
  if ! [[ "$kib" =~ ^[0-9]+$ ]]; then
    printf 'unknown space'
  elif [ "$kib" -ge 1048576 ]; then
    printf '%s.%s GB' "$((kib / 1048576))" "$(((kib % 1048576) * 10 / 1048576))"
  else
    printf '%s MB' "$((kib / 1024))"
  fi
}

# Remove old marked copies next to the current one. Runs only when the gate is
# in its own copy directly under GATE_ROOT (not in a local checkout), and always
# returns 0 so a cleanup failure cannot stop the checks.
gate_clean_copies() {
  local root="${GATE_ROOT:-}"
  [ -n "$root" ] || return 0
  [ -d "$root" ] || return 0
  local root_abs own_abs now
  root_abs=$(cd "$root" 2>/dev/null && pwd -P) || return 0
  own_abs=$(pwd -P) || return 0
  [ "$own_abs" != "$root_abs" ] || return 0
  [ "$(dirname "$own_abs")" = "$root_abs" ] || return 0
  [ -d "$own_abs/.git" ] || return 0
  now=$(date +%s 2>/dev/null) || return 0
  case "$now" in
    ''|*[!0-9]*) return 0 ;;
  esac

  # Mark this copy as in use. Its own folder is never a removal candidate.
  { printf '%s\n' "$now" > "$own_abs/.git/$GATE_MARK_NAME"; } 2>/dev/null || true

  local -a paths=() marks=()
  local entry base stamp
  for entry in "$root_abs"/*; do
    [ -e "$entry" ] || continue
    [ -L "$entry" ] && continue
    [ -d "$entry" ] || continue
    base=${entry##*/}
    case "$base" in .*) continue ;; esac
    [ "$entry" = "$own_abs" ] && continue
    stamp=$(gate_read_mark "$entry") || continue
    paths+=("$entry")
    marks+=("$stamp")
  done

  # Oldest first: smaller timestamp means last used longer ago.
  local count=${#paths[@]} i j tmp
  for ((i = 0; i < count; i++)); do
    for ((j = i + 1; j < count; j++)); do
      if [ "${marks[$j]}" -lt "${marks[$i]}" ]; then
        tmp="${marks[$i]}"; marks[$i]="${marks[$j]}"; marks[$j]="$tmp"
        tmp="${paths[$i]}"; paths[$i]="${paths[$j]}"; paths[$j]="$tmp"
      fi
    done
  done

  local removed=0
  local -a remaining_paths=() remaining_marks=()
  for ((i = 0; i < count; i++)); do
    if [ "$((now - ${marks[$i]}))" -gt "$GATE_COPY_OLD_SECONDS" ]; then
      if rm -rf -- "${paths[$i]}" 2>/dev/null; then
        removed=$((removed + 1))
        continue
      fi
    fi
    remaining_paths+=("${paths[$i]}")
    remaining_marks+=("${marks[$i]}")
  done

  local free_kib=""
  free_kib=$(gate_free_kib "$root_abs") || free_kib=""
  if [ -n "$free_kib" ] && [ "$free_kib" -lt "$GATE_MIN_FREE_KIB" ]; then
    local remaining_count=${#remaining_paths[@]}
    for ((i = 0; i < remaining_count; i++)); do
      if [ "$((now - ${remaining_marks[$i]}))" -le "$GATE_COPY_IDLE_SECONDS" ]; then
        break
      fi
      if rm -rf -- "${remaining_paths[$i]}" 2>/dev/null; then
        removed=$((removed + 1))
      fi
      free_kib=$(gate_free_kib "$root_abs") || free_kib=""
      if [ -z "$free_kib" ] || [ "$free_kib" -ge "$GATE_MIN_FREE_KIB" ]; then
        break
      fi
    done
  fi

  if [ "$removed" -gt 0 ]; then
    free_kib=$(gate_free_kib "$root_abs") || free_kib=""
    gate_progress "Gate: removed $removed old gate folders; $(gate_free_label "$free_kib") free."
  fi
  return 0
}

# Print every descendant of *parent*, deepest first.
gate_descendants() {
  local parent="$1" child
  for child in $(pgrep -P "$parent" 2>/dev/null); do
    gate_descendants "$child"
    printf '%s\n' "$child"
  done
}

# End the gate's whole tree.
#
# `kill -TERM 0` reaches this shell's process group, which is how a hangup is
# meant to travel — but a child that calls setsid is in a new group too, so a
# group signal walks past it. This does not matter for pytest's own workers
# (execnet spawns them in this group), but it does for the suite's jobs, which
# `snodo.jobs.runner.spawn_background` starts with start_new_session=True, and
# an interrupted gate has to take the whole tree or the orphan problem just
# moves one level down. Walking the descendant tree catches those; the group
# signal is sent as well because it is O(1) and reaches same-group children
# the walk might race as they fork.
#
# TERM first, then KILL, so a process that traps or ignores TERM still goes.
# The reap must survive its own group signals to finish that escalation, so
# they are ignored for the shell running it; the final group KILL ends the
# shell too, which is the point — the client is already gone.
gate_reap() {
  local root=$$ pids
  trap '' TERM INT HUP
  pids=$(gate_descendants "$root" | tr '\n' ' ')
  kill -TERM $pids 2>/dev/null
  kill -TERM -"$root" 2>/dev/null
  sleep 1
  pids=$(gate_descendants "$root" | tr '\n' ' ')
  kill -KILL $pids 2>/dev/null
  kill -KILL -"$root" 2>/dev/null
}

# Run a command as the thing whose hangup ends the gate.
#
#   gate_supervise CMD [ARG...]
#
# It is a function, not an inline command, so the suite can exercise the
# mechanism against a probe command on any host, the gate host included,
# without a second copy of the trap drifting from the one the gate uses.
gate_supervise() {
  # Reset the trap before reaping so a reap cannot re-enter it, then end the
  # tree. 129 is the conventional 128+HUP for an interrupted command.
  trap 'trap - HUP INT TERM; gate_reap; exit 129' HUP INT TERM
  exec 3>&2
  printf 'Gate: acquiring a slot.\n' >&3
  gate_acquire_slot || return $?
  gate_clean_copies || true
  # Every tool must see a pipe rather than the terminal, or its output
  # changes -- that is what the `| cat` below is for. The connection's own
  # output post-processing must be back on: `ssh -tt` copies the operator's
  # raw termios here, leaving `opost` off, and while `opost` is off `onlcr`
  # does nothing, so a bare LF moves down a row without returning to column
  # zero and every line starts where the last one ended. Only a terminal
  # needs this -- with no tty the output is a pipe and cannot staircase --
  # and where there is one, a failed `stty` is left visible rather than
  # swallowed, because the output's readability depends on it.
  if [ -t 0 ]; then
    stty opost onlcr
  fi
  # Background the pipeline and `wait` for it: bash defers a trap until the
  # foreground command returns, and a hung-up pty never returns one, so a
  # command run in the foreground would leave the trap holding an open hangup
  # it never gets to run. `wait` is interruptible, so the trap fires.
  # `cat` keeps the checks' bytes; pipefail carries their status out of it.
  # stdin is /dev/null: the gate is not interactive, and a check that read the
  # terminal would block on the pty the hangup mechanism needs.
  "$@" </dev/null 2>&1 | cat &
  local gate_pid=$!
  wait "$gate_pid"
}

gate_main() {
  local target="${1:?usage: gate_remote.sh <gate|gate-ci|gate-task>}"
  : "${GATE_HOME:?GATE_HOME must be set}"
  : "${GATE_ROOT:=$HOME/Dev/gates}"
  : "${GATE_JOBS:=24}"
  : "${GATE_SLOTS:=2}"
  export PATH="$GATE_HOME/.local/bin:$PATH"
  gate_supervise gate_run "$target"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  gate_main "$@"
fi
