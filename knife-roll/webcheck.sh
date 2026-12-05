#!/usr/bin/env bash
# Security-header + CSP check for ONE url: clickjacking protection,
# X-Content-Type-Options, Permissions-Policy, Cache-Control, weak CSP directives.
# Contacts the target with one GET request, so it needs --scope FILE like
# `recon --active`. Redirects are never followed: re-run with the Location url.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCOPE_CHECK="$REPO_DIR/skills/chef-knife-roll/scripts/scope_check.py"
URL="" SCOPE="" INSECURE=""

usage() {
  cat <<'EOF'
usage: zsc webcheck <url> --scope FILE [--insecure]

Checks the security headers and CSP of one url's response (clickjacking,
X-Content-Type-Options, Permissions-Policy, Cache-Control, weak CSP) and
prints the CSP for https://csp-evaluator.withgoogle.com.

Sends one GET request to <url>, so --scope FILE must cover its host.
Redirects are not followed: re-run with the Location url if it is in scope.
--insecure   accept an untrusted TLS certificate (internal test CAs)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --scope) [[ $# -ge 2 ]] || { echo "--scope needs a file" >&2; exit 2; }; SCOPE=$2; shift ;;
    --insecure) INSECURE=1 ;;
    -h|--help) usage; exit 0 ;;
    --*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *) [[ -z $URL ]] || { echo "only one url is supported" >&2; exit 2; }; URL=$1 ;;
  esac
  shift
done

[[ -n $URL ]] || { usage >&2; exit 2; }
[[ $URL =~ ^https?://[^[:space:]]+$ ]] || { echo "url must be an http(s) url without whitespace" >&2; exit 2; }
[[ -n $SCOPE ]] || { echo "webcheck contacts the target: --scope FILE is required" >&2; exit 2; }
[[ -r $SCOPE ]] || { echo "scope file is not readable: $SCOPE" >&2; exit 2; }
for cmd in curl python3; do
  command -v "$cmd" >/dev/null 2>&1 || { echo "missing tool: $cmd" >&2; exit 1; }
done

python3 "$SCOPE_CHECK" "$URL" --scope "$SCOPE" || exit $?   # 1 = out of scope, 2 = bad scope file

tls=(); [[ $INSECURE ]] && tls=(-k)
hdr=$(curl -sS "${tls[@]}" -D - -o /dev/null --max-time 20 "$URL")

get() {  # get NAME -> header value of the response, empty if absent
  printf '%s\n' "$hdr" | awk -v n="$1:" 'index(tolower($0), n) == 1 { sub(/^[^:]*: */, ""); sub(/\r$/, ""); print; exit }'
}
say() { printf '%-8s %s\n' "$1" "$2"; }
flag() { if [[ -n $2 ]]; then say ok "$1 set"; else say FINDING "$1 missing"; fi; }

status=$(printf '%s\n' "$hdr" | awk 'NR==1{print $2}')
if [[ $status =~ ^3[0-9][0-9]$ ]]; then
  echo "redirect ($status) to: $(get location)"
  echo "not evaluated: redirects are not followed; re-run with that url if it is in scope" >&2
  exit 1
fi

xfo=$(get x-frame-options)
csp=$(get content-security-policy)
fa=$(printf '%s' "$csp" | awk '{ s=tolower($0); if (match(s, /frame-ancestors[^;]*/)) { v=substr($0, RSTART+15, RLENGTH-15); sub(/^ +/, "", v); print v } }')

echo "== response headers =="
printf '%s\n' "$hdr"
echo "== checks =="
if [[ -n $xfo || ( -n $fa && $fa != '*' ) ]]; then
  say ok "clickjacking: X-Frame-Options or CSP frame-ancestors set"
else
  say FINDING "clickjacking: no X-Frame-Options and no CSP frame-ancestors"
fi
xcto=$(get x-content-type-options | tr 'A-Z' 'a-z')
if [[ $xcto == nosniff ]]; then say ok "X-Content-Type-Options: nosniff"; else say FINDING "X-Content-Type-Options: missing or not nosniff"; fi
flag Permissions-Policy "$(get permissions-policy)"
flag Cache-Control "$(get cache-control)"

if [[ -z $csp ]]; then
  say FINDING "no Content-Security-Policy"
else
  say ok "Content-Security-Policy present"
  dirs=$(printf '%s' "$csp" | awk 'BEGIN{RS=";"} { s=tolower($0); sub(/^ +/, "", s); if (s ~ /^(script-src|default-src) /) print s }')
  for tok in "unsafe-inline" "unsafe-eval" "*" "data:" "blob:"; do
    if grep -qF -- "$tok" <<<"$dirs"; then say FINDING "weak CSP: '$tok' in script-src/default-src"; fi
  done
  echo "  CSP (paste into https://csp-evaluator.withgoogle.com): $csp"
fi
