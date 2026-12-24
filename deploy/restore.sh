#!/usr/bin/env bash
echo "restore.sh $1" >> "$STUB_LOG"
echo 200 > "$STUB_STATE/oid"; echo 0088_x > "$STUB_STATE/db_rev"; echo up > "$STUB_STATE/site"
exit 0
