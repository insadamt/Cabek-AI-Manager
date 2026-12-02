"""Report the last real lighting-container serial check without opening the port again.

Depends on current udev discovery and the verification recorded during lifecycle jobs.
"""
from manager.serial_devices import attachment_signature
from manager.serial_hardware import mapped_serial_source, station_serial_port


def lighting_hardware(config, store, *, running=None):
    name = 'ESP32 lighting'
    port, ambiguous = station_serial_port(config, store)
    if ambiguous:
        return {'name': name, 'state': 'attention',
                'message': 'Multiple USB serial devices found. Select the ESP32 by its stable path.'}
    if not port:
        message = ('Reconnect the ESP32 with a USB data cable.' if config.serial_device in ('', 'auto')
                   else 'Reconnect the selected ESP32 or check its path in Settings.')
        return {'name': name, 'state': 'disconnected', 'message': message}
    if store is None:
        return {'name': name, 'state': 'detected', 'message': f'{port.alias} detected on the host.'}
    if running is False:
        return {'name': name, 'state': 'attention', 'message': 'Start services to check ESP32 access.'}

    verification = store.read('serial-verification') or {}
    verdict = verification.get('verdict') if verification.get('signature') == attachment_signature(port) else None
    permission = verification.get('permission') if verdict else None
    service = store.read('compose', {}).get('services', {}).get('lighting', {})
    if verdict == 'mapping-failed':
        return {'name': name, 'state': 'attention', 'action': 'authorize' if permission else 'retry',
                'message': permission or 'Docker could not attach the ESP32. Reconnect it and retry.'}
    if mapped_serial_source(service) != str(port.compose_source) or not verdict:
        return {'name': name, 'state': 'attention', 'action': 'authorize',
                'message': 'ESP32 detected. Waiting for Docker verification.'}
    if verdict == 'accessible':
        if permission:
            return {'name': name, 'state': 'detected', 'action': 'authorize',
                    'message': f'Serial access verified in Docker. {permission}'}
        return {'name': name, 'state': 'detected', 'message': 'Serial access verified in Docker. Test the lights in Cabek.'}
    if verdict == 'denied':
        return {'name': name, 'state': 'attention', 'action': 'authorize',
                'message': permission or 'Docker serial access denied. Select Allow ESP32 access to repair permissions.'}
    errors = {
        'busy': 'The ESP32 is busy. Close any other serial application and retry.',
        'missing': 'The Docker device changed. Reconnect the ESP32 and retry.',
        'container-unavailable': 'Lighting container unavailable. Start services to retry.',
    }
    return {'name': name, 'state': 'attention', 'action': 'retry',
            'message': errors.get(verdict, 'The ESP32 could not be opened. Check its USB connection and retry.')}
