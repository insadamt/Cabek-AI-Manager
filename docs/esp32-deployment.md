# ESP32 provisioning and station acceptance

Manager provisions the selected USB serial adapter and verifies that the lighting
process can open it inside Docker. This flow depends on local Linux Docker, udev,
and a desktop polkit agent for initial administrator approval.

## Station workflow

On a desktop session on the station, connect the ESP32 and select **Install
ecosystem**, **Update All**, or **Start services**. Manager requests administrator
approval when it needs to provision or repair the device rule. Approval applies
the rule immediately. On Ubuntu, the authorized helper installs the missing
`acl` package when needed.

When installing with the ESP32 disconnected, connect it later and open
**Connections → ESP32 lighting → Allow ESP32 access**. Use the same action after
dismissing the prompt or upgrading from v0.3.5, which runs its existing deployment
before starting the updated Manager. Enter administrator credentials in the
station's native authorization dialog. If the prompt is unavailable, run Manager
from an active desktop session with a polkit authentication agent and retry.
After a rule is approved, automatic reconnect works without a desktop prompt.

If multiple adapters are detected, select the ESP32 using its stable device path
in Configuration and apply it. **Auto** prefers a single CP210x adapter and can
also select a sole USB serial adapter without a stable alias. A saved tty number
is associated with the original USB identity at deployment so the selection
survives renumbering. Select a stable path if intentionally changing adapters.

## Scope and recovery

The rule matches the USB vendor, product, and physical USB port, plus the USB
serial number when one is available. It retains the distro device owner and
group, sets mode `0660`, and grants a named read/write ACL to the station
account. Manager checks the rule and its effective ACL before requesting
elevation. Existing grants survive a reboot or Manager reinstall. Moving to
a different USB port can require fresh approval. Matching the physical port
limits grants on adapters with missing or duplicate USB serial numbers.

With Rootless Docker, container UID 0 maps to the local daemon owner and Compose
binds only the original node to `/dev/cabek-esp32`. Manager checks that the
selected rootless socket belongs to the station operator. With conventional
Docker, Compose maps that device with `rw` and adds its numeric device group to
the lighting process. Both configurations drop all capabilities.

Manager records the real read/write open from the lighting container, using the
same UID and groups as lighting. The check confirms the expected device number
and queries tty attributes without sending firmware commands. Reconnection
waits for native work to finish and refreshes only lighting. A Docker mapping
failure falls back to software-only lighting and leaves a retry action in
Manager. Permission denial, a busy serial port, and missing or stale devices
each have their own diagnosis. Test the LEDs from Cabek after Manager verifies
serial access.

## Manual station checklist

Run the checklist on an Ubuntu desktop with Rootless Docker, then repeat on a
station using conventional Docker.

- [ ] On a fresh station with the ESP32 connected, install from Manager. Approve
      the desktop prompt and confirm **Serial access verified in Docker** without
      reconnecting. Set a color and turn it off in Cabek. Check the visible LEDs.
- [ ] Upgrade a v0.3.5 station that reports Errno 13. Open the ESP32 card and
      select **Allow ESP32 access**. Dismiss the first prompt and confirm Manager
      explains how to retry while the other applications stay available. Retry
      and approve. Check that the same MariaDB container and existing dossiers
      remain available.
- [ ] Disconnect the ESP32. Verify the card updates while lighting software
      remains healthy. Reconnect to the same USB port, with another USB serial
      device occupying the previous tty number. Confirm only lighting refreshes,
      the right ESP32 opens without a new prompt, and the LEDs respond.
- [ ] Reboot once with the ESP32 connected and once disconnected. Confirm
      connection status follows the device and access recovers on reconnect.
- [ ] Move the ESP32 to another USB port and approve access if requested.
      Attach multiple adapters and verify Manager asks for a selection when
      Auto is ambiguous.
- [ ] Repeat install or update with an already approved adapter. Confirm Manager
      reuses the approved rule and opens the device without another prompt.
