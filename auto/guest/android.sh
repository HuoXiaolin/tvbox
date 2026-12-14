#!/usr/bin/env bash
# The downloaded Spider is an asset. Only the disposable emulator loads its code.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
cd "$1"
export JAVA_HOME="$JAVA_HOME_21_X64"
sdk="$ANDROID_HOME"
tools=$(find "$sdk/build-tools" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -1)
android=$(find "$sdk/platforms" -name android.jar | sort -V | tail -1)
export PATH="$JAVA_HOME/bin:$tools:$sdk/emulator:$sdk/platform-tools:$sdk/cmdline-tools/latest/bin:$PATH"
export ANDROID_AVD_HOME="$PWD/avd"
mkdir -p deps cls apk avd
python3 -u "$src/deps.py"
# The compile-only SDK omits Decoder$Content. The guest consumes plain JSON
# supplied by the driver, so it never needs the optional config decoder.
zip -qd deps/sdk.jar com/github/catvod/utils/Decoder.class
unzip -p logger.aar classes.jar > deps/logger.jar
javac -proc:none --release 17 -encoding UTF-8 -d cls -cp "$android:deps/*" "$src"/*.java
jar cf probe.jar -C cls .
d8 --min-api 28 --lib "$android" --output apk probe.jar deps/*.jar
aapt package -f -M "$src/AndroidManifest.xml" -I "$android" -A assets -F unsigned.apk
(cd apk && zip -q ../unsigned.apk classes*.dex)
keytool -genkeypair -keystore test.p12 -storepass changeit -keyalg RSA -keysize 2048 \
  -alias test -dname "CN=Ephemeral Test" -validity 1 >/dev/null
zipalign -f 4 unsigned.apk aligned.apk
apksigner sign --ks test.p12 --ks-pass pass:changeit --out probe.apk aligned.apk

image='system-images;android-33;default;x86_64'
sdkmanager --install "$image" > sdk.log || { tail -c 1000 sdk.log; exit 1; }
echo no | avdmanager create avd -f -n trial -k "$image" > avd.log || { tail -c 1000 avd.log; exit 1; }
if ! test -w /dev/kvm; then
    if ! command -v setfacl >/dev/null; then sudo apt-get install -y acl; fi
    sudo setfacl -m "u:$(id -un):rw" /dev/kvm
fi
emulator -avd trial -no-window -no-snapshot -no-boot-anim -no-audio -gpu swiftshader_indirect \
  -cores 2 -memory 2560 -no-metrics >emulator.log 2>&1 &
trap 'adb emu kill >/dev/null 2>&1 || true' EXIT
timeout 100 adb wait-for-device || { tail -20 emulator.log; exit 1; }
for _ in $(seq 1 90); do
    if adb shell getprop sys.boot_completed | grep -q 1; then break; fi
    sleep 2
done
adb shell getprop sys.boot_completed | grep -q 1
adb install -t probe.apk
# Restrict only the test application's UID in this fresh, account-free AOSP guest.
adb root
timeout 30 adb wait-for-device
uid=$(adb shell cmd package list packages -U tvbox.check | tr -d '\r' | awk -F'uid:' '/^package:tvbox.check / {print $2}')
[[ "$uid" =~ ^[0-9]+$ && "$uid" -ge 10000 ]]
adb shell "set -e; iptables -N VODTEST
iptables -I OUTPUT 1 -m owner --uid-owner $uid -j VODTEST
ip6tables -I OUTPUT 1 -m owner --uid-owner $uid -j REJECT"
for net in 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 168.63.129.16/32 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16 198.18.0.0/15 224.0.0.0/3; do
    adb shell iptables -A VODTEST -d "$net" -j REJECT
done
adb shell 'set -e
iptables -A VODTEST -p tcp --dport 443 -j ACCEPT
iptables -A VODTEST -p tcp --dport 80 -j ACCEPT
iptables -A VODTEST -j REJECT'
echo "Android guest ready"
adb shell am start -n tvbox.check/.Probe >/dev/null
for tick in $(seq 1 260); do
    if adb shell run-as tvbox.check ls files/done >/dev/null 2>&1; then break; fi
    if adb shell run-as tvbox.check ls files/error >/dev/null 2>&1; then
        echo "Android adapter initialization failed"
        adb exec-out run-as tvbox.check cat files/error | head -c 80 | tr -cd 'A-Za-z'
        exit 2
    fi
    if (( tick % 10 == 0 )) && ! adb shell pidof tvbox.check >/dev/null; then
        echo "Android test client stopped"
        adb logcat -b crash -d | grep -oE '([a-zA-Z0-9.]+(Exception|Error)|tvbox\.check\.Probe[.a-zA-Z]+)' | tail -12 || true
        exit 2
    fi
    sleep 2
done
adb exec-out run-as tvbox.check cat files/results | head -c 4000000 > guest.json
test -s guest.json
