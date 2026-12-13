"""Generate private LiveKit YAML and safe networking diagnostics."""
import ipaddress
import json
import os
from pathlib import Path
import secrets

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'

def port(env, name, default):
    value = int(env.get(name) or default)
    if not 1 <= value <= 65535:
        raise ValueError(f'{name}={value}: valid ports are 1..65535')
    return value

def networking(env):
    ip = env.get('PUBLIC_IP') or env.get('PUBLIC_IPADDR') or ''
    if ip:
        ipaddress.ip_address(ip)
    app = port(env, 'APP_PORT', 10200)
    signal = port(env, 'SIGNAL_PORT', 7880)
    warnings = []

    def media_port(protocol, allocation):
        manual = f'RTC_{protocol}_PORT'
        if env.get(manual):
            value = port(env, manual, None)
            source = manual
            if env.get(allocation) and str(value) != env[allocation]:
                warnings.append(f'{manual}={value} overrides identity allocation {allocation}={env[allocation]}. Confirm the manual port is exposed; this does not change the allocation.')
        elif env.get(allocation):
            # 70000/70001 are Vast allocation identifiers, never listener ports.
            # The allocated value is BOTH the internal and external media port.
            value = port(env, allocation, None)
            source = allocation
        else:
            raise ValueError(f'Missing {allocation}: identity {protocol} allocation unavailable. Request the identity allocation or explicitly set {manual} to a verified reachable listener port. Ordinary port mappings are never selected automatically.')
        ordinary = f'VAST_{protocol}_PORT_{value}'
        observed = port(env, ordinary, value)
        public_name = f'PUBLIC_RTC_{protocol}_PORT'
        public = port(env, public_name, observed)
        if env.get(public_name) and public != observed:
            warnings.append(f'{public_name}={public} overrides mapping evidence {ordinary if env.get(ordinary) else source}={observed}. Confirm the actual Vast mapping; this override does not change NAT.')
        if observed != value or public != value:
            warnings.append(f'{protocol} MISMATCH: LiveKit advertises/listens on {value}; observed public port {observed}, expected public port {public}. Use matching internal/external ports; public overrides do not rewrite ICE candidates.')
        return value, public, source

    tcp, tcp_public, tcp_source = media_port('TCP', 'VAST_TCP_PORT_70000')
    udp, udp_public, udp_source = media_port('UDP', 'VAST_UDP_PORT_70001')
    udp_experimental = udp_source == 'VAST_UDP_PORT_70001'
    if udp_experimental:
        warnings.append('UDP identity allocation is EXPERIMENTAL: VAST_UDP_PORT_70001 selected; verify the actual remote ICE IP/port and media flow from an external browser. Allocation alone is not proof of UDP connectivity.')
    if not ip:
        warnings.append('No public IP configured: local interface candidates only. Set PUBLIC_IP or PUBLIC_IPADDR for public connectivity testing.')

    def web_port(explicit, internal, alias):
        mapping = f'VAST_TCP_PORT_{internal}'
        default = env.get(mapping) or env.get(alias) or internal
        return port(env, explicit, default)

    app_public = web_port('PUBLIC_APP_PORT', app, 'VAST_TCP_PORT_10200')
    signal_public = web_port('PUBLIC_SIGNAL_PORT', signal, 'VAST_TCP_PORT_7880')
    return dict(public_ip=ip, app_port=app, public_app_port=app_public,
                signal_port=signal, public_signal_port=signal_public,
                rtc_tcp_port=tcp, public_rtc_tcp_port=tcp_public,
                rtc_udp_port=udp, public_rtc_udp_port=udp_public,
                rtc_tcp_source=tcp_source, rtc_udp_source=udp_source,
                identity_udp_experimental=udp_experimental,
                signaling_url=env.get('PUBLIC_SIGNAL_URL', ''), warnings=warnings,
                turn_enabled=False)

def generate():
    net = networking(os.environ)
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    RUNTIME.chmod(0o700)
    path = RUNTIME / 'credentials.json'
    if path.exists():
        credentials = json.loads(path.read_text())
    else:
        credentials = dict(api_key='test_' + secrets.token_hex(12), api_secret=secrets.token_urlsafe(48), access_credential=secrets.token_urlsafe(24))
    for key, name in [('api_key', 'LIVEKIT_API_KEY'), ('api_secret', 'LIVEKIT_API_SECRET'), ('access_credential', 'TEST_ACCESS_CREDENTIAL')]:
        if os.getenv(name):
            credentials[key] = os.environ[name]
    path.write_text(json.dumps(credentials))
    path.chmod(0o600)
    # JSON is a YAML subset, avoiding an extra configuration dependency.
    config = dict(port=net['signal_port'], bind_addresses=['0.0.0.0'],
                  rtc=dict(tcp_port=net['rtc_tcp_port'], udp_port=net['rtc_udp_port'],
                           use_external_ip=False, enable_loopback_candidate=True),
                  turn=dict(enabled=False), keys={credentials['api_key']: credentials['api_secret']},
                  logging=dict(level='info'))
    if net['public_ip']:
        config['rtc']['node_ip'] = net['public_ip']
        config['rtc']['advertise_internal_ip'] = True
    for name, value in [('livekit.yaml', config), ('network.json', net)]:
        target = RUNTIME / name
        target.write_text(json.dumps(value, indent=2))
        target.chmod(0o600)
    print(json.dumps(net, indent=2))
    print('Test access credential: ' + credentials['access_credential'])
    print('Private credentials persisted in .runtime/credentials.json; delete to rotate.')

if __name__ == '__main__':
    try:
        generate()
    except ValueError as exc:
        raise SystemExit(f'Networking configuration error: {exc}') from exc
