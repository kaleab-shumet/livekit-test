import { strict as assert } from 'node:assert';
import { test } from 'node:test';
import { selectedPath, mediaStats } from './stats.ts';
const report = (protocol='udp', candidateType='host') => [
  {id:'transport', type:'transport', selectedCandidatePairId:'pair'},
  {id:'old', type:'candidate-pair', state:'succeeded', nominated:true, localCandidateId:'local', remoteCandidateId:'remote'},
  {id:'pair', type:'candidate-pair', state:'succeeded', localCandidateId:'local', remoteCandidateId:'remote', currentRoundTripTime:.04},
  {id:'local', type:'local-candidate', protocol, candidateType:'host', address:'192.0.2.1', port:1234},
  {id:'remote', type:'remote-candidate', protocol, candidateType, address:'203.0.113.1', port:7882},
];
test('selected pair establishes UDP and real RTT', () => {
  const path = selectedPath(report(), 'subscriber', 'connected');
  assert.equal(path.verdict, 'Direct UDP selected');
  assert.equal(path.rttMs, 40);
  assert.equal(path.remote?.port, 7882);
  assert.equal(path.pair?.id, 'pair');
});
test('TCP and relayed UDP never count as direct UDP', () => {
  assert.equal(selectedPath(report('tcp'), 'publisher', 'completed').verdict, 'TCP fallback selected');
  assert.match(selectedPath(report('udp','relay'), 'subscriber', 'connected').verdict, /RELAY/);
});
test('connected signaling, nominated pairs, and stale selected pairs cannot prove UDP', () => {
  assert.match(selectedPath(report().filter(s=>s.id !== 'transport'), 'subscriber', 'connected').verdict, /Unknown/);
  assert.match(selectedPath(report(), 'subscriber', 'disconnected').verdict, /not currently connected/);
});
test('counter deltas produce actual rates and preserve unsupported fields', () => {
  const previous = new Map();
  const base = {id:'video',type:'inbound-rtp',kind:'video',timestamp:1000,bytesReceived:1000,framesDecoded:10,packetsLost:1,packetsReceived:99,jitter:.002};
  assert.equal(mediaStats([base], previous,'subscriber')[0].kbps, undefined);
  const current = mediaStats([{...base,timestamp:2000,bytesReceived:101000,framesDecoded:35,packetsLost:3,packetsReceived:197}],previous,'subscriber')[0];
  assert.equal(current.kbps,800); assert.equal(current.fps,25); assert.equal(current.lossPercent,2); assert.equal(current.jitterMs,2);
  assert.equal(current.rttMs,undefined);
});

test('UDP verification requires media increases on the expected selected endpoint', async () => {
  const { verifyMedia } = await import('./stats.ts');
  const expected = {public_ip:'203.0.113.1', rtc_udp_port:7882, public_rtc_udp_port:7882, rtc_tcp_port:7881, public_rtc_tcp_port:7881};
  const snapshot = {at:Date.now(), paths:[selectedPath(report(), 'subscriber', 'connected')], media:[], raw:[]};
  assert.equal(verifyMedia(snapshot, expected, false, true)[0].verifiedUdp, false);
  const flowing = {...snapshot, media:[{side:'subscriber',kind:'video',direction:'inbound-rtp',kbps:800,fps:25}]};
  assert.equal(verifyMedia(flowing, expected, false, true)[0].verifiedUdp, true);
  assert.equal(verifyMedia(flowing, {...expected,public_ip:'203.0.113.2'}, false, true)[0].verifiedUdp, false);
  assert.equal(verifyMedia(flowing, {...expected,public_rtc_udp_port:30103}, false, true)[0].verifiedUdp, false);
  assert.equal(verifyMedia(flowing, {...expected,rtc_udp_port:30103}, false, true)[0].verifiedUdp, false);
  assert.equal(verifyMedia(flowing, expected, false, false)[0].verifiedUdp, false);
});
test('receiving video via UDP cannot prove microphone UDP or echo flow', async () => {
  const { verifyMedia } = await import('./stats.ts');
  const expected = {public_ip:'203.0.113.1', rtc_udp_port:7882, public_rtc_udp_port:7882, rtc_tcp_port:7882, public_rtc_tcp_port:7882};
  const snapshot = {at:Date.now(), paths:[selectedPath(report(), 'subscriber', 'connected'),selectedPath(report('tcp'), 'publisher', 'connected')], media:[
    {side:'subscriber',kind:'video',direction:'inbound-rtp',kbps:800,fps:25},
    {side:'publisher',kind:'audio',direction:'outbound-rtp',kbps:32},
  ], raw:[]};
  const checks = verifyMedia(snapshot, expected, true, true);
  assert.equal(checks[0].verifiedUdp, true);
  assert.equal(checks[1].verifiedUdp, false);
  assert.match(checks[1].status, /TCP fallback verified/);
  assert.equal(checks[2].verifiedUdp, false);
  snapshot.paths[1] = selectedPath(report(), 'publisher', 'completed');
  snapshot.media.push({side:'subscriber',kind:'audio',direction:'inbound-rtp',kbps:32});
  assert.ok(verifyMedia(snapshot, expected, true, true).every(check => check.verifiedUdp));
});
test('relayed or disconnected pairs with increasing counters never verify direct UDP', async () => {
  const { verifyMedia } = await import('./stats.ts');
  const expected = {public_ip:'203.0.113.1', rtc_udp_port:7882, public_rtc_udp_port:7882, rtc_tcp_port:7881, public_rtc_tcp_port:7881};
  for (const path of [selectedPath(report('udp','relay'), 'subscriber','connected'), selectedPath(report(), 'subscriber','disconnected')]) {
    const snapshot = {at:Date.now(), paths:[path], media:[{side:'subscriber',kind:'video',direction:'inbound-rtp',kbps:800,fps:25}], raw:[]};
    assert.equal(verifyMedia(snapshot, expected, false, true)[0].verifiedUdp, false);
  }
});
test('missing candidate types cannot establish a direct transport', () => {
  const missingType = report().map(stat => stat.type === 'remote-candidate' ? {...stat, candidateType:undefined} : stat);
  assert.match(selectedPath(missingType, 'subscriber', 'connected').verdict, /Unknown/);
});
