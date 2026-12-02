#!/bin/bash -p
# Install and apply a device-specific udev ACL. Depends on udev, setfacl, and pkexec.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C
cd /

fail() { printf '%s\n' "$*" >&2; exit 1; }

if (( $# != 6 )); then
    fail 'Use the ESP32 permission action in Cabek AI Manager.'
fi
action=$1
device=$2
vendor=$3
product=$4
usb_path=$5
serial=$6
[[ $action == check || $action == apply ]] || fail 'Invalid ESP32 permission action.'
[[ $device =~ ^/dev/tty(USB|ACM)[0-9]+$ && -c $device && ! -L $device ]] ||
    fail 'The USB serial node changed. Reconnect the ESP32 and retry.'
[[ $vendor =~ ^[0-9a-fA-F]{4}$ && $product =~ ^[0-9a-fA-F]{4}$ &&
   $usb_path =~ ^[a-zA-Z0-9_.:+-]+$ && $serial =~ ^[a-zA-Z0-9_.:+-]*$ ]] ||
    fail 'udev did not report a usable ESP32 USB identity.'

station_uid=$UID
if [[ $action == apply ]]; then
    station_uid=${PKEXEC_UID:-}
    (( EUID == 0 )) && [[ $station_uid =~ ^[1-9][0-9]*$ ]] ||
        fail 'Administrator authorization from the station account is required.'
fi

verify_device() {
    properties=$(udevadm info --query=property --name="$device") ||
        fail 'The ESP32 disconnected. Reconnect it and retry.'
    grep -Fxq "ID_VENDOR_ID=$vendor" <<< "$properties" &&
        grep -Fxq "ID_MODEL_ID=$product" <<< "$properties" &&
        grep -Fxq "ID_PATH=$usb_path" <<< "$properties" &&
        [[ $(sed -n 's/^ID_SERIAL_SHORT=//p' <<< "$properties") == "$serial" ]] ||
        fail 'The USB identity changed. Select the ESP32 and retry.'
    local device_path
    device_path=$(sed -n 's/^DEVPATH=//p' <<< "$properties")
    [[ $device_path == /devices/* && -d /sys$device_path ]] ||
        fail 'The ESP32 sysfs path is unavailable. Reconnect it and retry.'
    sysfs_path=/sys$device_path
}

verify_device
rule_dir=/etc/udev/rules.d
identity=$(printf '%s\n' "$vendor" "$product" "$usb_path" "$serial" | sha256sum)
rule="$rule_dir/99-cabek-esp32-${station_uid}-${identity%% *}.rules"
# An empty serial still matches only devices with that same missing property.
printf -v rule_text 'ACTION=="add|change", SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="%s", ENV{ID_MODEL_ID}=="%s", ENV{ID_PATH}=="%s", ENV{ID_SERIAL_SHORT}=="%s", MODE:="0660", RUN+="/usr/bin/setfacl -m u:%s:rw $devnode"\n' \
    "$vendor" "$product" "$usb_path" "$serial" "$station_uid"

rule_current() {
    [[ -x /usr/bin/setfacl && -x /usr/bin/getfacl && -f $rule && ! -L $rule && $(stat -c '%u:%a' -- "$rule") == '0:644' ]] &&
        cmp -s -- "$rule" <(printf '%s' "$rule_text")
}

acl_current() {
    /usr/bin/getfacl -cpn -- "$device" | grep -qx "user:$station_uid:rw-"
}

if [[ $action == check ]]; then
    if rule_current && acl_current; then printf 'rule-present\n'; else printf 'rule-required\n'; fi
    exit
fi

if [[ ! -x /usr/bin/setfacl || ! -x /usr/bin/getfacl ]]; then
    if [[ ! -x /usr/bin/apt-get ]] || ! ( . /etc/os-release; [[ ${ID:-} == ubuntu ]] ); then
        fail 'The station needs the acl system package. Install it through the system package manager and retry.'
    fi
    export DEBIAN_FRONTEND=noninteractive
    /usr/bin/apt-get update && /usr/bin/apt-get install -y --no-remove --no-upgrade acl ||
        fail 'Could not install the acl package. Check Ubuntu repositories and connectivity, then retry.'
fi

# Hold the lock in a root-owned directory while replacing and reloading the rule.
[[ -d $rule_dir ]] || install -d -m 0755 -- "$rule_dir"
exec 9>"$rule_dir/.cabek-esp32.lock"
flock -w 15 9 || fail 'Another serial permission change is running. Retry in Manager.'
verify_device
if ! rule_current; then
    temporary=$(mktemp "$rule_dir/.cabek-esp32.XXXXXX")
    trap 'rm -f -- "$temporary"' EXIT
    printf '%s' "$rule_text" > "$temporary"
    chmod 0644 -- "$temporary"
    mv -fT -- "$temporary" "$rule"
fi
udevadm control --reload-rules &&
    udevadm trigger --action=change "$sysfs_path" &&
    udevadm settle --timeout=15 ||
    fail 'Could not apply the USB rule. Reconnect the ESP32 and retry in Manager.'
verify_device
acl_current || fail 'udev did not grant the station account serial access. Reconnect the ESP32 and retry.'
printf 'rule-applied\n'
