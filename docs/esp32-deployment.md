# ESP32 production deployment

Manager v0.3.5 fixes a deployment path where Ubuntu detected the CP2102 as
`/dev/ttyUSB0` but Docker started lighting without a serial device. In v0.3.4,
automatic selection only looked under `/dev/serial/by-id`. The lighting process
could pass its software health check and still return HTTP 503 on light commands.

## Detection, mapping and recovery

Manager resolves stable udev aliases first and deduplicates aliases that point
to the same character device. It also discovers bare `ttyUSB*` and `ttyACM*`
nodes. Auto selects a single CP210x adapter when identified in sysfs, or a
single available serial device if there are no CP210x candidates. Select the
ESP32 explicitly by its stable alias when other serial devices are connected.
A `by-path` alias follows the physical USB port. Docker uses the stable alias
as the source when compatible with Docker's device syntax. A colon in an alias
requires the resolved tty node in Compose. Manager tracks the resolved node
and re-renders the mapping after a change. Updates and rollback reuse the saved
selection.

Conventional Docker receives one `rw` device mapping to `/dev/cabek-esp32`.
The lighting process uses the station UID and receives the numeric device group
as a supplementary group, which handles Ubuntu's normal `root:dialout` mode
`0660`. With Rootless Docker, lighting uses its existing namespace UID 0 and
binds the original device node at the same container path. The daemon owner's
effective host permissions apply. Both modes keep the lighting container
unprivileged, with all capabilities dropped.

Install, update, start and rollback refresh the saved Compose mapping before
starting lighting. If passthrough blocks startup, Manager retries lighting
without the mapping and keeps the hardware selection. A running Manager notices
USB node or boot identity changes and refreshes only lighting after the station
is idle. If the station boots with no ESP32 attached, Manager clears the stale
mapping so lighting can start in software-only mode. The station's existing
startup must launch Manager for automatic hotplug recovery.

## Permission and hardware diagnostics

The **ESP32 lighting** row reports a missing or ambiguous device, a pending or
stale mapping, a stopped container, and denied access separately. The Docker
check verifies the device number and the lighting process's read/write access
without opening the port. Use Cabek's lighting controls to confirm the firmware
responds and the LEDs change.

For persistent Rootless Docker permission, run the setup helper as the same
station account that owns the rootless daemon. Run it from the v0.3.5 source
directory, either the checkout at that release or Manager's
`sources/manager/<release-sha>/` under its state directory.

```bash
sudo ./setup-serial-permissions.sh /dev/ttyUSB0
```

Use the actual ESP32 path shown by Manager. The helper writes a udev rule
matching that USB product and physical port. It retains the serial owner and
group, sets mode `0660`, and grants the invoking user read/write access with a
named ACL. If the helper reports that `setfacl` is missing, install the Ubuntu
`acl` package. Reconnect the ESP32 to the same USB port. Rerun the helper after moving the adapter to a different port. For
conventional Docker, check `stat -c '%a %U %G %n' /dev/ttyUSB0` if the
device lacks the expected group access. [udev rule reference](https://www.freedesktop.org/software/systemd/man/257/udev.html)

If the row reports Docker access and `/api/lights/set` still returns 503, check
the lighting container logs for serial errors, close any serial monitor using
the ESP32, and verify the USB connection and firmware response.

## Verification

The Manager suite passed 161 tests, with 10 opt-in station scenarios skipped.
Both Node test files passed.

Docker Compose validated all nine-service configurations with conventional
Docker mapping, Rootless Docker bind configuration, and the ESP32 disconnected.
An isolated conventional Docker project confirmed the exact device mapping in
`docker inspect`, the device group and read/write access inside the container,
and HTTP 503 with lighting still healthy when disconnected. On the same daemon,
the single-node bind passed a real HTTP 200 lighting command to emulated firmware
over a pseudo-terminal. The udev rule passed `udevadm verify`.

A physical CP2102, visible LED output, station reboots, and a real Rootless
Docker daemon still require acceptance on the station.

## Manual Ubuntu station checklist

- [ ] Record the current Compose project and MariaDB container ID. Upgrade
      Manager to v0.3.5 and verify the saved ESP32 selection and MariaDB ID.
- [ ] With the CP2102 connected, verify Manager detects the ESP32 even when
      Ubuntu only exposes `/dev/ttyUSB0`.
- [ ] Run `docker inspect <lighting-container> --format '{{json .HostConfig.Devices}} {{json .Mounts}} {{.HostConfig.Privileged}}'`.
      On conventional Docker, expect the tty device or stable alias mapped to
      `/dev/cabek-esp32` with `rw`. On Rootless Docker, expect the single-node
      bind mount. Both should report `false` for privileged mode.
- [ ] Use Cabek's lighting test to set a solid color and turn it off. Verify
      HTTP 200 and visible output.
- [ ] Unplug the ESP32 and confirm the lighting process stays healthy, the
      ESP32 row reports it disconnected, and commands return HTTP 503.
- [ ] Reconnect the ESP32, including a reconnect that changes the tty number.
      Verify that only lighting is recreated and commands work again.
- [ ] Reboot once with the ESP32 connected and once with it unplugged. Confirm
      the selection survives, hardware status is accurate, and reconnect
      restores control. Repeat on Rootless Docker after applying the udev rule.
