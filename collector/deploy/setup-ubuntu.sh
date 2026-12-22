#!/bin/bash
# Install or update netmon on an Ubuntu server.
#
#   sudo bash setup-ubuntu.sh <commit>       install or update to this commit (7 to 40 hex characters)
#   bash setup-ubuntu.sh --render DIR        only write the netmon command and the systemd units into DIR
#
# Use the copy of this script that belongs to the commit you install: the units come from the script.
# It never starts, restarts or enables a service, because every start of netmon-api tries a login on each
# NVR and a wrong password can lock an account. It never touches config.toml, /etc/netmon, tls, secrets,
# data or any *.service.d drop-in. If the server needs a proxy: export HTTPS_PROXY and use sudo -E.
set -euo pipefail
umask 022

BASE=/opt/netmon
UNITS=/etc/systemd/system
COMMAND=/usr/local/sbin/netmon
ARCHIVE=https://github.com/Somaiya-Vidyavihar-IT/somaiya-it-dashboards/archive
WORK=
SWAPPED=no

refuse() {
  echo "$1" >&2
  exit 2
}

check_request() { # commit
  [[ $1 =~ ^[0-9a-f]{7,40}$ ]] || refuse "Refused: not a commit number (7 to 40 characters, 0-9 and a-f)."
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || refuse "Refused: netmon needs Python 3.11 or newer."
  [ "$(id -u)" = 0 ] || refuse "Refused: run this as root (sudo)."
}

# ---- the netmon command and the systemd units ----

render_job() { # dir, verb, time limit, OnCalendar lines
  cat >"$1/netmon-$2.service" <<EOF
[Unit]
Description=netmon $2
After=network-online.target
[Service]
Type=oneshot
User=netmon
Group=netmon
EnvironmentFile=/etc/netmon/passwords.env
WorkingDirectory=/opt/netmon/app/collector
ExecStart=/opt/netmon/venv/bin/python -m netmon --config /opt/netmon/config.toml $2
TimeoutStartSec=$3
ProtectSystem=full
ProtectHome=true
PrivateTmp=true
EOF
  cat >"$1/netmon-$2.timer" <<EOF
[Unit]
Description=netmon $2 schedule
[Timer]
$4
Persistent=true
[Install]
WantedBy=timers.target
EOF
}

render() { # dir
  mkdir -p "$1"
  cat >"$1/netmon" <<'EOF'
#!/bin/sh
# Run a netmon command as user netmon with /etc/netmon/passwords.env, like the services. Use: sudo netmon <verb> ...
exec systemd-run --quiet --pty --wait --collect --uid=netmon --gid=netmon \
  -p EnvironmentFile=/etc/netmon/passwords.env -p WorkingDirectory=/opt/netmon/app/collector \
  /opt/netmon/venv/bin/python -m netmon --config /opt/netmon/config.toml "$@"
EOF
  chmod 750 "$1/netmon"
  cat >"$1/netmon-api.service" <<'EOF'
[Unit]
Description=netmon HTTPS API for the Network and CCTV dashboards
After=network-online.target
Wants=network-online.target

[Service]
User=netmon
Group=netmon
EnvironmentFile=/etc/netmon/passwords.env
WorkingDirectory=/opt/netmon/app/collector
ExecStart=/opt/netmon/venv/bin/python -m netmon --config /opt/netmon/config.toml serve
Restart=always
RestartSec=60
ProtectSystem=full
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
  render_job "$1" run 2h $'OnCalendar=*-*-* 08:00:00 Asia/Kolkata\nOnCalendar=*-*-* 16:30:00 Asia/Kolkata'
  render_job "$1" reach 10min 'OnCalendar=*:00/15'
  render_job "$1" uplinks 9min 'OnCalendar=*:00/10'
  render_job "$1" wlc 20min 'OnCalendar=*:20'
  render_job "$1" apsaver 5min 'OnCalendar=*:00/10'
  render_job "$1" publish 3min 'OnCalendar=*:03/5'
}

# ---- install ----

prepare_server() { # packages, user and folders, only where missing
  local package missing=()
  for package in python3-venv iputils-ping curl; do
    dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -q 'install ok installed' || missing+=("$package")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    apt-get update
    # Mode l: Ubuntu's needrestart only lists services after an install. By default it can restart them.
    NEEDRESTART_MODE=l apt-get install -y "${missing[@]}"
  fi
  id netmon >/dev/null 2>&1 || useradd --system --home-dir "$BASE" --shell /usr/sbin/nologin netmon
  [ -d "$BASE" ] || install -d -o root -g netmon -m 750 "$BASE"
  [ -d "$BASE/tls" ] || install -d -o root -g netmon -m 750 "$BASE/tls"
  [ -d "$BASE/secrets" ] || install -d -o root -g netmon -m 750 "$BASE/secrets"
  [ -d "$BASE/data" ] || install -d -o netmon -g netmon -m 750 "$BASE/data"
}

build_new() { # commit
  echo "Downloading $1 and building it beside the running version ..."
  rm -rf "$BASE/app.new" "$BASE/venv.new"
  curl -fsSL -o "$WORK/netmon.tgz" "$ARCHIVE/$1.tar.gz"
  mkdir "$BASE/app.new"
  tar -xzf "$WORK/netmon.tgz" -C "$BASE/app.new" --strip-components=1 --wildcards '*/collector'
  if [ ! -f "$BASE/app.new/collector/netmon/server.py" ]; then
    echo "The download of $1 holds no netmon code." >&2
    exit 1
  fi
  python3 -m venv "$BASE/venv.new"
  "$BASE/venv.new/bin/python" -m pip install -q --upgrade pip
  "$BASE/venv.new/bin/python" -m pip install -q -r "$BASE/app.new/collector/requirements.txt"
  chown -R root:netmon "$BASE/app.new" "$BASE/venv.new"
  chmod -R g+rX,o-rwx "$BASE/app.new" "$BASE/venv.new"
}

test_new() {
  echo "Running the unit tests as user netmon ..."
  cd "$BASE/app.new/collector"
  if ! sudo -u netmon "$BASE/venv.new/bin/python" -m unittest discover -s tests -t . >"$WORK/tests.log" 2>&1; then
    tail -n 40 "$WORK/tests.log" >&2
    echo "Unit tests failed:" >&2
    grep -E '^(FAIL|ERROR): ' "$WORK/tests.log" >&2 || true
    echo "Run this script again first: a test has failed once and passed on a rerun before." >&2
    exit 1
  fi
  tail -n 3 "$WORK/tests.log"
  cd /
}

swap_in() {
  # Both .prev folders go before anything moves, so a half-finished swap can only mean this one.
  rm -rf "$BASE/app.prev" "$BASE/venv.prev"
  if [ -e "$BASE/app" ]; then mv "$BASE/app" "$BASE/app.prev"; fi
  if [ -e "$BASE/venv" ]; then mv "$BASE/venv" "$BASE/venv.prev"; fi
  mv "$BASE/app.new" "$BASE/app"
  mv "$BASE/venv.new" "$BASE/venv"
  SWAPPED=yes
}

undo_half_swap() { # puts the old version back if swap_in stopped in the middle, otherwise does nothing
  if [ ! -e "$BASE/venv" ] && [ -e "$BASE/venv.prev" ]; then
    if [ -e "$BASE/app.prev" ]; then
      rm -rf "$BASE/app" && mv "$BASE/app.prev" "$BASE/app" || return 1
    fi
    mv "$BASE/venv.prev" "$BASE/venv"
  elif [ ! -e "$BASE/app" ] && [ -e "$BASE/app.prev" ]; then
    mv "$BASE/app.prev" "$BASE/app"
  fi
}

on_exit() {
  local status=$?
  set +e
  rm -rf "$WORK"
  if ! undo_half_swap; then
    echo "STOPPED in the middle of the swap and could not put the old version back. Look at $BASE before anything else." >&2
  elif [ "$status" != 0 ] && [ "$SWAPPED" = no ]; then
    echo "STOPPED. The installed version was not changed." >&2
  elif [ "$status" != 0 ]; then
    echo "STOPPED after the new code was put in place, while writing the units. Fix the error above and run this again." >&2
  fi
  exit "$status"
}

install_units() {
  install -m 750 "$WORK/units/netmon" "$COMMAND"
  install -m 644 "$WORK"/units/*.service "$WORK"/units/*.timer "$UNITS/"
  systemctl daemon-reload
}

print_next_steps() { # commit
  local previous
  echo
  echo "Installed $1. No service was started, restarted or enabled."
  echo "The timed jobs that are switched on use the new code from now on. netmon-api runs the old code until you restart it:"
  echo "  sudo systemctl restart netmon-api"
  echo "WARNING: every start uses a login attempt on each NVR, and a wrong password can lock its account."
  echo "Check config.toml, the passwords and the NVR hold first."
  if [ -e "$BASE/app.prev" ] && [ -e "$BASE/venv.prev" ]; then
    previous=$(cat "$BASE/app.prev/collector/RELEASE" 2>/dev/null || echo unknown)
    echo "To go back to the version before this one (release: $previous), run this and then the restart above:"
    echo "  sudo sh -c 'cd $BASE && rm -rf app.new venv.new && mv app app.new && mv venv venv.new && mv app.prev app && mv venv.prev venv'"
  fi
}

install_netmon() { # commit
  check_request "$1"
  WORK=$(mktemp -d)
  trap on_exit EXIT
  undo_half_swap
  prepare_server
  build_new "$1"
  test_new
  # After the tests, because they expect a copy without a release number. Always 7 characters: the page compares servers.
  echo "${1:0:7}" >"$BASE/app.new/collector/RELEASE"
  render "$WORK/units"
  swap_in
  install_units
  print_next_steps "$1"
}

main() {
  if [ "$#" = 2 ] && [ "$1" = --render ]; then
    render "$2"
  elif [ "$#" = 1 ] && [ "$1" != --render ]; then
    install_netmon "$1"
  else
    refuse "Usage: sudo bash setup-ubuntu.sh <commit>   or   bash setup-ubuntu.sh --render DIR"
  fi
}

main "$@"
