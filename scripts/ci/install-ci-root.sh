#!/usr/bin/env bash
# ROOT part of the own CI runners (label erp-ci; docs/development.md «Проверка PR»). Idempotent over an existing install
# (the image is never re-created, a mounted filesystem is never remounted); contains no real account, host or address —
# everything comes from the arguments. Run as root from a copy of scripts/ci, with the runners idle or stopped:
#
#   install-ci-root.sh --user <ci account> --repo <owner/repo> --actors <login,login> --actor-ids <id,id>
#                      --proxy-port <port> [--root /ci] [--runners 10] [--work-size 40G] [--tmp-size 8G]
#                      [--image /var/lib/erp-ci/work.img]
#   install-ci-root.sh --uninstall --user <ci account> [--root /ci] [--image …]
#   install-ci-root.sh --fstab-lines [--root …] [--image …] [--tmp-size …]   prints the two fstab lines (no root; tests)
#
# What it puts in place (root-owned and read-only for the CI account unless said otherwise):
#   <root>/hooks   job-started.sh (job gate + cleanup), check-event.py, prune.sh
#   <root>/etc     repository, allowed-actors, allowed-actor-ids (the job gate's inputs), proxy-port
#   <root>/tools   tool cache: Python 3.12 (python-build-standalone) and Node 22, as setup-python/setup-node look them up
#   <root>/bin     shellcheck and the PostgreSQL 16 client (PGDG debs for Ubuntu 24.04, pinned by version and sha256)
#   <root>/proxy   connect-proxy.py
#   <root>/w       work: an ext4 loop image of --work-size, nodev,nosuid; <root>/w/<n> owned by the CI account
#   <root>/tmp     job temp: tmpfs of --tmp-size, nodev,nosuid; <root>/tmp/<n> owned by the CI account (tmpfiles.d)
#   /etc/systemd/user/gh-runner@.service.d/erp-ci.conf   hook, tool cache, start only with both filesystems mounted
#   /etc/systemd/user/erp-ci-proxy.service               the proxy (enabled by the CI account's own part)
# Nothing downloaded is ever executed as root: the self-checks run as the CI account (runuser).
# Undo: --uninstall (removes all of the above; stop the runners or point CI_RUNNER back to GitHub first).
set -euo pipefail

CI_ROOT=/ci CI_USER="" REPO="" ACTORS="" ACTOR_IDS="" PROXY_PORT="" RUNNERS=10 WORK_SIZE=40G TMP_SIZE=8G
IMAGE=/var/lib/erp-ci/work.img UNINSTALL=0 PRINT_FSTAB=0
while [ $# -gt 0 ]; do
  case "$1" in
    --user) CI_USER=$2; shift 2 ;;
    --root) CI_ROOT=$2; shift 2 ;;
    --repo) REPO=$2; shift 2 ;;
    --actors) ACTORS=$2; shift 2 ;;
    --actor-ids) ACTOR_IDS=$2; shift 2 ;;
    --proxy-port) PROXY_PORT=$2; shift 2 ;;
    --runners) RUNNERS=$2; shift 2 ;;
    --work-size) WORK_SIZE=$2; shift 2 ;;
    --tmp-size) TMP_SIZE=$2; shift 2 ;;
    --image) IMAGE=$2; shift 2 ;;
    --uninstall) UNINSTALL=1; shift ;;
    --fstab-lines) PRINT_FSTAB=1; shift ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
done
# The production host must boot even when the image is damaged or missing: nofail, a short device timeout, no
# boot-time fsck (the ext4 journal replays on mount). nofail drops the ordering before local-fs.target, so the tmpfs
# is ordered before systemd-tmpfiles-setup explicitly: the per-runner temp dirs are created INSIDE the mounted tmpfs.
fstab_work_line() { echo "$1 $2/w ext4 loop,nodev,nosuid,nofail,x-systemd.device-timeout=15s 0 0"; }  # image root
fstab_tmp_line() {                                                                                     # root size
  echo "tmpfs $1/tmp tmpfs size=$2,mode=0755,nodev,nosuid,nofail,x-systemd.before=systemd-tmpfiles-setup.service 0 0"
}
if [ "$PRINT_FSTAB" = 1 ]; then fstab_work_line "$IMAGE" "$CI_ROOT"; fstab_tmp_line "$CI_ROOT" "$TMP_SIZE"; exit 0; fi
case "$CI_ROOT" in
  / | /home | /etc | /var | /usr | /opt | /root | /boot | /srv | /tmp | /bin | /sbin | /lib | /lib64 | /dev | /proc | /sys | /run)
    echo "--root $CI_ROOT is a system directory" >&2; exit 2 ;;
  /*/* | /?*) ;;
  *) echo "--root must be an absolute path" >&2; exit 2 ;;
esac
case "$CI_ROOT" in *..* | */ ) echo "--root must be a plain absolute path" >&2; exit 2 ;; esac
if [ "$UNINSTALL" = 1 ]; then
  # Refuse anything that does not look like this installation: root deletes these paths recursively.
  if [ ! -f "$CI_ROOT/hooks/job-started.sh" ] || [ ! -f "$CI_ROOT/etc/repository" ]; then
    echo "$CI_ROOT is not an erp-ci tree (no hooks/job-started.sh, etc/repository) — refused" >&2; exit 2
  fi
  case "$IMAGE" in /?*.img) ;; *) echo "--image must be an absolute path ending in .img" >&2; exit 2 ;; esac
  if [ -e "$IMAGE" ] && { [ ! -f "$IMAGE" ] || [ -L "$IMAGE" ]; }; then
    echo "$IMAGE is not a regular file — refused" >&2; exit 2
  fi
fi
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
if [ -z "$CI_USER" ] || ! id "$CI_USER" >/dev/null 2>&1; then echo "--user <existing CI account>" >&2; exit 2; fi
SRC=$(cd "$(dirname "$0")" && pwd)
DROPIN=/etc/systemd/user/gh-runner@.service.d/erp-ci.conf
log() { printf '== %s\n' "$*"; }
as_ci() { runuser -u "$CI_USER" -- "$@"; }   # run a downloaded binary as the CI account, never as root

if [ "$UNINSTALL" = 1 ]; then
  rm -f "$DROPIN" /etc/systemd/user/erp-ci-proxy.service /etc/tmpfiles.d/erp-ci.conf
  rmdir /etc/systemd/user/gh-runner@.service.d 2>/dev/null || true
  for mnt in "$CI_ROOT/tmp" "$CI_ROOT/w"; do if mountpoint -q "$mnt"; then umount "$mnt"; fi; done
  cp -p /etc/fstab /etc/fstab.bak-erp-ci
  awk -v w="$CI_ROOT/w" -v t="$CI_ROOT/tmp" '$2 != w && $2 != t' /etc/fstab.bak-erp-ci > /etc/fstab.new-erp-ci
  cat /etc/fstab.new-erp-ci > /etc/fstab && rm -f /etc/fstab.new-erp-ci
  systemctl daemon-reload
  rm -rf --one-file-system "$CI_ROOT"
  rm -f "$IMAGE"
  log "removed $CI_ROOT, its mounts, fstab lines (backup /etc/fstab.bak-erp-ci), systemd drop-ins and $IMAGE"
  exit 0
fi
if [ -z "$REPO" ] || [ -z "$ACTORS" ] || [ -z "$ACTOR_IDS" ] || [ -z "$PROXY_PORT" ]; then
  echo "--repo, --actors, --actor-ids and --proxy-port are required" >&2; exit 2
fi

PY_VERSION=3.12.16 PY_BUILD=20261215
PY_SHA256=bcf13b51a5db1de95ae4e72498c0d46f14dd79a7fee55b58cb7f4166687b9093
NODE_VERSION=22.24.0 NODE_SHA256=d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2
SHELLCHECK_VERSION=0.9.0 SHELLCHECK_SHA256=700324c6dd0ebea0117591c6cc9d7350d9c7c5c287acbad7630fa17b1d4d9e2f
# PostgreSQL 16 client for restore-drill: the two PGDG debs pinned like the tarballs above (no index download). When
# PGDG drops these files from its pool, take the new Version/Filename/SHA256 from
# dists/noble-pgdg/main/binary-amd64/Packages and update the pins here.
PGDG=https://apt.postgresql.org/pub/repos/apt/pool/main/p
PG_CLIENT_DEB=postgresql-16/postgresql-client-16_16.16-1.pgdg24.04+1_amd64.deb
PG_CLIENT_SHA256=58f55da2cb47892b233c15dd1837b3153ab29f448f5634829d08ed1834c1d805
PG_LIBPQ_DEB=postgresql-19/libpq5_19.0-2.pgdg24.04+1_amd64.deb
PG_LIBPQ_SHA256=d1fce6ced54ff6ced4f8f4ef04d2f5519007a26286731571cfc195406301f31f
DL=/var/cache/erp-ci
fetch() {  # url sha256 file
  [ -f "$3" ] && echo "$2  $3" | sha256sum -c --quiet - 2>/dev/null && return 0
  curl -fsSL --retry 3 -o "$3.part" "$1"
  echo "$2  $3.part" | sha256sum -c --quiet -
  mv "$3.part" "$3"
}

umask 022
install -d -o root -g root -m 755 "$CI_ROOT" "$CI_ROOT"/{hooks,etc,tools,bin,proxy,w,tmp} "$DL"

# --- gate inputs, hooks, proxy --------------------------------------------------------------------------------------------
echo "$REPO" > "$CI_ROOT/etc/repository"
tr ',' '\n' <<<"$ACTORS" | tr -d ' ' | sed '/^$/d' > "$CI_ROOT/etc/allowed-actors"
tr ',' '\n' <<<"$ACTOR_IDS" | tr -d ' ' | sed '/^$/d' > "$CI_ROOT/etc/allowed-actor-ids"
grep -qvE '^[0-9]+$' "$CI_ROOT/etc/allowed-actor-ids" && { echo "--actor-ids must be numeric" >&2; exit 2; }
echo "$PROXY_PORT" > "$CI_ROOT/etc/proxy-port"
install -o root -g root -m 755 "$SRC/job-started.sh" "$SRC/prune.sh" "$CI_ROOT/hooks/"
install -o root -g root -m 644 "$SRC/check-event.py" "$CI_ROOT/hooks/"
install -o root -g root -m 644 "$SRC/connect-proxy.py" "$CI_ROOT/proxy/"

# --- tool cache (unpacked as root, checked as the CI account) -------------------------------------------------------------
py_dir=$CI_ROOT/tools/Python/$PY_VERSION/x64
if [ ! -f "$py_dir.complete" ]; then
  log "Python $PY_VERSION"
  fetch "https://github.com/astral-sh/python-build-standalone/releases/download/$PY_BUILD/cpython-$PY_VERSION%2B$PY_BUILD-x86_64-unknown-linux-gnu-install_only.tar.gz" "$PY_SHA256" "$DL/cpython-$PY_VERSION.tar.gz"
  rm -rf "$py_dir" && mkdir -p "$py_dir"
  tar -xzf "$DL/cpython-$PY_VERSION.tar.gz" -C "$py_dir" --strip-components=1 --no-same-owner
  ln -sf python3 "$py_dir/bin/python"
  as_ci "$py_dir/bin/python" -c 'import ssl, sqlite3, zoneinfo, ctypes, lzma, bz2'
  touch "$py_dir.complete"
fi
node_dir=$CI_ROOT/tools/node/$NODE_VERSION/x64
if [ ! -f "$node_dir.complete" ]; then
  log "Node $NODE_VERSION"
  fetch "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz" "$NODE_SHA256" "$DL/node-$NODE_VERSION.tar.xz"
  rm -rf "$node_dir" && mkdir -p "$node_dir"
  tar -xJf "$DL/node-$NODE_VERSION.tar.xz" -C "$node_dir" --strip-components=1 --no-same-owner
  as_ci "$node_dir/bin/node" --version >/dev/null
  touch "$node_dir.complete"
fi

# --- shellcheck, PostgreSQL 16 client (idempotency by stamp files: nothing executed as root) --------------------------------
if [ "$(cat "$CI_ROOT/bin/.shellcheck-version" 2>/dev/null)" != "$SHELLCHECK_VERSION" ]; then
  fetch "https://github.com/koalaman/shellcheck/releases/download/v$SHELLCHECK_VERSION/shellcheck-v$SHELLCHECK_VERSION.linux.x86_64.tar.xz" "$SHELLCHECK_SHA256" "$DL/shellcheck.tar.xz"
  tar -xJf "$DL/shellcheck.tar.xz" -C "$CI_ROOT/bin" --strip-components=1 --no-same-owner "shellcheck-v$SHELLCHECK_VERSION/shellcheck"
  as_ci "$CI_ROOT/bin/shellcheck" --version >/dev/null
  echo "$SHELLCHECK_VERSION" > "$CI_ROOT/bin/.shellcheck-version"
fi
pg_stamp="$PG_CLIENT_SHA256 $PG_LIBPQ_SHA256"
if [ "$(cat "$CI_ROOT/pg16/.debs" 2>/dev/null)" != "$pg_stamp" ]; then
  log "PostgreSQL 16 client (pinned PGDG debs)"
  fetch "$PGDG/$PG_CLIENT_DEB" "$PG_CLIENT_SHA256" "$DL/postgresql-client-16.deb"
  fetch "$PGDG/$PG_LIBPQ_DEB" "$PG_LIBPQ_SHA256" "$DL/libpq5.deb"
  rm -rf "$CI_ROOT/pg16.new" && mkdir -p "$CI_ROOT/pg16.new"
  dpkg-deb -x "$DL/postgresql-client-16.deb" "$CI_ROOT/pg16.new"
  dpkg-deb -x "$DL/libpq5.deb" "$CI_ROOT/pg16.new"
  echo "$pg_stamp" > "$CI_ROOT/pg16.new/.debs"
  rm -rf "$CI_ROOT/pg16" && mv "$CI_ROOT/pg16.new" "$CI_ROOT/pg16"
  for name in psql pg_dump pg_dumpall pg_restore pg_isready; do
    printf '#!/bin/sh\nLD_LIBRARY_PATH="%s/pg16/usr/lib/x86_64-linux-gnu" exec "%s/pg16/usr/lib/postgresql/16/bin/%s" "$@"\n' \
      "$CI_ROOT" "$CI_ROOT" "$name" > "$CI_ROOT/bin/$name"
    chmod 755 "$CI_ROOT/bin/$name"
  done
fi
chown -R root:root "$CI_ROOT"/{hooks,etc,tools,bin,proxy,pg16}
chmod -R go-w "$CI_ROOT"/{hooks,etc,tools,bin,proxy,pg16}

# --- work filesystem (ext4 loop image) and job temp (tmpfs), both size-limited ------------------------------------------------
if [ ! -f "$IMAGE" ]; then
  log "work image $IMAGE ($WORK_SIZE)"
  install -d -m 700 "$(dirname "$IMAGE")"
  truncate -s "$WORK_SIZE" "$IMAGE"
  mkfs.ext4 -q -F -m 0 "$IMAGE"
fi
# Replace any earlier line for these two mount points (idempotent upgrade), validate, keep the old file on failure.
cp -p /etc/fstab /etc/fstab.bak-erp-ci
{ awk -v w="$CI_ROOT/w" -v t="$CI_ROOT/tmp" '$2 != w && $2 != t' /etc/fstab.bak-erp-ci
  fstab_work_line "$IMAGE" "$CI_ROOT"
  fstab_tmp_line "$CI_ROOT" "$TMP_SIZE"
} > /etc/fstab.new-erp-ci
fstab_errors() { findmnt --verify --tab-file "$1" 2>&1 | grep -c '\[E\]' || true; }
# Accept the new file when it has no more errors than the current one (a host may carry old, unrelated warnings).
if [ "$(fstab_errors /etc/fstab.new-erp-ci)" -le "$(fstab_errors /etc/fstab.bak-erp-ci)" ]; then
  cat /etc/fstab.new-erp-ci > /etc/fstab
  rm -f /etc/fstab.new-erp-ci
  systemctl daemon-reload
else
  findmnt --verify --tab-file /etc/fstab.new-erp-ci || true
  rm -f /etc/fstab.new-erp-ci
  echo "fstab would not verify — left unchanged (backup /etc/fstab.bak-erp-ci)" >&2
  exit 1
fi
mountpoint -q "$CI_ROOT/w" || mount "$CI_ROOT/w"       # an existing mount is never remounted
mountpoint -q "$CI_ROOT/tmp" || mount "$CI_ROOT/tmp"
: > /etc/tmpfiles.d/erp-ci.conf
for n in $(seq 1 "$RUNNERS"); do
  install -d -o "$CI_USER" -g "$CI_USER" -m 700 "$CI_ROOT/w/$n"
  echo "d $CI_ROOT/tmp/$n 0700 $CI_USER $CI_USER -" >> /etc/tmpfiles.d/erp-ci.conf
done
systemd-tmpfiles --create /etc/tmpfiles.d/erp-ci.conf

# --- systemd user units ------------------------------------------------------------------------------------------------------
# A user unit cannot be ordered after system mounts (RequiresMountsFor= would be ignored) and a false Condition= is not
# retried. So the start itself checks both mounts (ExecStartPre fails) and the unit restarts every 15 s without a start
# limit until they are there — after a reboot the runners come up on their own once the filesystems are mounted.
# job-started.sh refuses a job without them as well.
install -d -m 755 "$(dirname "$DROPIN")"
cat > "$DROPIN" <<EOF
[Unit]
StartLimitIntervalSec=0

[Service]
ExecStartPre=/usr/bin/mountpoint -q $CI_ROOT/w
ExecStartPre=/usr/bin/mountpoint -q $CI_ROOT/tmp
Restart=always
RestartSec=15
Environment=ACTIONS_RUNNER_HOOK_JOB_STARTED=$CI_ROOT/hooks/job-started.sh
Environment=RUNNER_TOOL_CACHE=$CI_ROOT/tools
EOF
cat > /etc/systemd/user/erp-ci-proxy.service <<EOF
[Unit]
Description=Own CI runners: loopback proxy with fast retried connects

[Service]
ExecStart=/usr/bin/python3 -I $CI_ROOT/proxy/connect-proxy.py --listen 127.0.0.1 --port $PROXY_PORT
Restart=always
RestartSec=1

[Install]
WantedBy=default.target
EOF
log "summary"
echo "erp-ci: tree $CI_ROOT (root-owned hooks etc tools bin proxy), repo $(cat "$CI_ROOT/etc/repository"), $(wc -l < "$CI_ROOT/etc/allowed-actors") allowed actors / $(wc -l < "$CI_ROOT/etc/allowed-actor-ids") ids, proxy port $PROXY_PORT"
echo "erp-ci: work $(findmnt -no SOURCE,SIZE,OPTIONS "$CI_ROOT/w" | tr -s ' ') (image $IMAGE, $(du -h "$IMAGE" | cut -f1) used of $WORK_SIZE)"
echo "erp-ci: temp $(findmnt -no FSTYPE,SIZE,OPTIONS "$CI_ROOT/tmp" | tr -s ' '); runner dirs 1..$RUNNERS for $CI_USER"
echo "erp-ci: Python $(as_ci "$py_dir/bin/python" -V 2>&1 | cut -d' ' -f2), Node $(as_ci "$node_dir/bin/node" --version), $(as_ci "$CI_ROOT/bin/pg_dump" --version), shellcheck $SHELLCHECK_VERSION"
echo "erp-ci: fstab verified (backup /etc/fstab.bak-erp-ci); drop-in $DROPIN; unit /etc/systemd/user/erp-ci-proxy.service"
log "done — now, as $CI_USER: prepare-runner.sh --restart (see its header)"
