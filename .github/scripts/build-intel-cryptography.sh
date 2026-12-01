#!/bin/bash
# Probe a local build from the cryptography source pinned by the candidate lock.
set -euo pipefail

requirements=$1
destination=$2
base_python=${3:-python}
mkdir "$destination"
"$base_python" -I - "$requirements" "$destination" <<'PY'
from pathlib import Path
import re
import sys
import tomllib

requirements, destination = map(Path, sys.argv[1:])
lock = tomllib.loads(Path("uv.lock").read_text())
package, = (entry for entry in lock["package"] if entry["name"] == "cryptography")
source = package["sdist"]
url = source["url"]
if not re.fullmatch(r"https://files\.pythonhosted\.org/packages/[^\s]+\.tar\.gz", url):
    raise SystemExit("Unexpected cryptography source URL")
pin = source["hash"]
if not re.fullmatch(r"sha256:[0-9a-f]{64}", pin):
    raise SystemExit("Missing cryptography source SHA-256")
(destination / "source-url.txt").write_text(url + "\n")
(destination / "source.pin").write_text(f"{pin[7:]}  cryptography.tar.gz\n")
records = requirements.read_text().replace("\\\n", " ").splitlines()
selected = [row for row in records if re.match(r"(?:cffi|pycparser)==", row)]
if len(selected) != 2:
    raise SystemExit("Expected both CFFI and pycparser in the pinned lock")
(destination / "build-runtime.txt").write_text("\n".join(selected) + "\n")
runtime = [row for row in records if not row.startswith("cryptography==")]
if len(runtime) + 1 != len(records):
    raise SystemExit("Expected exactly one pinned cryptography dependency")
(destination / "runtime-without-cryptography.txt").write_text("\n".join(runtime) + "\n")
PY

curl --fail --silent --show-error --location --retry 3 --retry-all-errors --max-time 45 \
  "$(cat "$destination/source-url.txt")" --output "$destination/cryptography.tar.gz"
(cd "$destination" && shasum -a 256 -c source.pin)

"$base_python" -I -m venv "$destination/builder"
builder="$destination/builder/bin/python"
cat > "$destination/tools.txt" <<'EOF'
maturin==1.14.1 --hash=sha256:f3306078070c1508fd715b9116070cbcaff5959024272a9f1e6f5cb29768b86c --hash=sha256:ffe5ad71f21d1e6603c4dd75f7fee34adf5ed5ebcebb692886549888ebb329ed
setuptools==84.2.1 --hash=sha256:ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2
EOF
"$builder" -I -m pip --isolated --disable-pip-version-check install --require-hashes --only-binary :all: \
  -r "$destination/tools.txt" -r "$destination/build-runtime.txt"

export OPENSSL_DIR="$(brew --prefix openssl@3)"
export PATH="$destination/builder/bin:$PATH"
export CARGO_HOME="$destination/cargo-home"
mkdir "$CARGO_HOME"
test -f "$OPENSSL_DIR/include/openssl/opensslv.h"
{
  rustc --version
  cargo --version
  clang --version
  "$OPENSSL_DIR/bin/openssl" version
  "$builder" --version
} > "$destination/toolchain.txt"
cat "$destination/toolchain.txt"

build_started=$SECONDS
"$builder" -I -m pip --isolated --disable-pip-version-check wheel --no-build-isolation --no-deps --no-cache-dir \
  "$destination/cryptography.tar.gz" --wheel-dir "$destination/wheelhouse" 2>&1 | tee "$destination/build.log"
printf '%s\n' "$((SECONDS - build_started))" > "$destination/build-seconds.txt"
(cd "$destination/wheelhouse" && shasum -a 256 *.whl) > "$destination/local-wheel.sha256"
