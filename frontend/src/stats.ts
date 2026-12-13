export type Stat = Record<string, any>;
export type Snapshot = { at: number; paths: Path[]; media: Stat[]; raw: Stat[]; warning?: string };
export type Path = { side: string; ice: string; verdict: string; local?: Stat; remote?: Stat; rttMs?: number; pair?: Stat };
const candidates = (s?: Stat) => s && ({type:s.candidateType, protocol:s.protocol, address:s.address ?? s.ip ?? 'withheld', port:s.port, tcpType:s.tcpType, relayProtocol:s.relayProtocol});
export function selectedPath(report: Stat[], side: string, ice: string): Path {
  const byId = new Map(report.map(s => [s.id, s]));
  const selectedIds = report.filter(s => s.type === 'transport').map(s => s.selectedCandidatePairId).filter(Boolean);
  // nominated alone is insufficient: several historical pairs may be nominated.
  const pair = selectedIds.map(id => byId.get(id)).find(Boolean) ?? report.find(s => s.type === 'candidate-pair' && s.selected === true);
  const local = pair && byId.get(pair.localCandidateId);
  const remote = pair && byId.get(pair.remoteCandidateId);
  let verdict = pair ? 'Unknown — candidate protocol or type unavailable' : 'Unknown — no selected candidate pair exposed';
  if (pair && pair.state === 'succeeded' && ['connected','completed'].includes(ice)) {
    if (local?.candidateType === 'relay' || remote?.candidateType === 'relay') verdict = 'RELAY — direct connectivity unproven';
    else if (['host','srflx','prflx'].includes(local?.candidateType) && ['host','srflx','prflx'].includes(remote?.candidateType) && local?.protocol === 'udp' && remote?.protocol === 'udp') verdict = 'Direct UDP selected';
    else if (['host','srflx','prflx'].includes(local?.candidateType) && ['host','srflx','prflx'].includes(remote?.candidateType) && (local?.protocol === 'tcp' || remote?.protocol === 'tcp')) verdict = 'TCP fallback selected';
  } else if (pair) verdict = 'Selected pair is not currently connected';
  return {side, ice, verdict, local:candidates(local), remote:candidates(remote), rttMs:typeof pair?.currentRoundTripTime === 'number' ? pair.currentRoundTripTime * 1000 : undefined, pair};
}
export function mediaStats(report: Stat[], previous: Map<string, Stat>, side: string): Stat[] {
  return report.filter(s => ['inbound-rtp','outbound-rtp','remote-inbound-rtp'].includes(s.type) && !s.isRemote).map(s => {
    const key = side + ':' + s.id;
    const before = previous.get(key);
    previous.set(key, s);
    const dt = before ? (s.timestamp - before.timestamp) / 1000 : 0;
    const diff = (field: string) => dt > 0 && typeof s[field] === 'number' && typeof before?.[field] === 'number' ? Math.max(0, s[field] - before[field]) : undefined;
    const bytes = diff(s.type === 'outbound-rtp' ? 'bytesSent' : 'bytesReceived');
    const lost = diff('packetsLost');
    const received = diff('packetsReceived');
    const decoded = diff('framesDecoded');
    return {id:s.id, side, direction:s.type, kind:s.kind ?? s.mediaType,
      kbps:bytes === undefined ? undefined : bytes * 8 / dt / 1000,
      fps:decoded !== undefined ? decoded / dt : s.framesPerSecond,
      packetsLost:s.packetsLost, lossPercent:lost !== undefined && received !== undefined && lost + received > 0 ? 100 * lost / (lost + received) : undefined,
      jitterMs:typeof s.jitter === 'number' ? s.jitter * 1000 : undefined,
      rttMs:typeof s.roundTripTime === 'number' ? s.roundTripTime * 1000 : undefined,
      audioLevel:s.audioLevel};
  });
}

export type ExpectedNetwork = {
  public_ip: string;
  rtc_udp_port: number;
  public_rtc_udp_port: number;
  rtc_tcp_port: number;
  public_rtc_tcp_port: number;
};
export type MediaCheck = { label: string; status: string; verifiedUdp: boolean };
// A configured allocation and a selected UDP pair are insufficient on their own.
// Correlate each media direction with its own PC, endpoint, and live RTP counters.
export function verifyMedia(snapshot: Snapshot | undefined, expected: ExpectedNetwork | undefined, microphone: boolean, live: boolean): MediaCheck[] {
  const checks = [
    {label:'Video reception', kind:'video', direction:'inbound-rtp'},
    ...(microphone ? [
      {label:'Microphone uplink', kind:'audio', direction:'outbound-rtp'},
      {label:'Echo reception', kind:'audio', direction:'inbound-rtp'},
    ] : []),
  ];
  return checks.map(check => {
    const result = (status: string, verifiedUdp=false) => ({label:check.label, status, verifiedUdp});
    if (!live || !snapshot || !expected) return result('Not verified — no live connected sample');
    const flows = snapshot.media.filter(s => s.kind === check.kind && s.direction === check.direction && s.kbps > 0 && (check.kind !== 'video' || s.fps > 0));
    if (!flows.length) return result('Not verified — waiting for media counter increases');
    let status = 'Not verified — selected transport unavailable';
    for (const flow of flows) {
      const path = snapshot.paths.find(p => p.side === flow.side);
      if (!path || !['Direct UDP selected', 'TCP fallback selected'].includes(path.verdict)) {
        status = 'Not verified — no connected direct selected pair for this media';
        continue;
      }
      if (!expected.public_ip) return result('Media flowing — public IP not configured; public endpoint unverified');
      const protocol = path.remote?.protocol;
      const listener = protocol === 'udp' ? expected.rtc_udp_port : expected.rtc_tcp_port;
      const publicPort = protocol === 'udp' ? expected.public_rtc_udp_port : expected.public_rtc_tcp_port;
      if (path.remote?.address !== expected.public_ip || path.remote?.port !== publicPort || path.remote?.port !== listener) {
        status = 'Not verified — selected remote IP/port differs from configured public/listener endpoint';
        continue;
      }
      if (path.verdict === 'Direct UDP selected') return result('Direct UDP verified — expected ICE endpoint and media flowing', true);
      status = 'TCP fallback verified — expected ICE endpoint and media flowing; UDP unproven';
    }
    return result(status);
  });
}
