import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from backend import config

IDENTITY = {
    'PUBLIC_IPADDR': '203.0.113.1',
    'VAST_TCP_PORT_70000': '30102',
    'VAST_UDP_PORT_70001': '30103',
}

class NetworkingTest(unittest.TestCase):
    def test_allocated_values_are_actual_listener_and_public_ports(self):
        n = config.networking(IDENTITY)
        for protocol, value in [('tcp', 30102), ('udp', 30103)]:
            self.assertEqual(n[f'rtc_{protocol}_port'], value)
            self.assertEqual(n[f'public_rtc_{protocol}_port'], value)
        self.assertEqual(n['public_ip'], '203.0.113.1')
        self.assertEqual(n['rtc_tcp_source'], 'VAST_TCP_PORT_70000')
        self.assertEqual(n['rtc_udp_source'], 'VAST_UDP_PORT_70001')
        self.assertTrue(n['identity_udp_experimental'])
        self.assertTrue(any('EXPERIMENTAL' in w for w in n['warnings']))
        self.assertFalse(any('MISMATCH' in w for w in n['warnings']))

    def test_identity_ports_take_priority_over_ordinary_mappings(self):
        n = config.networking({**IDENTITY, 'VAST_TCP_PORT_7881':'32000', 'VAST_UDP_PORT_7882':'32001'})
        self.assertEqual(n['rtc_tcp_port'], 30102)
        self.assertEqual(n['rtc_udp_port'], 30103)
        self.assertEqual(n['public_rtc_udp_port'], 30103)

    def test_dynamic_web_and_signaling(self):
        n = config.networking({**IDENTITY, 'VAST_TCP_PORT_10200':'30100', 'VAST_TCP_PORT_7880':'30101'})
        self.assertEqual(n['public_app_port'], 30100)
        self.assertEqual(n['public_signal_port'], 30101)

    def test_missing_identity_never_uses_ordinary_mapping(self):
        cases = [
            ({'VAST_TCP_PORT_7881':'7881','VAST_UDP_PORT_7882':'7882'}, 'VAST_TCP_PORT_70000'),
            ({'VAST_TCP_PORT_70000':'30102','VAST_UDP_PORT_7882':'7882'}, 'VAST_UDP_PORT_70001'),
            ({'VAST_UDP_PORT_70001':'30103'}, 'VAST_TCP_PORT_70000'),
        ]
        for env, missing in cases:
            with self.subTest(missing=missing):
                with self.assertRaisesRegex(ValueError, missing):
                    config.networking(env)

    def test_public_override_alone_does_not_replace_missing_allocation(self):
        with self.assertRaisesRegex(ValueError, 'VAST_TCP_PORT_70000'):
            config.networking({'PUBLIC_RTC_TCP_PORT':'7881','PUBLIC_RTC_UDP_PORT':'7882'})

    def test_manual_overrides_take_priority(self):
        n = config.networking({**IDENTITY, 'PUBLIC_IP':'203.0.113.2', 'RTC_TCP_PORT':'23001', 'RTC_UDP_PORT':'23002', 'VAST_UDP_PORT_23002':'23002', 'PUBLIC_SIGNAL_PORT':'4444'})
        self.assertEqual(n['public_ip'], '203.0.113.2')
        self.assertEqual(n['rtc_tcp_port'], 23001)
        self.assertEqual(n['rtc_udp_port'], 23002)
        self.assertEqual(n['public_rtc_udp_port'], 23002)
        self.assertEqual(n['public_signal_port'], 4444)
        self.assertEqual(n['rtc_udp_source'], 'RTC_UDP_PORT')
        self.assertFalse(n['identity_udp_experimental'])
        self.assertTrue(any('overrides identity allocation' in w for w in n['warnings']))

    def test_manual_ports_allow_local_start_without_vast(self):
        n = config.networking({'RTC_TCP_PORT':'7881', 'RTC_UDP_PORT':'7882'})
        self.assertEqual(n['rtc_tcp_port'], 7881)
        self.assertEqual(n['rtc_udp_port'], 7882)

    def test_manual_udp_can_replace_missing_experimental_allocation(self):
        n = config.networking({'VAST_TCP_PORT_70000':'30102','RTC_UDP_PORT':'24002'})
        self.assertEqual(n['rtc_tcp_port'], 30102)
        self.assertEqual(n['rtc_udp_port'], 24002)
        self.assertFalse(n['identity_udp_experimental'])

    def test_mismatch_and_conflicting_public_override_stay_visible(self):
        n = config.networking({**IDENTITY, 'RTC_UDP_PORT':'7882', 'VAST_UDP_PORT_7882':'31000', 'PUBLIC_RTC_UDP_PORT':'7882'})
        self.assertTrue(any('UDP MISMATCH' in w for w in n['warnings']))
        self.assertTrue(any('overrides mapping evidence VAST_UDP_PORT_7882=31000' in w for w in n['warnings']))

    def test_invalid_allocated_or_manual_ports_are_rejected(self):
        for key in ('RTC_TCP_PORT', 'RTC_UDP_PORT', 'VAST_TCP_PORT_70000', 'VAST_UDP_PORT_70001'):
            for value in ('0','70000','70001','65536','-1','not-a-port'):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    config.networking({**IDENTITY, key:value})

    def test_startup_config_uses_allocations_and_regenerates(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            with patch.object(config, 'RUNTIME', runtime), patch.dict(config.os.environ, IDENTITY, clear=True), patch('builtins.print'):
                config.generate()
                first = json.loads((runtime / 'credentials.json').read_text())
                yaml = json.loads((runtime / 'livekit.yaml').read_text())
                self.assertEqual(yaml['rtc']['tcp_port'], 30102)
                self.assertEqual(yaml['rtc']['udp_port'], 30103)
                self.assertEqual(yaml['rtc']['node_ip'], '203.0.113.1')
                self.assertFalse(yaml['turn']['enabled'])
                self.assertFalse(yaml['rtc']['use_external_ip'])
                self.assertTrue(yaml['rtc']['advertise_internal_ip'])
                self.assertNotIn('port_range_start', yaml['rtc'])
                config.os.environ['VAST_TCP_PORT_70000'] = '30202'
                config.os.environ['VAST_UDP_PORT_70001'] = '30203'
                config.generate()
                second = json.loads((runtime / 'credentials.json').read_text())
                updated = json.loads((runtime / 'livekit.yaml').read_text())
                self.assertEqual(updated['rtc']['tcp_port'], 30202)
                self.assertEqual(updated['rtc']['udp_port'], 30203)
                self.assertEqual(first, second)
                self.assertGreaterEqual(len(first['api_secret']), 32)
                self.assertEqual((runtime / 'credentials.json').stat().st_mode & 0o777, 0o600)

    def test_missing_allocation_cannot_write_partial_config(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            with patch.object(config, 'RUNTIME', runtime), patch.dict(config.os.environ, {}, clear=True):
                with self.assertRaises(ValueError):
                    config.generate()
                self.assertFalse((runtime / 'livekit.yaml').exists())
                self.assertFalse((runtime / 'credentials.json').exists())

if __name__ == '__main__':
    unittest.main()
