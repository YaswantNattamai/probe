// AudioWorklet: microphone -> 16 kHz mono PCM16 frames of 40 ms (640 samples).
// 40 ms rather than 20 ms halves the per-frame overhead on the server; load tests showed
// ~2x lower CPU and latency at 100 sessions (docs/PERFORMANCE.md).
// Runs on the audio rendering thread. `sampleRate` is the AudioContext's rate (a global in
// AudioWorkletGlobalScope). If the context already runs at 16 kHz the browser has resampled
// for us; otherwise we resample with linear interpolation.
const TARGET_RATE = 16000
const FRAME = 640

class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.ratio = sampleRate / TARGET_RATE
    this.pos = 0 // fractional read position into `pending`
    this.pending = new Float32Array(0)
    this.out = new Int16Array(FRAME)
    this.outLen = 0
  }

  process(inputs) {
    const input = inputs[0]
    if (!input || input.length === 0) return true
    const channel = input[0] // mono: the first channel is enough for speech

    const merged = new Float32Array(this.pending.length + channel.length)
    merged.set(this.pending)
    merged.set(channel, this.pending.length)

    while (this.pos + 1 < merged.length) {
      const i = Math.floor(this.pos)
      const frac = this.pos - i
      const s = merged[i] * (1 - frac) + merged[i + 1] * frac
      this.out[this.outLen++] = Math.max(-32768, Math.min(32767, Math.round(s * 32767)))
      if (this.outLen === FRAME) {
        const frame = this.out.slice(0)
        this.port.postMessage(frame.buffer, [frame.buffer])
        this.outLen = 0
      }
      this.pos += this.ratio
    }
    const keep = Math.floor(this.pos)
    this.pending = merged.slice(keep)
    this.pos -= keep
    return true
  }
}

registerProcessor('mic-processor', MicProcessor)
