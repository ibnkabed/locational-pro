#!/bin/sh
# Probe: can a PC set and restore an Android device's location with adb alone (no app on the phone)?
# Prints everything and never stops at a failed step; the log is the result.
P1="48.858400,2.294500"
P2="35.658600,139.745400"

say() { echo; echo "=== $* ==="; }
last() { adb shell dumpsys location | grep -i -E "last location|mock|test provider|provider \[|^ +(gps|network|fused) provider" | head -40; }

say "device"
adb shell getprop ro.build.version.release
adb shell getprop ro.build.version.sdk
adb shell id

say "help"
adb shell cmd location providers 2>&1 | head -30
adb shell cmd location 2>&1 | head -40

say "before"
last

say "A: add test providers as shell, no appops change"
for p in gps network fused; do
  adb shell cmd location providers add-test-provider $p --supportsAltitude --supportsSpeed --supportsBearing; echo "add $p rc=$?"
  adb shell cmd location providers set-test-provider-enabled $p true; echo "enable $p rc=$?"
  adb shell cmd location providers set-test-provider-location $p --location $P1 --accuracy 5; echo "set $p rc=$?"
done
sleep 2
last

say "appops"
adb shell appops get com.android.shell android:mock_location
adb shell appops set com.android.shell android:mock_location allow; echo "rc=$?"
adb shell appops get com.android.shell android:mock_location

say "B: again after appops allow"
for p in gps network fused; do
  adb shell cmd location providers add-test-provider $p --supportsAltitude --supportsSpeed --supportsBearing; echo "add $p rc=$?"
  adb shell cmd location providers set-test-provider-enabled $p true; echo "enable $p rc=$?"
  adb shell cmd location providers set-test-provider-location $p --location $P2 --accuracy 5; echo "set $p rc=$?"
done
sleep 2
last

say "C: hold loop on the device, surviving an adb restart"
adb shell "nohup sh -c 'while true; do for p in gps network fused; do cmd location providers set-test-provider-location \$p --location $P1 --accuracy 5; done; sleep 1; done' >/dev/null 2>&1 &"
sleep 5
last
adb kill-server; sleep 2; adb start-server; adb wait-for-device
sleep 6
adb shell "ps -A | grep -c ' sh$'"
adb shell dumpsys location | grep -i -E "last location" | head -8
sleep 4
adb shell dumpsys location | grep -i -E "last location" | head -8

say "D: time of one set call"
time adb shell cmd location providers set-test-provider-location gps --location $P2 --accuracy 5

say "E: restore"
adb shell "pkill -f 'set-test-provider-location'"; echo "pkill rc=$?"
adb shell "ps -A -o PID,ARGS | grep -i 'while true' | grep -v grep"
for p in gps network fused; do
  adb shell cmd location providers remove-test-provider $p; echo "remove $p rc=$?"
done
sleep 8
last

say "full dumpsys head"
adb shell dumpsys location | head -120
exit 0
