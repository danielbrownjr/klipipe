#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "--help" ]]; then
    printf '%s\n' 'Usage: tests/integration/run-upstream.sh [--baseline | --afterimage | --observe | --observe-stable] [GIT_REVISION]' \
        'Runs pinned upstream processes with a private software MCU on Linux x86-64.' \
        '--baseline accepts the missing JSON dispatch field from Sprint 2.' \
        '--afterimage checks leaked and restored macro state with portable snapshots.' \
        '--observe qualifies the installed observation CLI against pinned upstream.' \
        '--observe-stable uses Moonraker v0.11.0 and Klipper v0.14.0.'
    exit 0
fi
probe=upstream_probe.py
probe_args=(0)
klipper=f7e0207c4e82c1961476874aad070b1dfc76667e
moonraker=73e8d797660c157ba5740820bef4238c5537e731
case "${1:-}" in
    --baseline)
        probe_args=(1)
        shift
        ;;
    --afterimage)
        probe=afterimage_probe.py
        probe_args=()
        shift
        ;;
    --observe|--observe-stable)
        if [[ "$1" == --observe-stable ]]; then
            klipper=c9559fa04ec6b11fb1a9a1610903546319fcf310
            moonraker=985c1d0bbeb90bc057d34a232c9dc3b05e0c6c8d
        fi
        probe=observe_probe.py
        probe_args=()
        shift
        ;;
esac
if (( $# > 1 )); then
    printf '%s\n' 'Expected at most one Git revision' >&2
    exit 2
fi
if [[ $(uname -s) != Linux || $(uname -m) != x86_64 || $(id -u) == 0 ]]; then
    printf '%s\n' 'A non-root Linux x86-64 environment is required' >&2
    exit 2
fi
for tool in bwrap git ip make uv; do
    command -v "$tool" >/dev/null || { printf 'Required: %s\n' "$tool" >&2; exit 2; }
done

# Follow only the system tool aliases used by the pinned Klipper build.
# Recreate an alternatives hop in the sandbox without mounting host /etc/alternatives.
toolchain_links=()
for tool in gcc python3; do
    path="/usr/bin/$tool"
    if ! target=$(readlink -e -- "$path") || [[ "$target" != /usr/* || ! -x "$target" ]]; then
        printf 'Required: %s resolving to an executable under /usr\n' "$path" >&2
        exit 2
    fi
    while [[ -L "$path" ]]; do
        if [[ "$path" == /etc/alternatives/* ]]; then
            toolchain_links+=(--symlink "$target" "$path")
            break
        fi
        link=$(readlink -- "$path")
        if [[ "$link" != /* ]]; then
            link="${path%/*}/$link"
        fi
        path=$(realpath -ms -- "$link")
    done
done

suite=$(cd "$(dirname "$0")" && pwd)
project=$(git -C "$suite" rev-parse --show-toplevel)
revision=$(git -C "$project" rev-parse --verify --end-of-options "${1:-HEAD}^{commit}")

host_namespaces=()
for namespace in net pid mnt user; do
    host_namespaces+=("$(readlink "/proc/self/ns/$namespace")")
done
bwrap --unshare-all --ro-bind /usr /usr --symlink usr/bin /bin \
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dir /etc --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache "${toolchain_links[@]}" \
    --proc /proc --dev /dev \
    -- /bin/bash -c '/usr/bin/gcc -dumpfullversion >/dev/null && /usr/bin/python3 --version >/dev/null'

bench=$(mktemp -d /tmp/klipipe-integration.XXXXXX)
printf 'Workspace: %s\nKlipipe: %s\nKlipper: %s\nMoonraker: %s\n' \
    "$bench" "$revision" "$klipper" "$moonraker"
printf 'Toolchain: %s, %s, GCC %s\n' "$(bwrap --version)" "$(uv --version)" "$(/usr/bin/gcc -dumpfullversion)"
export UV_CACHE_DIR="$bench/cache" UV_PYTHON_INSTALL_DIR="$bench/python"

checkout() {
    local destination=$1 source=$2 sha=$3
    git init -q "$destination"
    git -C "$destination" fetch -q --depth=1 "$source" "$sha"
    git -C "$destination" checkout -q --detach FETCH_HEAD
    test "$(git -C "$destination" rev-parse HEAD)" = "$sha"
}
checkout "$bench/klipper" "${KLIPIPE_KLIPPER_SOURCE:-https://github.com/Klipper3d/klipper.git}" "$klipper"
checkout "$bench/moonraker" "${KLIPIPE_MOONRAKER_SOURCE:-https://github.com/Arksine/moonraker.git}" "$moonraker"

mkdir "$bench/cli-src" "$bench/home"
git -C "$project" archive "$revision" | tar -x -C "$bench/cli-src"
cp "$suite/upstream_probe.py" "$bench/"
if [[ "$probe" != upstream_probe.py ]]; then
    cp "$suite/$probe" "$bench/"
fi
uv python install 3.12.16 --no-bin
python=$(uv python find --managed-python 3.12.16)
"$python" --version
for component in klippy moonraker cli; do
    environment="$bench/$component-env"
    uv venv -q --python "$python" "$environment"
    uv pip sync -q --python "$environment/bin/python" "$suite/$component-requirements.txt"
    uv pip check -q --python "$environment/bin/python"
done
uv pip install -q --python "$bench/cli-env/bin/python" --no-deps --no-build-isolation "$bench/cli-src"
uv pip check -q --python "$bench/cli-env/bin/python"
"$bench/cli-env/bin/klip" --version

bwrap --unshare-all --new-session --die-with-parent --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin \
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dir /etc --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/os-release /etc/os-release --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache \
    "${toolchain_links[@]}" \
    --proc /proc --dev /dev --tmpfs /tmp --dir /run --dir /sys \
    --bind "$bench" "$bench" --chdir "$bench" \
    --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 --setenv HOME "$bench/home" \
    -- "$bench/moonraker-env/bin/python" -u "$bench/$probe" "${probe_args[@]}" "${host_namespaces[@]}"
