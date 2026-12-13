import { useEffect, useRef, useState } from 'react';
import { Room, RoomEvent, Track } from 'livekit-client';
import { collect } from './livekitStats';
import type { Snapshot, Stat } from './stats';

type Network = { public_ip:string; public_signal_port:number; signaling_url:string; warnings:string[] };
type Created = { session_id:string; token:string; network:Network };
type Diagnostics = { status:string; error:string|null; model_loading_ms:number|null;
  time_to_first_generated_frame_ms:number|null; server_ttft_ms:number|null;
  generation_fps:number|null; delivered_fps:number|null; generated_frames:number; delivered_frames:number;
  video_buffer_seconds:number; audio_buffer_seconds:number; av_drift_ms:number|null; stall_seconds:number };
const measured = (value:number|null|undefined, unit='') => value == null ? 'Unavailable' : `${value.toFixed(2)}${unit}`;

export function AvatarStudio() {
  const [credential, setCredential] = useState('');
  const [engine, setEngine] = useState('mock');
  const [portrait, setPortrait] = useState<File>();
  const [audio, setAudio] = useState<File>();
  const [preview, setPreview] = useState('');
  const [signal, setSignal] = useState('');
  const [delay, setDelay] = useState(.04);
  const [busy, setBusy] = useState(false);
  const [active, setActive] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('ready');
  const [diagnostics, setDiagnostics] = useState<Diagnostics>();
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [firstDisplayed, setFirstDisplayed] = useState<number>();
  const [warnings, setWarnings] = useState<string[]>([]);
  const media = useRef<HTMLDivElement>(null);
  const room = useRef<Room | undefined>(undefined);
  const session = useRef<{id:string; key:string} | undefined>(undefined);
  const epoch = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    if (!portrait) { setPreview(''); return; }
    const url = URL.createObjectURL(portrait); setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [portrait]);

  async function request(path:string, method='GET', body?:BodyInit, key=credential) {
    const response = await fetch('/api/avatar/sessions' + path, { method, headers:{Authorization:'Bearer ' + key}, body });
    if (!response.ok) throw new Error(`${response.status}: ${await response.text()}`);
    return response.json();
  }
  async function stop() {
    epoch.current++;
    clearTimeout(timer.current);
    const oldRoom = room.current; room.current = undefined;
    const oldSession = session.current; session.current = undefined;
    await oldRoom?.disconnect();
    if (oldSession) await request('/' + oldSession.id, 'DELETE', undefined, oldSession.key).catch(e => setError(String(e)));
    media.current?.replaceChildren();
    setBusy(false); setActive(false); setStatus('stopped');
  }
  useEffect(() => () => { void stop(); }, []);

  async function start() {
    if (!portrait || !audio) return;
    await stop();
    const generation = epoch.current;
    const current = () => generation === epoch.current;
    setBusy(true); setError(''); setStatus('uploading'); setDiagnostics(undefined);
    setSnapshot(undefined); setFirstDisplayed(undefined); setWarnings([]);
    const clicked = performance.now();
    try {
      const form = new FormData();
      form.set('engine', engine); form.set('portrait', portrait); form.set('audio', audio); form.set('mock_delay', String(delay));
      const created:Created = await request('', 'POST', form);
      if (!current()) { await request('/' + created.session_id, 'DELETE'); return; }
      session.current = {id:created.session_id, key:credential};
      setWarnings(created.network.warnings);
      const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const host = created.network.public_ip || location.hostname;
      const url = signal.trim() || created.network.signaling_url || `${scheme}//${host.includes(':') ? '['+host+']' : host}:${created.network.public_signal_port}`;
      if (location.protocol === 'https:' && !url.startsWith('wss://')) throw new Error('HTTPS requires trusted wss:// signaling.');
      const connection = new Room({adaptiveStream:false, dynacast:false});
      room.current = connection;
      connection.on(RoomEvent.TrackSubscribed, track => {
        if (!current()) return;
        const element = track.attach(); element.autoplay = true;
        if (track.kind === Track.Kind.Video) {
          const video = element as HTMLVideoElement;
          video.playsInline = true; video.muted = true;
          if ('requestVideoFrameCallback' in video) video.requestVideoFrameCallback(() => {
            if (current()) setFirstDisplayed(performance.now() - clicked);
          });
        } else element.controls = true;
        media.current?.appendChild(element);
        void element.play().catch(() => { if (current()) setError('Click Enable playback or the audio play control.'); });
      });
      connection.on(RoomEvent.TrackUnsubscribed, track => track.detach().forEach(element => element.remove()));
      connection.on(RoomEvent.Disconnected, () => { if (current()) setStatus('LiveKit disconnected'); });
      setStatus('joining LiveKit');
      await connection.connect(url, created.token, {autoSubscribe:true});
      if (!current()) { await connection.disconnect(); return; }
      await connection.startAudio().catch(() => {});
      await request('/' + created.session_id + '/start', 'POST');
      if (!current()) return;
      setActive(true);
      const previous = new Map<string, Stat>();
      const poll = async () => {
        if (!current()) return;
        try {
          const [health, stats] = await Promise.all([
            request('/' + created.session_id) as Promise<Diagnostics>, collect(connection, previous)
          ]);
          if (!current()) return;
          setDiagnostics(health); setStatus(health.status); setSnapshot(stats);
          if (health.error) setError(health.error);
          if (['completed','failed','cancelled'].includes(health.status)) return;
        } catch (e) { if (current()) setError(String(e)); }
        if (current()) timer.current = setTimeout(poll, 500);
      };
      void poll();
    } catch (e) {
      if (current()) { await stop(); setStatus('failed'); setError(String(e)); }
    } finally { if (current()) setBusy(false); }
  }
  const metrics:[string,string][] = [
    ['Model loading (HTTP wall time)', measured(diagnostics?.model_loading_ms, ' ms')],
    ['First generated frame (adapter wall time)', measured(diagnostics?.time_to_first_generated_frame_ms, ' ms')],
    ['First displayed frame (since Start click)', measured(firstDisplayed, ' ms')],
    ['Server first output (excludes model load)', measured(diagnostics?.server_ttft_ms, ' ms')],
    ['Generation receive rate (includes backpressure)', measured(diagnostics?.generation_fps, ' FPS')],
    ['Delivered video', measured(diagnostics?.delivered_fps, ' FPS')],
    ['Video queue', measured(diagnostics?.video_buffer_seconds, ' s')],
    ['Audio queue', measured(diagnostics?.audio_buffer_seconds, ' s')],
    ['Estimated publisher A/V drift', measured(diagnostics?.av_drift_ms, ' ms')],
    ['Generation stalls', measured(diagnostics?.stall_seconds, ' s')]
  ];
  return <main>
    <header><span className="eyebrow">AVATAR PLATFORM / PHASE 1</span><h1>Avatar Studio</h1><p>Upload a portrait and a 16-bit PCM WAV, then stream a mock or FlashHead avatar through LiveKit.</p></header>
    <section className="controls">
      <label>Access credential<input type="password" autoComplete="off" value={credential} disabled={busy || active} onChange={e=>setCredential(e.target.value)}/></label>
      <label>Avatar engine<select value={engine} disabled={busy || active} onChange={e=>setEngine(e.target.value)}><option value="mock">Mock · CPU synthetic pattern</option><option value="flashhead">SoulX-FlashHead · audio.cpp GPU server</option></select></label>
      <label>Reference portrait<input type="file" accept="image/png,image/jpeg,image/bmp" disabled={busy || active} onChange={e=>setPortrait(e.target.files?.[0])}/></label>
      <label>Speech WAV · up to 60 seconds<input type="file" accept=".wav,audio/wav" disabled={busy || active} onChange={e=>setAudio(e.target.files?.[0])}/></label>
      {engine === 'mock' && <label>Mock generation delay per frame (seconds)<input type="number" min="0" max="5" step="0.01" value={delay} disabled={busy || active} onChange={e=>setDelay(Number(e.target.value))}/></label>}
      <label>Signaling URL override (optional)<input value={signal} disabled={busy || active} onChange={e=>setSignal(e.target.value)} placeholder="ws://localhost:7880"/></label>
      <div className="buttons"><button onClick={()=>void start()} disabled={busy || active || !credential || !portrait || !audio}>Start generation</button><button onClick={()=>void stop()} disabled={!busy && !active}>Stop / release session</button><button onClick={()=>void room.current?.startAudio()}>Enable playback</button></div>
      <p>Mock uses the connectivity test pattern. FlashHead uses the portrait. Model-loading time is unavailable when already loaded or loaded implicitly.</p>
    </section>
    {error && <p role="alert" className="warning">{error}</p>}
    {warnings.map(w=><p className="warning" key={w}>{w}</p>)}
    <div className="columns"><section><h2>Portrait</h2>{preview && <img className="portrait" src={preview} alt="Reference portrait"/>}</section><section><h2>Live avatar</h2><p role="status">{status}</p><div className="media" ref={media}/><p>Audio is carried by LiveKit. Browser autoplay may require Enable playback.</p></section></div>
    <section><h2>Performance diagnostics</h2><dl>{metrics.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl><p>Generated: {diagnostics?.generated_frames ?? '—'} · Delivered: {diagnostics?.delivered_frames ?? '—'}. Drift estimates publisher timing; browser lip synchronization requires visual verification.</p></section>
    <section><h2>WebRTC transport</h2>{snapshot?.warning && <p>{snapshot.warning}</p>}{snapshot?.paths.map(path=><article key={path.side}><strong>{path.side}: {path.verdict}</strong><p>ICE {path.ice} · RTT {measured(path.rttMs,' ms')}</p><pre>{JSON.stringify({local:path.local,remote:path.remote}, null, 2)}</pre></article>)}<div className="table"><table><thead><tr><th>Media</th><th>Bitrate</th><th>Decoded FPS</th><th>Loss</th><th>Jitter</th></tr></thead><tbody>{snapshot?.media.map(s=><tr key={s.side+s.id}><td>{s.kind}</td><td>{measured(s.kbps,' kb/s')}</td><td>{measured(s.fps)}</td><td>{measured(s.lossPercent,' %')}</td><td>{measured(s.jitterMs,' ms')}</td></tr>)}</tbody></table></div></section>
  </main>;
}
