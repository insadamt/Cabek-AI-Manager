# Cabek AI Manager changelog

This file records published Manager changes. Version numbers follow the stable GitHub tags.

## v0.3.6

- Provision persistent ESP32 device access during install, update, and service startup using station administrator approval.
- Detect and recover ESP32 reconnections and tty renumbering without rebuilding other services.
- Check a real serial open from the lighting container and show the next action in Manager when access fails.

## v0.3.5

- Detect bare USB serial nodes and persist ESP32 passthrough across deployments.
- Keep production camera connectivity on loopback.
