#!/bin/sh
# Attach the four installer archives and their checksums to an existing GitHub release.
#
# The release workflow builds one archive per target on a matching host, downloads them into one
# directory, and calls this from the only job that holds the write token. Nothing here builds or
# runs the archives.
#
# Spacedock's installer reads releases/latest, one compass_<version>_<os>_<arch>.tar.gz per target
# and a checksums.txt of `sha256  filename` lines, with <version> the tag without its `v`.
#
# Usage: publish-cli.sh <tag> <archive-dir> [--dry-run | --attested-checksums <sha256>]
set -eu
unset CDPATH
usage='usage: publish-cli.sh <tag> <archive-dir> [--dry-run | --attested-checksums <sha256>]'
tag="${1:?$usage}"
dir="${2:?$usage}"
mode="${3:-}"
expected_digest="${4:-}"
version="${tag#v}"

case "$mode" in
"") expected_args=2 ;;
--dry-run) expected_args=3 ;;
--attested-checksums) expected_args=4 ;;
*) echo "publish-cli.sh: unknown option $mode" >&2; exit 1 ;;
esac
[ "$#" -eq "$expected_args" ] || { echo "$usage" >&2; exit 1; }

case "$version" in
*[!0-9.]* | .* | *. | *..* | "") echo "publish-cli.sh: $tag is not a plain X.Y.Z tag" >&2; exit 1 ;;
esac
[ "$(echo "$version" | tr -cd . | wc -c)" -eq 2 ] || { echo "publish-cli.sh: $tag is not a plain X.Y.Z tag" >&2; exit 1; }
[ -d "$dir" ] || { echo "publish-cli.sh: no directory $dir" >&2; exit 1; }
dir="$(cd "$dir" && pwd)"

# Exactly the four expected archives: a missing target would leave installs on that platform
# failing, and a stray file would ship under the release unreviewed.
set --
for target in darwin_arm64 darwin_amd64 linux_arm64 linux_amd64; do
	name="compass_${version}_${target}.tar.gz"
	[ -f "$dir/$name" ] || { echo "publish-cli.sh: missing $name in $dir" >&2; exit 1; }
	set -- "$@" "$name"
done
for found in "$dir"/*; do
	case " $* checksums.txt " in
	*" $(basename "$found") "*) ;;
	*) echo "publish-cli.sh: unexpected file $(basename "$found") in $dir" >&2; exit 1 ;;
	esac
done

sha256() {
	if command -v shasum >/dev/null 2>&1; then
		shasum -a 256 "$@"
	else
		sha256sum "$@"
	fi
}
(cd "$dir" && sha256 "$@" >checksums.txt)

case "$mode" in
--dry-run)
	echo "would run: gh release upload $tag $* checksums.txt --clobber"
	exit 0 ;;
--attested-checksums)
	digest=$(sha256 <"$dir/checksums.txt")
	if [ "${digest%% *}" != "$expected_digest" ]; then
		echo "publish-cli.sh: checksums.txt does not match the attested digest" >&2
		echo "Use Re-run all jobs on the release run. If an older target rejects --attested-checksums, contact the release owner." >&2
		exit 1
	fi ;;
esac
# gh finds the repository from the working directory, so the upload runs where this script was
# started, which is the checkout, and not inside $dir, which is not a repository: the first release
# to use this failed that way. gh names each asset by its file name, so full paths attach the same
# five names. --clobber makes a re-run attach again instead of failing on the first run's files.
count=$#
while [ "$count" -gt 0 ]; do
	set -- "$@" "$dir/$1"
	shift
	count=$((count - 1))
done
gh release upload "$tag" "$@" "$dir/checksums.txt" --clobber
