#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "--help" ]]; then
    printf '%s\n' 'Usage: tests/integration/run-upstream.sh [--baseline | --afterimage | --observe | --observe-stable] [GIT_REVISION]' \
        '       tests/integration/run-upstream.sh (--observe | --observe-stable) [--wheel FILE --wheel-sha256 SHA256] [--single-cpu] [GIT_REVISION]' \
        '       tests/integration/run-upstream.sh (--interactive-editor | --interactive-editor-stable) [--wheel FILE --wheel-sha256 SHA256] [GIT_REVISION]' \
        'Runs pinned upstream processes with a private software MCU on Linux x86-64.' \
        '--baseline accepts the missing JSON dispatch field from Sprint 2.' \
        '--afterimage checks leaked and restored macro state with portable snapshots.' \
        '--observe qualifies the installed observation CLI against pinned upstream.' \
        '--observe-stable uses Moonraker v0.11.0 and Klipper v0.14.0.' \
        '--interactive-editor checks explicit submission, history and independent broadcasts on a PTY.' \
        '--interactive-editor-stable applies the same probe to Moonraker v0.11.0 and Klipper v0.14.0.'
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
    --interactive-editor|--interactive-editor-stable)
        if [[ "$1" == --interactive-editor-stable ]]; then
            klipper=c9559fa04ec6b11fb1a9a1610903546319fcf310
            moonraker=985c1d0bbeb90bc057d34a232c9dc3b05e0c6c8d
        fi
        probe=interactive_editor_probe.py
        probe_args=()
        shift
        ;;
esac
die() {
    printf '%s\n' "$1" >&2
    exit 2
}

wheel=
wheel_sha=
single_cpu=0
wheel_probe=0
if [[ "$probe" == observe_probe.py || "$probe" == interactive_editor_probe.py ]]; then
    wheel_probe=1
fi
while (( $# )); do
    case "$1" in
        --wheel)
            [[ "$wheel_probe" == 1 && -z "$wheel" && ${2:-} == *.whl ]] || die 'Expected one wheel for an observation or editor probe'
            wheel=$2
            shift 2
            ;;
        --wheel-sha256)
            [[ "$wheel_probe" == 1 && -z "$wheel_sha" && ${2:-} =~ ^[0-9a-fA-F]{64}$ ]] || die 'Expected one 64-digit SHA256 for an observation or editor wheel'
            wheel_sha=${2,,}
            shift 2
            ;;
        --single-cpu)
            [[ "$probe" == observe_probe.py && "$single_cpu" == 0 ]] || die 'Expected --single-cpu once for an observation probe'
            single_cpu=1
            shift
            ;;
        --)
            shift
            break
            ;;
        -*) die "Unknown option: $1" ;;
        *) break ;;
    esac
done
if (( $# > 1 )); then
    die 'Expected at most one Git revision'
fi
checksum() {
    local actual
    actual=$(sha256sum < "$1")
    [[ "${actual%% *}" == "$wheel_sha" ]] || die 'Qualification wheel SHA256 mismatch'
}
if [[ -n "$wheel" || -n "$wheel_sha" ]]; then
    [[ -n "$wheel_sha" && -f "$wheel" && -r "$wheel" ]] || die 'Pass both a readable wheel file and its expected SHA256'
    checksum "$wheel"
fi
if [[ $(uname -s) != Linux || $(uname -m) != x86_64 || $(id -u) == 0 ]]; then
    printf '%s\n' 'A non-root Linux x86-64 environment is required' >&2
    exit 2
fi
for tool in bwrap git ip make uv; do
    command -v "$tool" >/dev/null || { printf 'Required: %s\n' "$tool" >&2; exit 2; }
done
affinity=()
bench_env=()
if (( single_cpu )); then
    command -v taskset >/dev/null || die 'Required for --single-cpu: taskset'
    allowed_cpus=$(awk '$1 == "Cpus_allowed_list:" {print $2}' /proc/self/status)
    [[ "$allowed_cpus" =~ ^([0-9]+) ]] || die 'Could not determine an allowed CPU'
    cpu=${BASH_REMATCH[1]}
    affinity=(taskset --cpu-list "$cpu")
    bench_env=(--setenv KLIPIPE_BENCH_CPU "$cpu")
fi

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
printf 'Start UTC: %s\nWorkspace: %s\nKlipipe: %s\nKlipper: %s\nMoonraker: %s\n' \
    "$(date -u +%FT%TZ)" "$bench" "$revision" "$klipper" "$moonraker"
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
bench_suite=$suite
if [[ -n "$wheel" ]]; then
    bench_suite="$bench/cli-src/tests/integration"
    mkdir "$bench/artifact"
    staged_wheel="$bench/artifact/${wheel##*/}"
    cp -- "$wheel" "$staged_wheel"
    checksum "$staged_wheel"
    printf 'Klipipe installation: exact wheel\nWheel SHA256: %s\n' "$wheel_sha"
else
    printf 'Klipipe installation: source revision\n'
fi
cp "$bench_suite/upstream_probe.py" "$bench/"
if [[ "$probe" != upstream_probe.py ]]; then
    cp "$bench_suite/$probe" "$bench/"
fi
sha256sum "$bench/$probe"
uv python install 3.12.16 --no-bin
python=$(uv python find --managed-python 3.12.16)
"$python" --version
for component in klippy moonraker cli; do
    environment="$bench/$component-env"
    uv venv -q --python "$python" "$environment"
    uv pip sync -q --python "$environment/bin/python" "$bench_suite/$component-requirements.txt"
    uv pip check -q --python "$environment/bin/python"
done
cli_python="$bench/cli-env/bin/python"
if [[ -n "$wheel" ]]; then
    "$python" -I -S "$suite/verify_observer_wheel.py" archive "$staged_wheel" "$bench/cli-src"
    uv pip install -q --python "$cli_python" --no-deps "$staged_wheel"
    "$cli_python" -I "$suite/verify_observer_wheel.py" installed "$staged_wheel" "$bench/cli-src"
else
    uv pip install -q --python "$cli_python" --no-deps --no-build-isolation "$bench/cli-src"
fi
uv pip check -q --python "$bench/cli-env/bin/python"
"$bench/cli-env/bin/klip" --version

"${affinity[@]}" bwrap --unshare-all --new-session --die-with-parent --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin \
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dir /etc --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/os-release /etc/os-release --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache \
    "${toolchain_links[@]}" \
    --proc /proc --dev /dev --tmpfs /tmp --dir /run --dir /sys \
    --bind "$bench" "$bench" --chdir "$bench" \
    --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 --setenv HOME "$bench/home" \
    "${bench_env[@]}" \
    -- "$bench/moonraker-env/bin/python" -u "$bench/$probe" "${probe_args[@]}" "${host_namespaces[@]}"
printf 'End UTC: %s\n' "$(date -u +%FT%TZ)"
