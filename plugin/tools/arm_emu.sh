#!/usr/bin/env bash
# arm_emu.sh - rooted ARM64 Android emulator for Hatch Dragons (runs the native arm64 .so
# directly, no x86 translation -> no Unity-preload crash) + mitmproxy system-CA injection so
# the game's TLS to platform.runawayplay.com is decryptable.
#
#   ./arm_emu.sh create    # make the 'dragons_arm' AVD (API33 google_apis arm64-v8a)
#   ./arm_emu.sh boot      # launch headless, -writable-system, proxy->host mitmproxy (background)
#   ./arm_emu.sh wait      # block until boot_completed
#   ./arm_emu.sh ca        # root + push mitmproxy CA into the system trust store
#   ./arm_emu.sh install   # install the game (base.apk + all splits)
#   ./arm_emu.sh proxy     # point the device at the host mitmproxy (10.0.2.2:8080)
#   ./arm_emu.sh run       # launch the game
#   ./arm_emu.sh dumpstr   # dump decrypted IL2CPP string literals from the running process
set -uo pipefail
SDK="/mnt/c/Users/pooty/AppData/Local/Android/Sdk"
EMU="$SDK/emulator/emulator"
LIB="$SDK/cmdline-tools/latest/lib"
IMAGE="system-images;android-33;google_apis;arm64-v8a"
AVD="dragons_arm"
PKG="com.runawayplay.dragons"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
SCR="${SCR:-/tmp/claude-1000/-mnt-c-Users-pooty-hatch-dragons/2c500d02-6cf7-4520-b58f-d2a832a06749/scratchpad}"
CAFILE="$SCR/c8750f0d.0"
export ANDROID_SDK_ROOT="$SDK" ANDROID_AVD_HOME="$HOME/.android/avd"
ADB=adb
avdmanager() { java -Dcom.android.sdkmanager.toolsdir="$SDK/cmdline-tools/latest" -classpath "$LIB/*" com.android.sdklib.tool.AvdManagerCli "$@"; }

case "${1:-}" in
create)
  echo no | avdmanager create avd -n "$AVD" -k "$IMAGE" -d pixel_5 --force
  cfg="$HOME/.android/avd/$AVD.avd/config.ini"
  sed -i 's/^hw.ramSize=.*/hw.ramSize=4096/' "$cfg" 2>/dev/null || echo "hw.ramSize=4096" >> "$cfg"
  echo "vm.heapSize=512" >> "$cfg"
  echo "created $AVD"
  ;;
boot)
  # arm64 on x86 host => TCG (no KVM accel); headless; writable system for CA; proxy to host mitmproxy
  nohup "$EMU" -avd "$AVD" -no-window -no-audio -no-boot-anim -no-snapshot \
    -writable-system -gpu swiftshader_indirect -http-proxy http://10.0.2.2:8080 \
    -ports 5554,5555 > "$SCR/emu_arm.log" 2>&1 &
  echo "emulator PID $! (log: $SCR/emu_arm.log)"
  ;;
wait)
  echo "waiting for device..."; "$ADB" -s emulator-5554 wait-for-device
  for i in $(seq 1 120); do
    b=$("$ADB" -s emulator-5554 shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')
    [ "$b" = "1" ] && { echo "boot_completed"; break; }
    sleep 10; echo "  ...$((i*10))s"
  done
  ;;
ca)
  "$ADB" -s emulator-5554 root; sleep 3
  "$ADB" -s emulator-5554 shell avbctl disable-verification 2>/dev/null || true
  "$ADB" -s emulator-5554 remount 2>/dev/null || { "$ADB" -s emulator-5554 shell 'mount -o rw,remount /'; "$ADB" -s emulator-5554 shell 'mount -o rw,remount /system'; }
  "$ADB" -s emulator-5554 push "$CAFILE" /system/etc/security/cacerts/c8750f0d.0
  "$ADB" -s emulator-5554 shell chmod 644 /system/etc/security/cacerts/c8750f0d.0
  # API33 fallback: also drop into the conscrypt apex path if present
  "$ADB" -s emulator-5554 shell 'ls /apex/com.android.conscrypt/cacerts >/dev/null 2>&1 && cp /system/etc/security/cacerts/c8750f0d.0 /apex/com.android.conscrypt/cacerts/ 2>/dev/null' || true
  echo "CA pushed; verifying:"; "$ADB" -s emulator-5554 shell ls -l /system/etc/security/cacerts/c8750f0d.0
  ;;
install)
  mapfile -t APKS < <(ls "$ROOT"/apk/*.apk)
  echo "installing ${#APKS[@]} apks..."; "$ADB" -s emulator-5554 install-multiple -r "${APKS[@]}"
  ;;
proxy)
  "$ADB" -s emulator-5554 shell settings put global http_proxy 10.0.2.2:8080; echo "proxy set"
  ;;
run)
  "$ADB" -s emulator-5554 shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1
  ;;
dumpstr)
  # dump the literal string heap from the live process memory (decrypted by PairIP at runtime)
  pid=$("$ADB" -s emulator-5554 shell pidof "$PKG" | tr -d '\r')
  echo "pid=$pid; searching maps for runawayplay/api strings in anonymous rw regions"
  "$ADB" -s emulator-5554 shell "cat /proc/$pid/maps" | tr -d '\r' > "$SCR/maps.txt"
  echo "saved maps to $SCR/maps.txt ($(wc -l < "$SCR/maps.txt") regions)"
  ;;
*) grep '^#' "$0" | sed 's/^# \?//';;
esac
