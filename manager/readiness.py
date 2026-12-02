"""Report application runtime separately from real hardware readiness.

Depends on native camera/Shelly GET endpoints and host USB discovery. TCP liveness
never claims that physical lighting was verified; no device commands are sent.
"""
from manager.backend import request_native
from manager.serial_diagnostics import lighting_hardware


def hardware_readiness(config, store=None, runner=None, *, lighting_running=None):
    from manager.network_diagnostics import network_readiness
    checks = [network_readiness(config.nvr_host)]
    try:
        result = request_native(config, '/api/cameras')
        configured = set(config.camera_channels)
        cameras = [camera for camera in result.get('cameras', []) if camera.get('channel') in configured]
        online = sum(bool(camera.get('online')) for camera in cameras)
        if result.get('source') != 'tiandy':
            online = 0
        if result.get('source') == 'demo':
            checks.append({'name':'NVR cameras', 'state':'attention', 'message':'Real NVR images are not measured while prepared demo operation is selected. Network and RTSP checks remain independent.'})
        else:
            failed = sorted(configured - {camera['channel'] for camera in cameras if camera.get('online')})
            detail = ' '.join(f"CH{camera['channel']} {camera['error_code']}." for camera in cameras
                              if not camera.get('online') and camera.get('error_code'))
            guidance = f" Check NVR playback and substreams for {', '.join(f'CH{channel}' for channel in failed)}." if failed else ''
            checks.append({'name': 'NVR cameras', 'state': 'ready' if online == len(configured) and online else 'disconnected',
                           'message': f'{online} of {len(configured)} configured cameras delivering images.{guidance}'
                                      + (' ' + detail if detail else '')})
    except (OSError, ValueError):
        checks.append({'name': 'NVR cameras', 'state': 'disconnected', 'message': 'NVR images are unavailable; verify its network and credentials.'})
    checks.append(lighting_hardware(config, store, running=lighting_running))
    try:
        result = request_native(config, '/api/settings/internal-lights/status')
        connected = isinstance(result.get('output'), bool)
        checks.append({'name': 'Shelly lighting', 'state': 'ready' if connected else 'attention',
                       'message': 'Shelly status available.' if connected else 'Check the Shelly connection in Cabek lighting settings.'})
    except (OSError, ValueError):
        checks.append({'name': 'Shelly lighting', 'state': 'disconnected', 'message': 'Shelly is unreachable; all applications remain installed.'})
    return checks
