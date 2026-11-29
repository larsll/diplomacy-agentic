#!/usr/bin/env bash
# Install a pinned AWS Emulator release into a local directory, without sudo.
#
# Usage: scripts/install_aws_emulator.sh <version> <install-dir>
#
# Downloads the signed Debian package for this machine's architecture, verifies its signature
# against the AWS publishing key (checking the key's documented fingerprint first), and extracts
# it into <install-dir>/<version>/. The binary ends up at
# <install-dir>/<version>/opt/aws-emulator/bin/aws-emulator. See
# https://docs.aws.amazon.com/emulator/latest/userguide/getting-started-linux.html
set -euo pipefail

version="${1:?usage: $0 <version> <install-dir>}"
install_dir="${2:?usage: $0 <version> <install-dir>}"
base_url="https://downloads.aws.com/aws-emulator/packages/aws-emulator/LTS"
key_url="https://downloads.aws.com/keys/gpg/current.asc"
expected_fingerprint="98BCF336A3BE53B734E967C52E5BF49BD940F624"

case "$(uname -m)" in
  x86_64) arch=amd64 ;;
  aarch64 | arm64) arch=arm64 ;;
  *) echo "Unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
for tool in curl gpg dpkg-deb; do
  command -v "$tool" >/dev/null || { echo "$tool is required to install AWS Emulator" >&2; exit 1; }
done

target="$install_dir/$version"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
package="aws-emulator_${version}-1_${arch}.deb"

echo "Downloading AWS Emulator $version ($arch)..."
curl -fsSL -o "$work/$package" "$base_url/$package"
curl -fsSL -o "$work/$package.sig" "$base_url/$package.sig"
curl -fsSL -o "$work/key.asc" "$key_url"

export GNUPGHOME="$work/gnupg"
mkdir -m 700 "$GNUPGHOME"
gpg --quiet --import "$work/key.asc" 2>/dev/null
fingerprint="$(gpg --with-colons --fingerprint | awk -F: '$1 == "fpr" { print $10; exit }')"
if [[ "$fingerprint" != "$expected_fingerprint" ]]; then
  echo "AWS publishing key fingerprint mismatch: got $fingerprint" >&2
  exit 1
fi
gpg --quiet --verify "$work/$package.sig" "$work/$package" 2>/dev/null \
  || { echo "Signature verification failed for $package" >&2; exit 1; }

rm -rf "$target"
mkdir -p "$target"
dpkg-deb -x "$work/$package" "$target"
"$target/opt/aws-emulator/bin/aws-emulator" -v
