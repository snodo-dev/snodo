#!/bin/sh
set -eu

has_snodo=false
old_version=none
snodo_source=released
if command -v snodo >/dev/null 2>&1; then
    has_snodo=true
    old_version=$(snodo --version 2>/dev/null || printf 'unknown')
fi

if command -v uv >/dev/null 2>&1; then
    uv_path=$(command -v uv)
else
    printf '%s\n' 'uv: not found; installing uv with Astral’s installer.'
    curl -LsSf https://astral.sh/uv/install.sh | sh
    PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    export PATH
    if ! command -v uv >/dev/null 2>&1; then
        printf '%s\n' 'uv installation completed, but uv was not found on PATH.' >&2
        exit 1
    fi
    uv_path=$(command -v uv)
fi

uv_version=$(uv --version)
printf 'Snodo: %s\n' "$old_version"
printf 'uv: %s (%s)\n' "$uv_version" "$uv_path"

if [ "$has_snodo" = true ]; then
    tool_list=$(uv tool list --show-version-specifiers 2>/dev/null || true)
    while IFS= read -r line; do
        case "$line" in
            snodo\ *)
                case "$line" in
                    *"[required: "*"git+"*) snodo_source=git ;;
                    *"[required: "*"file://"*) snodo_source=folder ;;
                    *"[required: "*"://"*) snodo_source=address ;;
                    *"[required: "*"/"*) snodo_source=folder ;;
                esac
                break
                ;;
        esac
    done <<EOF
$tool_list
EOF
    if [ "$snodo_source" = released ]; then
        if ! uv tool upgrade snodo; then
            printf '%s\n' 'Could not update snodo.' >&2
            exit 1
        fi
    else
        if ! uv tool install --force snodo; then
            printf '%s\n' 'Could not install the released version of snodo.' >&2
            exit 1
        fi
    fi
else
    if ! uv tool install snodo; then
        printf '%s\n' 'Could not install snodo.' >&2
        exit 1
    fi
fi

if ! new_version=$(snodo --version); then
    printf '%s\n' 'snodo was installed but could not be run.' >&2
    exit 1
fi

if [ -t 1 ] && [ "${NO_COLOR+x}" != x ]; then
    grey=$(printf '\033[38;2;220;227;230m')
    teal=$(printf '\033[38;2;44;207;188m')
    reset=$(printf '\033[0m')
    printf '%s\n' "${grey}╭──  ┌─╮  ╭─╮  ╭─┤  ╭─╮   ╭─┤  ╭─╮  ╷   ╷${reset}"
    printf '%s\n' "${grey}╰─╮  │ │  │ │  │ │  │ │   │ │  ├─╯  ╰╮ ╭╯${reset}"
    printf '%s' "$grey"
    printf '──╯  ╵ ╵  ╰─╯  ╰─╯  ╰─╯ '
    printf '%s▪%s' "$teal" "$grey"
    printf ' ╰─╯  ╰──   ╰─╯%s\n' "$reset"
    printf '%sdev%s\n' "$teal" "$reset"
else
    cat <<'WORDMARK'
╭──  ┌─╮  ╭─╮  ╭─┤  ╭─╮   ╭─┤  ╭─╮  ╷   ╷
╰─╮  │ │  │ │  │ │  │ │   │ │  ├─╯  ╰╮ ╭╯
──╯  ╵ ╵  ╰─╯  ╰─╯  ╰─╯ ▪ ╰─╯  ╰──   ╰─╯
WORDMARK
    printf '%s\n' 'dev'
fi

if [ "$has_snodo" = true ]; then
    if [ "$snodo_source" = git ]; then
        printf 'snodo %s from a git address is replaced by the released version from PyPI.\n' "$old_version"
    elif [ "$snodo_source" = folder ]; then
        printf 'snodo %s from a folder is replaced by the released version from PyPI.\n' "$old_version"
    elif [ "$snodo_source" = address ]; then
        printf 'snodo %s from a direct address is replaced by the released version from PyPI.\n' "$old_version"
    fi
    if [ "$old_version" = "$new_version" ]; then
        printf 'snodo %s is the newest version already.\n' "$new_version"
    else
        printf 'Updated %s → %s\n' "$old_version" "$new_version"
        printf '%s\n' 'A running snodo serve picks up this version the next time your agent reconnects.'
    fi
else
    printf 'Installed %s\n' "$new_version"
fi

printf '%s\n' 'Next steps:' '  cd into a git repository' '  snodo init' '  snodo'
printf '%s\n' 'Docs: https://docs.snodo.dev'
