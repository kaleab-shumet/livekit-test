import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Room, RoomEvent, Track } from 'livekit-client';
import { collect } from './livekitStats';
import { verifyMedia, type Snapshot, type Stat } from './stats';
import './style.css';
import { AvatarStudio } from './AvatarStudio';

type Network = { public_ip:string; public_signal_port:number; signaling_url:string; warnings:string[]; rtc_udp_port:number; public_rtc_udp_port:number; rtc_tcp_port:number; public_rtc_tcp_port:number; rtc_tcp_source:string; rtc_udp_source:string; identity_udp_experimental:boolean };
type Session = { session_id:string; token:string; network:Network };
const number = (v:unknown, unit='') => typeof v === 'number' ? `${v.toFixed(2)}${unit}` : 'Unavailable';
function App() {
  const [credential, setCredential] = useState('');
  const [mode, setMode] = useState<'receive'|'microphone'>('receive');
  const [signal, setSignal] = useState('');
  const [state, setState] = useState('disconnected');
  const [error, setError] = useState('');
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [network, setNetwork] = useState<Network>();
  const [server, setServer] = useState<Stat>();
  const [busy, setBusy] = useState(false);
  const roomRef = useRef<Room | undefined>(undefined);
  const sessionRef = useRef<{id:string; credential:string} | undefined>(undefined);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const media = useRef<HTMLDivElement>(null);
  const epoch = useRef(0);
  async function api(path:string, method='GET', body?:object, key=credential) {
    const response = await fetch('/api/' + path, {method, headers:{Authorization:'Bearer ' + key, 'Content-Type':'application/json'}, body:body ? JSON.stringify(body):undefined});
    if (!response.ok) throw new Error(`${response.status}: ${await response.text()}`);
    return response.json();
  }
  async function disconnect() {
    epoch.current++;
    clearTimeout(timer.current);
    const room = roomRef.current;
    roomRef.current = undefined;
    await room?.disconnect();
    const session = sessionRef.current;
    sessionRef.current = undefined;
    if (session) await api('session/' + session.id, 'DELETE', undefined, session.credential).catch(() => {});
    media.current?.replaceChildren();
    setSnapshot(undefined); setServer(undefined); setState('disconnected');
  }
  useEffect(() => () => { void disconnect(); }, []);
  async function connect() {
    setBusy(true); setError('');
    await disconnect();
    const generation = epoch.current;
    const capture: { last?: Snapshot } = {};
    try {
      if (mode === 'microphone' && !window.isSecureContext) throw new Error('Microphone requires trusted HTTPS or localhost. Receive-only works over HTTP.');
      setState('starting server participant');
      const session:Session = await api('token', 'POST', {mode});
      sessionRef.current = {id:session.session_id, credential};
      setNetwork(session.network);
      const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const host = session.network.public_ip || location.hostname;
      const url = signal.trim() || session.network.signaling_url || `${scheme}//${host.includes(':') ? '['+host+']' : host}:${session.network.public_signal_port}`;
      if (location.protocol === 'https:' && !url.startsWith('wss://')) throw new Error('HTTPS pages require a trusted wss:// signaling endpoint.');
      const room = new Room({adaptiveStream:false, dynacast:false});
      roomRef.current = room;
      room.on(RoomEvent.ConnectionStateChanged, value => {
        setState(value);
        if (value !== 'connected') setSnapshot(undefined);
      });
      room.on(RoomEvent.TrackSubscribed, track => {
        const element = track.attach();
        element.autoplay = true;
        if (track.kind === Track.Kind.Video) {
          (element as HTMLVideoElement).playsInline = true;
          element.muted = true;
        } else element.controls = true;
        media.current?.appendChild(element);
        void element.play().catch(() => setError('Playback blocked by browser. Click “Enable playback” or the audio play control.'));
      });
      room.on(RoomEvent.TrackUnsubscribed, track => track.detach().forEach(element => element.remove()));
      const previous = new Map<string, Stat>();
      const poll = async () => {
        if (generation !== epoch.current) return;
        try {
          const stats = await collect(room, previous);
          capture.last = stats;
          if (generation !== epoch.current) return;
          setSnapshot(stats);
          const health = await api('session/' + session.session_id);
          if (generation !== epoch.current) return;
          setServer(health);
          if (health.error) setError('Server participant: ' + health.error);
        } catch (e) {
          if (generation !== epoch.current) return;
          setSnapshot(undefined);
          setError(String(e));
        }
        if (generation === epoch.current) timer.current = setTimeout(poll, 1000);
      };
      void poll();
      await room.connect(url, session.token, {autoSubscribe:true});
      await room.startAudio().catch(() => {});
      if (mode === 'microphone') await room.localParticipant.setMicrophoneEnabled(true, {echoCancellation:true, noiseSuppression:false, autoGainControl:false});
    } catch (e) {
      await disconnect();
      setState('failed');
      if (capture.last) setSnapshot({...capture.last, warning:'Connection attempt ended; showing the last captured sample.'});
      setError(String(e));
    } finally { setBusy(false); }
  }
  function download() {
    const blob = new Blob([JSON.stringify({network, server, snapshot, verification}, null, 2)], {type:'application/json'});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href=url; a.download='livekit-diagnostics.json'; a.click(); URL.revokeObjectURL(url);
  }
  const verification = verifyMedia(snapshot, network, mode === 'microphone', state === 'connected');
  const receiving = snapshot?.media.filter(s => s.direction === 'inbound-rtp') ?? [];
  const videoFlow = receiving.some(s => s.kind === 'video' && s.kbps > 0 && s.fps > 0);
  const audioFlow = receiving.some(s => s.kind === 'audio' && s.kbps > 0);
  return <main>
    <header><span className="eyebrow">VAST.AI / NETWORK LAB</span><h1>LiveKit connectivity test</h1><p>Moving video, microphone echo, and measured WebRTC transport. TURN is disabled.</p></header>
    <section className="controls">
      <label>Test access credential<input type="password" autoComplete="off" value={credential} onChange={e=>setCredential(e.target.value)} disabled={busy || !!roomRef.current}/></label>
      <label>Test mode<select value={mode} onChange={e=>setMode(e.target.value as typeof mode)} disabled={busy || !!roomRef.current}><option value="receive">Receive video · no microphone permission</option><option value="microphone">Video + microphone echo</option></select></label>
      <label>Signaling URL override (optional)<input placeholder="ws://PUBLIC_IP:PUBLIC_SIGNAL_PORT" value={signal} onChange={e=>setSignal(e.target.value)} disabled={busy || !!roomRef.current}/></label>
      <div className="buttons"><button onClick={()=>void connect()} disabled={busy || !!roomRef.current || !credential}>Connect</button><button onClick={()=>void disconnect()} disabled={busy || !roomRef.current}>Disconnect</button><button onClick={()=>void roomRef.current?.startAudio()}>Enable playback</button><button onClick={download} disabled={!snapshot}>Download diagnostics</button></div>
      <p>Microphone: {window.isSecureContext ? 'secure context available' : 'unavailable over public HTTP'}. Use headphones for echo testing.</p>
    </section>
    {error && <p role="alert" className="warning">{error}</p>}
    {network?.warnings.map(w=><p className="warning" key={w}>{w}</p>)}
    {network && <section><h2>Allocated media endpoints</h2><p>Advertised IP: {network.public_ip || 'local interfaces only'}</p><p>TCP {network.rtc_tcp_port} from {network.rtc_tcp_source} · expected public port {network.public_rtc_tcp_port}</p><p>UDP {network.rtc_udp_port} from {network.rtc_udp_source} · expected public port {network.public_rtc_udp_port}{network.identity_udp_experimental ? ' · experimental allocation' : ''}</p><p>Allocation is configuration evidence. Live ICE candidates and RTP counters determine the result.</p>{verification.map(check=><p key={check.label} className={check.verifiedUdp ? 'success' : 'warning'}><strong>{check.label}:</strong> {check.status}</p>)}</section>}
    <div className="columns"><section><h2>Live media</h2><div className="media" ref={media}/><p>Source: 640 × 360 at 25 FPS. Actual delivery depends on the network.</p><p>Video flowing: {videoFlow ? 'yes' : 'unproven'} · Echo audio flowing: {audioFlow ? 'yes' : 'unproven'}</p><label>Microphone received by Python<progress max="1" value={server?.microphone_rms ?? 0}/>{number(server?.microphone_rms)} RMS</label><p>Server received audio frames: {server?.audio_frames ?? '—'} · generated video frames: {server?.video_frames ?? '—'}</p><p>Python participant: {server?.connection ?? 'unknown'}</p></section>
    <section><h2>Connection</h2><p className="status">{state}</p><p>“Connected” alone does not establish UDP connectivity.</p>{snapshot?.warning && <p className="warning">{snapshot.warning}</p>}
      {snapshot?.paths.map(path=><article key={path.side}><h3>{path.side} · ICE {path.ice}</h3><strong className={path.verdict === 'Direct UDP selected' ? 'success' : 'warning'}>{path.verdict}</strong><p>Candidate-pair RTT: {number(path.rttMs,' ms')}</p><p>Local selected candidate</p><pre>{JSON.stringify(path.local ?? 'Unavailable', null, 2)}</pre><p>Remote selected candidate (SFU IP / port)</p><pre>{JSON.stringify(path.remote ?? 'Unavailable', null, 2)}</pre>{path.remote?.port && network && <p>{path.remote.port === (path.remote.protocol === 'udp' ? network.public_rtc_udp_port : network.public_rtc_tcp_port) ? 'Selected remote port matches configured public port.' : 'Selected remote port differs from configured public port; inspect address and Vast mapping.'}</p>}</article>)}
      <p>Sample: {snapshot ? new Date(snapshot.at).toLocaleTimeString() : 'waiting'}. Verify UDP and media flow together; verify both peer connections for bidirectional testing.</p>
    </section></div>
    <section><h2>RTP statistics</h2><div className="table"><table><thead><tr>{['Peer connection / direction','Media','Bitrate','FPS','Loss (interval)','Lost packets (total)','Jitter','RTCP RTT','Incoming level'].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>{snapshot?.media.map(s=><tr key={s.side+s.id}><td>{s.side} / {s.direction}</td><td>{s.kind}</td><td>{number(s.kbps,' kb/s')}</td><td>{number(s.fps)}</td><td>{number(s.lossPercent,' %')}</td><td>{s.packetsLost ?? 'Unavailable'}</td><td>{number(s.jitterMs,' ms')}</td><td>{number(s.rttMs,' ms')}</td><td>{number(s.audioLevel)}</td></tr>)}</tbody></table></div><p>Rates use counter differences per interval. Inbound FPS uses frames decoded. Unsupported fields remain unavailable. RTT measures browser ↔ SFU, not full echo latency.</p></section>
    <details><summary>Raw WebRTC statistics (no token)</summary><pre>{JSON.stringify(snapshot?.raw ?? [], null, 2)}</pre></details>
  </main>;
}
function Workspace() {
  const [page, setPage] = useState(location.hash === '#avatar' ? 'avatar' : 'connectivity');
  return <><nav aria-label="Application mode"><button onClick={()=>{location.hash='connectivity'; setPage('connectivity');}}>Connectivity test</button><button onClick={()=>{location.hash='avatar'; setPage('avatar');}}>Avatar Studio</button></nav>{page === 'avatar' ? <AvatarStudio/> : <App/>}</>;
}
createRoot(document.getElementById('root')!).render(<Workspace/>);
