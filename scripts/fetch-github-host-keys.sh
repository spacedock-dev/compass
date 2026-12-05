#!/bin/sh

fetch_github_host_keys() (
	set +x # The caller can source this helper from a traced shell.
	# Keep the header out of argv and the token out of curl's environment. Reject characters
	# outside the bearer-token alphabet because curl reads one header per line from stdin.
	unset github_meta_token
	github_meta_token="${GITHUB_TOKEN:-}"
	unset GITHUB_TOKEN
	case "$github_meta_token" in
	*[!abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._~+/=-]*) return 1 ;;
	esac

	body="$1/github-meta.json"
	retry_delay=1
	while :; do
		result=0
		# A curlrc could add redirects or traces. --disable only works as the first option.
		status=$(
			if [ -n "$github_meta_token" ]; then
				printf 'Authorization: Bearer %s\n' "$github_meta_token"
			fi | curl --disable --proto '=https' --tlsv1.2 --fail --silent --max-time 8 \
				--header @- --output "$body" --write-out '%{http_code}' \
				https://api.github.com/meta 2>/dev/null
		) || result=$?
		case "$result:$status" in
		0:200)
			rows=$(jq -ers '
				"\\A[A-Za-z0-9@._+-]+ [A-Za-z0-9+/]+={0,2}( [^\\p{Cc}]+)?\\z" as $key |
				select(length == 1) | .[0].ssh_keys | arrays |
				select(length > 0 and all(.[]; type == "string" and test($key))) |
				.[] | split(" ") | .[0:2] | "github.com " + join(" ")' \
				<"$body" 2>/dev/null) || {
				printf '%s\n' 'fetch-github-host-keys.sh: invalid GitHub SSH host key metadata' >&2
				return 1
			}
			# Fingerprinting a whole file can succeed even if OpenSSH skips an invalid row.
			key_file="$1/github-host-key"
			ed25519_seen=no ecdsa_seen=no rsa_seen=no
			rotation='For a confirmed rotation, verify GitHub Docs against the live keys and update the pin in a one-line PR.'
			while IFS= read -r row; do
				printf '%s\n' "$row" >|"$key_file" || return 1
				key=${row#github.com }
				algorithm=${key%% *}
				fingerprint=$(ssh-keygen -lf "$key_file" -E sha256 2>/dev/null) || {
					printf '%s\n' 'fetch-github-host-keys.sh: invalid GitHub SSH host key' >&2
					return 1
				}
				fingerprint=${fingerprint#* }
				fingerprint=${fingerprint%% *}
				# Compared on 2026-12-05 using ssh-keygen -lf on ssh_keys from https://api.github.com/meta
				# and https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints
				# A rotation requires review so the API response cannot replace the trust anchor.
				case "$algorithm $fingerprint" in
				'ssh-ed25519 SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU') ed25519_seen=yes ;;
				'ecdsa-sha2-nistp256 SHA256:p2QAMXNIC1TJYWeIOttrVc98/R1BUFWu3/LiyKgUfQM') ecdsa_seen=yes ;;
				'ssh-rsa SHA256:uNiVztksCsDhcc0u9e8BujQXVUpKZIDTMczCvj3tD2s') rsa_seen=yes ;;
				*)
					printf 'fetch-github-host-keys.sh: unpinned GitHub host key for %s. %s\n' "$algorithm" "$rotation" >&2
					return 1
					;;
				esac
			done <<EOF
$rows
EOF
			missing=
			[ "$ed25519_seen" = yes ] || missing="$missing ssh-ed25519"
			[ "$ecdsa_seen" = yes ] || missing="$missing ecdsa-sha2-nistp256"
			[ "$rsa_seen" = yes ] || missing="$missing ssh-rsa"
			if [ -n "$missing" ]; then
				printf 'fetch-github-host-keys.sh: missing pinned GitHub host key for%s. %s\n' "$missing" "$rotation" >&2
				return 1
			fi
			printf '%s\n' "$rows"
			return
			;;
		# A fresh request can clear DNS, connect, timeout, TLS handshake and stream I/O
		# failures. Treat certificate verification and local I/O errors as terminal.
		22:403 | 22:429 | 22:5[0-9][0-9] | \
		5:* | 6:* | 7:* | 16:* | 18:* | 28:* | 35:* | 52:* | 55:* | 56:* | 92:* | 95:* | 96:* | 97:*) ;;
		*) return 1 ;;
		esac
		# Four 8-second requests and waits of 1, 2 and 4 seconds take at most 39 seconds.
		[ "$retry_delay" -le 4 ] || return 1
		sleep "$retry_delay"
		retry_delay=$((retry_delay * 2))
	done
)
