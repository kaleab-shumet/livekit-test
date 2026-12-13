#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
umask 077
if [[ -f .env ]]; then set -a; source .env; set +a; fi
for tool in python3 node npm curl tar sha256sum; do
  command -v "$tool" >/dev/null || { echo "Missing $tool. See README prerequisites." >&2; exit 1; }
done
node -e 'if (Number(process.versions.node.split(".")[0]) < 18) process.exit(1)' || { echo 'Node.js >=18 required (22 recommended)' >&2; exit 1; }
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
mkdir -p bin
version="${LIVEKIT_VERSION:-1.14.0}"
version="${version#v}"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo 'Invalid LIVEKIT_VERSION' >&2; exit 1; }
case "$(uname -m)" in x86_64) arch=amd64;; aarch64|arm64) arch=arm64;; *) echo 'Only Linux amd64/arm64 supported' >&2; exit 1;; esac
[[ "$(uname -s)" == Linux ]] || { echo 'Run install.sh inside Linux' >&2; exit 1; }
download_dir="$(mktemp -d)"
trap 'rm -rf -- "$download_dir"' EXIT
asset="livekit_${version}_linux_${arch}.tar.gz"
base="https://github.com/livekit/livekit/releases/download/v${version}"
echo "Downloading official LiveKit v${version} (${arch})"
curl --fail --location --retry 3 "$base/$asset" -o "$download_dir/$asset"
curl --fail --location --retry 3 "$base/checksums.txt" -o "$download_dir/checksums.txt"
(
  cd "$download_dir"
  awk -v asset="$asset" '$2 == asset || $2 == "*" asset {print}' checksums.txt > selected-checksum.txt
  [[ -s selected-checksum.txt ]] || { echo 'No checksum for release asset' >&2; exit 1; }
  sha256sum --check selected-checksum.txt
)
tar -xzf "$download_dir/$asset" -C "$download_dir" livekit-server
install -m 755 "$download_dir/livekit-server" bin/livekit-server
printf '%s\n' "$version" > bin/livekit-version
(
  cd frontend
  if [[ -f package-lock.json ]]; then npm ci; else npm install; fi
  npm run build
)
echo 'Installed. Copy .env.example to .env, configure networking, then run ./start.sh.'
