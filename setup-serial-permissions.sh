#!/usr/bin/env bash
# Give the rootless Docker owner access to one USB serial device using persistent udev rules.
set -euo pipefail

if (( EUID != 0 )) || [[ ! ${SUDO_UID:-} =~ ^[1-9][0-9]*$ ]]; then
    printf 'Run as the station user: sudo ./setup-serial-permissions.sh /dev/ttyUSB0\n' >&2
    exit 1
fi
if (( $# != 1 )); then
    printf 'Pass the ESP32 device path shown in Manager.\n' >&2
    exit 1
fi
device=$(realpath -e -- "$1")
if [[ ! $device =~ ^/dev/tty(USB|ACM)[0-9]+$ || ! -c $device ]]; then
    printf 'Connect the ESP32 and specify its USB serial device.\n' >&2
    exit 1
fi
if [[ ! -x /usr/bin/setfacl ]]; then
    printf 'Install the Ubuntu acl package (sudo apt-get install acl), then retry.\n' >&2
    exit 1
fi
properties=$(udevadm info --query=property --name="$device")
vendor=$(sed -n 's/^ID_VENDOR_ID=//p' <<< "$properties")
product=$(sed -n 's/^ID_MODEL_ID=//p' <<< "$properties")
usb_path=$(sed -n 's/^ID_PATH=//p' <<< "$properties")
if [[ ! $vendor =~ ^[[:xdigit:]]{4}$ || ! $product =~ ^[[:xdigit:]]{4}$ || ! $usb_path =~ ^[[:alnum:]_.:+-]+$ ]]; then
    printf 'Could not identify the ESP32 USB port through udev. Reconnect it and retry.\n' >&2
    exit 1
fi

# Match this USB port and product. Grant the daemon user access while retaining the distro owner and group.
rule=$(mktemp /etc/udev/rules.d/.cabek-esp32.XXXXXX)
trap 'rm -f -- "$rule"' EXIT
printf 'ACTION=="add|change", SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="%s", ENV{ID_MODEL_ID}=="%s", ENV{ID_PATH}=="%s", MODE:="0660", RUN+="/usr/bin/setfacl -m u:%s:rw $devnode"\n' \
    "$vendor" "$product" "$usb_path" "$SUDO_UID" > "$rule"
chmod 0644 "$rule"
mv -fT -- "$rule" "/etc/udev/rules.d/99-cabek-esp32-${SUDO_UID}.rules"
udevadm control --reload-rules
printf 'Reconnect the ESP32 to the same USB port. Manager will refresh the lighting container.\n'
