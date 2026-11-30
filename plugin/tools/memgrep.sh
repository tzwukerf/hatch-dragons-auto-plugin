#!/usr/bin/env bash
# memgrep.sh - scan the live game's process memory (root) for assembled platform URLs/headers.
# Finds strings the game built at runtime (full base URL, game segment, auth headers) that are
# only visible after the request is constructed - no TLS interception needed.
A="adb -s emulator-5554"
PKG=com.runawayplay.dragons
PAT="${1:-runawayplay|/api/|Bearer |x-|X-|player_id|get-code|authorization}"
PID=$($A shell pidof $PKG | tr -d '\r')
[ -z "$PID" ] && { echo "game not running"; exit 1; }
echo "PID=$PID  scanning for: $PAT"
# pull maps, iterate readable regions, dd each to host, grep
$A shell su -c "cat /proc/$PID/maps" | tr -d '\r' | awk '$2 ~ /r/ {print $1}' | while read range; do
  start=0x${range%%-*}; end=0x${range##*-}
  s=$((start)); e=$((end)); len=$((e-s))
  # skip huge (>64MB) and device/mapped file regions handled separately; scan anon+heap
  [ $len -le 0 ] && continue
  [ $len -gt 67108864 ] && continue
  $A exec-out su -c "dd if=/proc/$PID/mem bs=4096 iflag=skip_bytes,count_bytes skip=$s count=$len 2>/dev/null" 2>/dev/null > /tmp/memchunk.bin 2>/dev/null
  # ASCII/UTF-8 strings AND UTF-16LE strings (C# System.String is UTF-16)
  { strings -n 6 /tmp/memchunk.bin; strings -n 6 -e l /tmp/memchunk.bin; } 2>/dev/null \
    | grep -aE "$PAT" | sed "s/^/[${range}] /"
done | sort -u
rm -f /tmp/memchunk.bin
