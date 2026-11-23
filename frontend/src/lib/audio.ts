// Browser audio for voice mode: microphone capture and interviewer playback.
//
// Capture: getUserMedia (echo cancellation ON, so the interviewer's voice coming out of the
// speakers is removed from the mic) -> AudioWorklet -> 20 ms PCM16 frames at 16 kHz.
//
// Playback: server frames = 24-byte header (see backend/app/ws/protocol.py) + PCM16 at the rate given
// in interviewer.speaking.start. Each frame becomes an AudioBuffer scheduled back to back;
// the first one starts JITTER_S late to absorb network jitter. When the last scheduled
// buffer of a finished utterance ends, `onFinished(utteranceId)` fires so the client can
// send playback.finished. Frames of any other utterance (e.g. a cancelled one) are dropped.

const HEADER_BYTES = 24
const JITTER_S = 0.12

export class MicCapture {
  private ctx: AudioContext | null = null
  private stream: MediaStream | null = null
  private node: AudioWorkletNode | null = null

  async start(onFrame: (pcm: ArrayBuffer) => void): Promise<void> {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    })
    // Ask for 16 kHz so the browser does high-quality resampling; the worklet copes if not.
    try {
      this.ctx = new AudioContext({ sampleRate: 16000 })
    } catch {
      this.ctx = new AudioContext()
    }
    await this.ctx.audioWorklet.addModule('/mic-worklet.js')
    const source = this.ctx.createMediaStreamSource(this.stream)
    this.node = new AudioWorkletNode(this.ctx, 'mic-processor')
    this.node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => onFrame(e.data)
    source.connect(this.node) // not connected to the destination: we don't play the mic back
  }

  stop(): void {
    this.node?.disconnect()
    this.stream?.getTracks().forEach((t) => t.stop())
    void this.ctx?.close()
    this.ctx = this.stream = this.node = null
  }
}

function utteranceIdOf(frame: ArrayBuffer): string {
  const bytes = new Uint8Array(frame, 8, 16)
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

export class AudioPlayer {
  private ctx = new AudioContext()
  private current: string | null = null
  private rate = 22050
  private nextTime = 0
  private sources: AudioBufferSourceNode[] = []
  private ended = false // speaking.end received for the current utterance
  private onFinished: (utteranceId: string) => void

  constructor(onFinished: (utteranceId: string) => void) {
    this.onFinished = onFinished
  }

  /** Must be called from a user gesture once, so the browser allows audio output. */
  async unlock(): Promise<void> {
    if (this.ctx.state === 'suspended') await this.ctx.resume()
  }

  begin(utteranceId: string, sampleRate: number): void {
    this.current = utteranceId
    this.rate = sampleRate
    this.ended = false
    this.nextTime = 0
    this.sources = []
  }

  push(frame: ArrayBuffer): void {
    if (frame.byteLength <= HEADER_BYTES || utteranceIdOf(frame) !== this.current) return
    const pcm = new Int16Array(frame, HEADER_BYTES)
    const buffer = this.ctx.createBuffer(1, pcm.length, this.rate)
    const data = buffer.getChannelData(0)
    for (let i = 0; i < pcm.length; i++) data[i] = pcm[i] / 32768
    const src = this.ctx.createBufferSource()
    src.buffer = buffer
    src.connect(this.ctx.destination)
    const now = this.ctx.currentTime
    if (this.nextTime < now) this.nextTime = now + JITTER_S // first frame, or we fell behind
    src.start(this.nextTime)
    this.nextTime += buffer.duration
    this.sources.push(src)
    src.onended = () => this.maybeFinished(src)
  }

  /** speaking.end: no more audio will come for this utterance. */
  end(utteranceId: string): void {
    if (utteranceId !== this.current) return
    this.ended = true
    if (this.sources.length === 0) this.finish()
  }

  /** Stop and discard the current utterance immediately (barge-in). */
  flush(): void {
    this.sources.forEach((s) => { s.onended = null; try { s.stop() } catch { /* not started */ } })
    this.sources = []
    this.current = null
  }

  close(): void {
    this.flush()
    void this.ctx.close()
  }

  private maybeFinished(src: AudioBufferSourceNode): void {
    this.sources = this.sources.filter((s) => s !== src)
    if (this.ended && this.sources.length === 0) this.finish()
  }

  private finish(): void {
    if (this.current) this.onFinished(this.current)
    this.current = null
  }
}
