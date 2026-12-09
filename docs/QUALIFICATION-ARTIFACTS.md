# Build and retain exact qualification artifacts

A Git commit and its source archive identify the source input. Record the
SHA-256 of each wheel and sdist actually installed for qualification. Retain
those bytes and the manifest together. A rebuild can confirm the revision and
module contents even when its distribution digest differs.

## Build from an exact revision

Run from the named Git checkout. Use a disposable build environment with
CPython 3.13.18 and the versions below. This command builds locally without
changing the checkout, publishing or starting hosted jobs.

```bash
revision=$(git rev-parse HEAD)
work=$(mktemp -d)
python3.13 -m venv "$work/build"
builder="$work/build/bin/python"
"$builder" -m pip install --disable-pip-version-check \
  'build==1.6.1' 'setuptools==82.0.1' 'wheel==0.46.3' \
  'packaging==26.4' 'pyproject-hooks==1.3.3'
mkdir "$work/source" "$work/dist"
git archive --format=tar "$revision" > "$work/source.tar"
test "$(git get-tar-commit-id < "$work/source.tar")" = "$revision" || exit 1
tar -xf "$work/source.tar" -C "$work/source"
build_epoch=$(git show -s --format=%ct "$revision")
SOURCE_DATE_EPOCH="$build_epoch" TZ=UTC LC_ALL=C PYTHONHASHSEED=0 \
  "$builder" -m build --no-isolation --outdir "$work/dist" "$work/source"
(
  cd "$work/dist" || exit 1
  "$builder" - <<'PY'
from hashlib import file_digest
from pathlib import Path

for artifact in sorted([*Path().glob("*.whl"), *Path().glob("*.tar.gz")]):
    with artifact.open("rb") as stream:
        print(file_digest(stream, "sha256").hexdigest(), " ", artifact.name, sep="")
PY
) > "$work/dist/SHA256SUMS"
shasum -a 256 "$work/source.tar"
(cd "$work/dist" && shasum -a 256 -c SHA256SUMS)
```

Record the full Git SHA, archive SHA-256, interpreter and build package
versions, source date epoch, and the distribution manifest in the qualification
record. Validate the archive and installed modules using the
[portable recorder](PORTABLE-QUALIFICATION.md) or the
[exact-wheel simulator verifier](UPSTREAM-SIMULATION.md). Retain the wheel,
sdist and checksum manifest together in the authorized evidence store. After a
transfer, verify the returned bytes against the recorded manifest. Keep
locally qualified candidates separate from published artifacts.

## Scope of reproducibility

The independent review reproduced the Git archive digests for WP2, WP3 and
WP4. Its newly built distribution digests differed from the originally tested
artifacts, with equivalent archived wheel modules. Historical artifact identity
continues to refer to the originally retained files.

The fixed-epoch experiment on `c8b4bc26c8ab818316a824b4583bc3574f7cc49c`
used two independent extractions and the toolchain above. Both wheels matched
byte for byte. The sdists had identical member names and file contents, while
gzip header timestamps and the uncompressed tar bytes differed. This single
toolchain result supports repeating the controlled wheel build. It establishes
neither portable bit-for-bit wheel builds across toolchains nor identical
sdists. Exact identity for both formats comes from retaining and verifying the
tested distribution files.
