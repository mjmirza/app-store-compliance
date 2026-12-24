#!/usr/bin/env bash
# Gauntlet for verify-citations.py. Proves it catches the real fabricated
# citations found in the Jules PR flood, and stays quiet on genuine ones.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERIFY="$SCRIPT_DIR/verify-citations.py"
PASS=0
FAIL=0

ok() { echo "PASS  $1"; PASS=$((PASS + 1)); }
bad() { echo "FAIL  $1"; FAIL=$((FAIL + 1)); }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

net_up() { curl -sS -o /dev/null --max-time 10 https://developer.apple.com >/dev/null 2>&1; }

# 1. offline parse finds URLs and never touches the network
cat > "$WORK/a.md" <<'EOF'
https://eur-lex.europa.eu/eli/reg/2016/679/oj
https://support.google.com/googleplay/android-developer/answer/10787469
EOF
out="$(python3 "$VERIFY" --dir "$WORK" --offline 2>&1)"
grep -q "2 distinct URL" <<<"$out" && ok "offline mode finds both URLs" || bad "offline mode URL count"
grep -q "P1 https://eur-lex" <<<"$out" && ok "trust hierarchy classifies EUR-Lex as P1" || bad "trust classification"

# 2. empty tree is clean, not a crash
mkdir -p "$WORK/empty"
python3 "$VERIFY" --dir "$WORK/empty" --offline >/dev/null 2>&1 && ok "empty tree exits 0" || bad "empty tree"

# 3. malformed and huge input do not crash the parser
printf 'http://\nhttps://x\n%s\n' "$(head -c 20000 /dev/zero | tr '\0' 'x')" > "$WORK/empty/junk.md"
python3 "$VERIFY" --dir "$WORK/empty" --offline >/dev/null 2>&1 && ok "malformed input survives" || bad "malformed input"

# 3b. hidden tool-state directories are not cited sources, but .github is part of the repo
mkdir -p "$WORK/hid/.gstack" "$WORK/hid/.github"
echo "https://example.org/from-a-browser-log" > "$WORK/hid/.gstack/browse-network.log"
echo "https://www.ftc.gov/legal-library" > "$WORK/hid/.github/CONTRIBUTING.md"
out="$(python3 "$VERIFY" --dir "$WORK/hid" --offline 2>&1)"
grep -q "1 distinct URL" <<<"$out" && grep -q "ftc.gov" <<<"$out" && ! grep -q "browser-log" <<<"$out" && ok "hidden tool-state directories are skipped, .github is scanned" || bad "hidden tool-state directories are skipped, .github is scanned"

# 3c. a --files path that does not exist is an error, and a relative one is tried under --dir
out="$(cd / && python3 "$VERIFY" --dir "$WORK" --files no-such-folder/ --offline 2>&1)"; rc=$?
[ "$rc" -eq 2 ] && grep -q "does not exist" <<<"$out" && ok "a missing --files path fails loudly" || bad "a missing --files path fails loudly (rc=$rc)"
out="$(cd / && python3 "$VERIFY" --dir "$WORK" --files a.md --offline 2>&1)"
grep -q "2 distinct URL" <<<"$out" && ok "a relative --files path resolves under --dir from any directory" || bad "a relative --files path resolves under --dir from any directory"

# 3d. a soft-404 that echoes the requested path still matches the control fingerprint
out="$(python3 - "$VERIFY" <<'PYEOF'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("vc", sys.argv[1]); vc = importlib.util.module_from_spec(spec); spec.loader.exec_module(vc)
nav = b'<a href="/xcode/">Xcode</a>'
page = lambda u: nav + ('<meta name="omni_page" content="404:' + u + '" /><p>Page Not Found</p>').encode()
ctrl = vc.fingerprint(page("/news/?id=zzzz-control"))
fake = vc.fingerprint(page("/news/?id=fake-slug"))
amp = vc.fingerprint(page("/news/?id=bad&amp;"))
canon = vc.fingerprint(page("/news/?id=%7Azzz-control"))
short = vc.fingerprint(page("/x"))
real_body = nav + b'<meta name="omni_page" content="news:real-story" /><h1>A real article about /news/?id=real-story</h1>'
real = vc.fingerprint(real_body)
print(" ".join([
    "fake" if fake == ctrl else "FAKE-MISSED",
    "amp" if amp == ctrl else "AMP-MISSED",
    "canon" if canon == ctrl else "CANON-MISSED",
    "short" if short == ctrl else "SHORT-MISSED",
    "real" if real != ctrl else "REAL-FLAGGED",
]))
PYEOF
)"
grep -q "^fake amp canon short real$" <<<"$out" && ok "a soft-404 echoing its own path still matches the control" || bad "echoed-path soft-404 ($out)"

# 4 to 8 run the real verifier over HTTP against a local server, so no website decides the result.
cat > "$WORK/local.py" <<'PYEOF'
import contextlib, http.server, importlib.util, io, os, sys, threading

verify, work = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("vc", verify)
vc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vc)
PAGES = {"/real": (200, b"<h1>A real article</h1>"), "/blocked": (429, b""), "/fault": (503, b"")}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        code, body = PAGES.get(self.path, (404, b"") if self.path.startswith("/gone") else (200, b"<h1>Index</h1>"))
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
host = "127.0.0.1:%d" % server.server_port
os.environ["no_proxy"] = "127.0.0.1"
vc.SOFT404_PROBES = {host: "http://%s/control" % host}


def run(name, path, allow=False):
    folder = os.path.join(work, "local-" + name)
    os.makedirs(folder)
    url = "http://%s%s" % (host, path)
    open(os.path.join(folder, "f.md"), "w").write("Source: %s\n" % url)
    if allow:
        open(os.path.join(folder, ".citation-allowlist"), "w").write(url + "\n")
    out = io.StringIO()
    sys.argv = [verify, "--dir", folder]
    with contextlib.redirect_stdout(out):
        rc = vc.main()
    print(name, rc, " ".join(out.getvalue().split()))


run("fake", "/made-up")
run("gone", "/gone")
run("real", "/real")
run("blocked", "/blocked")
run("fault", "/fault")
run("allowed", "/gone", allow=True)
server.shutdown()
server.server_close()
run("refused", "/real")
PYEOF
res="$(python3 "$WORK/local.py" "$VERIFY" "$WORK" 2>&1)"
expect() {
  if grep -qE "$2" <<<"$res"; then ok "$1"; else bad "$1: $(grep "^${2:1:4}" <<<"$res" || echo "$res")"; fi
}
expect "a page that answers 200 with the control's body is fabricated" "^fake 1 .*FABRICATED.*FAIL"
expect "a 404 is unreachable and fails" "^gone 1 .*UNREACHABLE.*\[404\].*FAIL"
expect "a real page passes clean (no false positive)" "^real 0 .*verified real\. 1 .*PASS"
expect "a 429 is blocked, not dead" "^blocked 0 .*bot-blocked, not a defect\. 1 .*PASS"
expect "a 503 is a host fault, not dead" "^fault 0 .*HOST FAULT.*\[503\].*PASS"
expect "an allowlisted dead link passes" "^allowed 0 .*PASS"
expect "a host that refuses the connection is unreachable" "^refused 1 .*UNREACHABLE.*\[ERR\].*FAIL"

# The same checks against Apple's and Google's own sites. Run them by hand, a site can refuse at any time.
if [ "${CITATION_LIVE:-0}" != "1" ]; then
  echo "SKIP  live site checks (set CITATION_LIVE=1 to run them)"
elif ! net_up; then
  echo "SKIP  live site checks (offline)"
else
  # L1. THE RED TEST. A known-fabricated Apple slug must be caught, even though
  #    it returns HTTP 200, because it serves the same body as a bogus control.
  mkdir -p "$WORK/fab"
  echo "Source: https://developer.apple.com/news/?id=required-reason-apis" > "$WORK/fab/bad.md"
  out="$(python3 "$VERIFY" --dir "$WORK/fab" 2>&1)"
  rc=$?
  grep -q "FABRICATED" <<<"$out" && ok "catches soft-404 Apple citation that returns HTTP 200" \
    || bad "MISSED soft-404 Apple citation"
  [ "$rc" -ne 0 ] && ok "exits non-zero on a fabricated citation" || bad "exit code on fabrication"

  # L2. A hard-404 Google slug must be reported unreachable
  mkdir -p "$WORK/dead"
  echo "Source: https://support.google.com/googleplay/android-developer/answer/datasafety" > "$WORK/dead/bad.md"
  out="$(python3 "$VERIFY" --dir "$WORK/dead" 2>&1)"
  grep -qE "UNREACHABLE|404" <<<"$out" && ok "catches hard-404 Google citation" || bad "missed hard-404"

  # L3. NEGATIVE CASE. Genuine citations must pass clean, or the gate is noise.
  mkdir -p "$WORK/good"
  cat > "$WORK/good/ok.md" <<'EOF'
https://support.google.com/googleplay/android-developer/answer/10787469
https://developer.apple.com/documentation/bundleresources/privacy-manifest-files
EOF
  out="$(python3 "$VERIFY" --dir "$WORK/good" 2>&1)"
  rc=$?
  grep -q "PASS" <<<"$out" && ok "genuine citations pass clean (no false positive)" || bad "false positive on real URLs"
  [ "$rc" -eq 0 ] && ok "exits 0 when all citations are real" || bad "exit code on clean input"

  # L4. allowlist suppresses an intentional unreachable fixture URL
  mkdir -p "$WORK/alw"
  echo "https://randomblogsite.com/gdpr-rumor" > "$WORK/alw/f.md"
  echo "https://randomblogsite.com/gdpr-rumor" > "$WORK/alw/.citation-allowlist"
  python3 "$VERIFY" --dir "$WORK/alw" >/dev/null 2>&1 && ok "allowlist suppresses test fixture URL" || bad "allowlist"
fi

echo
echo "verify-citations gauntlet. $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ] || exit 1
