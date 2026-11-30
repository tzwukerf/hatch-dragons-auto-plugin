#!/usr/bin/env bash
# emulator.sh - stand up a rooted Android emulator (in WSL, via KVM) for Frida save-crypto RE.
#
# Everything runs natively in WSL: the Linux emulator (installed by sdkmanager), WSL adb, and
# avdmanager via WSL's Java. One subcommand per step:
#
#   ./emulator.sh create      # make the 'dragons' AVD (API 34 google_apis x86_64, rootable)
#   ./emulator.sh boot        # launch the emulator (needs /dev/kvm access; runs in foreground)
#   ./emulator.sh root        # adb root + push & start frida-server
#   ./emulator.sh install     # install the pulled game APKs (apk/*.apk)
#   ./emulator.sh hook        # spawn the game under the il2cpp_crypto Frida agent
#   ./emulator.sh pull-saves  # copy the emulator's save files to save_dump_emu/
set -euo pipefail

SDK="/mnt/c/Users/pooty/AppData/Local/Android/Sdk"
ADB="adb"
EMU="$SDK/emulator/emulator"
LIB="$SDK/cmdline-tools/latest/lib"
IMAGE="system-images;android-34;google_apis;x86_64"
AVD="dragons"
PKG="com.runawayplay.dragons"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
FRIDA_SERVER="$(ls "$ROOT"/frida/frida-server-*-android-x86_64 2>/dev/null | head -1 || true)"
export ANDROID_SDK_ROOT="$SDK"

avdmanager() {
  java -Dcom.android.sdkmanager.toolsdir="$SDK/cmdline-tools/latest" \
    -classpath "$LIB/avdmanager-classpath.jar" com.android.sdklib.tool.AvdManagerCli "$@"
}
adb_emu() { "$ADB" -s emulator-5554 "$@"; }

case "${1:-}" in
create)
  echo no | avdmanager create avd -n "$AVD" -k "$IMAGE" -d pixel_3a --force
  cfg="$HOME/.android/avd/$AVD.avd/config.ini"
  grep -q "^hw.ramSize" "$cfg" && sed -i 's/^hw.ramSize=.*/hw.ramSize=4096/' "$cfg" || echo "hw.ramSize=4096" >> "$cfg"
  grep -q "^vm.heapSize" "$cfg" && sed -i 's/^vm.heapSize=.*/vm.heapSize=512/' "$cfg" || echo "vm.heapSize=512" >> "$cfg"
  echo "created AVD '$AVD'"
  ;;
boot)
  [ -w /dev/kvm ] || { echo "ERROR: no write access to /dev/kvm. Run:  sudo chmod 666 /dev/kvm"; exit 1; }
  # -no-window for headless; drop it to watch. -writable-system not needed for adb root on google_apis.
  exec "$EMU" -avd "$AVD" -no-snapshot -no-boot-anim -gpu swiftshader_indirect \
    -netdelay none -netspeed full "${2:-}"
  ;;
wait)
  "$ADB" wait-for-device
  until [ "$(adb_emu shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; do sleep 2; done
  echo "boot complete: Android $(adb_emu shell getprop ro.build.version.release | tr -d '\r')"
  ;;
root)
  adb_emu root; sleep 2; "$ADB" wait-for-device
  [ -n "$FRIDA_SERVER" ] || { echo "no frida-server in $ROOT/frida/"; exit 1; }
  adb_emu push "$FRIDA_SERVER" /data/local/tmp/frida-server
  adb_emu shell chmod 755 /data/local/tmp/frida-server
  adb_emu shell "pkill -f frida-server 2>/dev/null; nohup /data/local/tmp/frida-server >/dev/null 2>&1 &"
  sleep 1; echo "frida-server: $(adb_emu shell 'ps -A | grep frida-server' | tr -d '\r')"
  ;;
install)
  apks=("$ROOT"/apk/*.apk)
  [ -e "${apks[0]}" ] || { echo "no apks in $ROOT/apk/"; exit 1; }
  adb_emu install-multiple "${apks[@]}" && echo "installed $PKG"
  ;;
hook)
  "$ROOT/.venv/bin/frida" -U -f "$PKG" -l "$HERE/frida/il2cpp_crypto.js"
  ;;
pull-saves)
  mkdir -p "$ROOT/save_dump_emu"
  adb_emu shell "ls /sdcard/Android/data/$PKG/files/*.json /sdcard/Android/data/$PKG/files/*.save 2>/dev/null" | tr -d '\r' | while read -r f; do
    [ -n "$f" ] && adb_emu pull "$f" "$ROOT/save_dump_emu/" | tail -1
  done
  ;;
*)
  grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
