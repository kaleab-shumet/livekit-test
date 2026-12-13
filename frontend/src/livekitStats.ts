import type { Room } from 'livekit-client';
import { selectedPath, mediaStats, type Snapshot, type Stat } from './stats';
// Isolated adapter for SDK internals, pinned in package.json. Never substitute
// signaling status for ICE evidence when this interface is unavailable.
type Transport = { getStats(): Promise<RTCStatsReport | undefined> | undefined; getICEConnectionState?(): string; _pc?: RTCPeerConnection };
type Internals = { engine?: { pcManager?: { publisher?: Transport; subscriber?: Transport } } };
export async function collect(room: Room, previous: Map<string, Stat>): Promise<Snapshot> {
  const manager = (room as unknown as Internals).engine?.pcManager;
  if (!manager) return {at:Date.now(), paths:[], media:[], raw:[], warning:'SDK transport statistics unavailable'};
  const result: Snapshot = {at:Date.now(), paths:[], media:[], raw:[]};
  for (const side of ['subscriber','publisher'] as const) {
    const transport = manager[side];
    if (!transport) continue;
    const stats = await transport.getStats();
    if (!stats) continue;
    const report: Stat[] = [];
    stats.forEach(s => report.push({...s}));
    const ice = transport.getICEConnectionState?.() ?? transport._pc?.iceConnectionState ?? 'unknown';
    result.paths.push(selectedPath(report, side, ice));
    result.media.push(...mediaStats(report, previous, side));
    result.raw.push(...report.map(s => ({...s, side})));
  }
  if (!result.paths.length) result.warning = 'No peer connection statistics exposed yet';
  return result;
}
