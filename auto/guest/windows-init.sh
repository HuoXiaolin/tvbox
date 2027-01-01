#!/bin/sh
export PATH=/usr/bin:/bin:/usr/sbin:/sbin LANG=C.UTF-8 HOME=/tmp PYTHONDONTWRITEBYTECODE=1
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs devtmpfs /dev
exec </dev/console >/dev/console 2>&1
trap 'echo VM_EXIT; poweroff -f' EXIT
set -e
echo ALPINE_START
sh /loadmodules
echo NET
ip link set eth0 up
ip addr add 10.0.2.15/24 dev eth0
ip route add default via 10.0.2.2
echo SIGNED_PACKAGES
# The disposable RAM disk needs no repository after shutdown. Keep package signature checks enabled.
apk --no-network --no-cache --repositories-file /dev/null --force-non-repository add /packages/*/x86_64/*.apk >/var/installout || { tail -10 /var/installout; exit 1; }
tail -1 /var/installout
ipt=iptables
if command -v iptables-legacy >/dev/null; then ipt=iptables-legacy; fi
$ipt -P OUTPUT DROP
$ipt -A OUTPUT -d 10.0.2.3 -p udp --dport 53 -j ACCEPT
for net in 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 168.63.129.16/32 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16 198.18.0.0/15 224.0.0.0/3; do
 $ipt -A OUTPUT -d "$net" -j DROP
done
$ipt -A OUTPUT -p tcp --dport 80 -j ACCEPT
$ipt -A OUTPUT -p tcp --dport 443 -j ACCEPT
echo GUARD_READY
chmod 1777 /tmp
su-exec nobody:nobody setpriv --no-new-privs id
node --version
python3 -c "import requests, Crypto.Cipher, lxml,bs4; print('PY_READY')"
date
cd /check
printf 'Begin job queue\n'
mount -t tmpfs -o size=96m,nosuid,nodev,noexec tmpfs /tmp
chmod 1777 /tmp
execute() {
 number="$1"
 name="$2"
 person=$((20000+number))
 dir=/tmp/guest$number
 mkdir -m700 "$dir"
 chown "$person:$person" "$dir"
 (
   export HOME="$dir" TMPDIR="$dir"
   ulimit -f 4096
   ulimit -n 100
   ulimit -u 50 2>/dev/null || true
   timeout -k 3 99 su-exec "$person:$person" setpriv --no-new-privs python3 python_trial.py "/check/$name"
 ) </dev/null >/var/job$number.out 2>/var/job$number.err || true
 echo JOB_DONE_$number
}
num=0
while read -r number name; do
 execute "$number" "$name" &
 num=$((num+1))
 if [ "$num" -ge 4 ]; then wait;num=0;fi
done </check/jobs
wait
echo JOBS_FINISHED
while read -r number name; do
 printf 'TVBOX_JOB_%s=' "$number"
 grep -a '^TVBOX_TRIAL=' /var/job$number.out | tail -n 1 | head -c 150000 | base64 -w 0
 echo
done </check/jobs
echo FINISHED
