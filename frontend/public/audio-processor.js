/**
 * AudioWorkletProcessor — ClearScript v1.8.0
 *
 * Runs in the audio rendering thread (zero-gap, no GC pauses).
 * Two signal-processing stages before transmission:
 *
 *  1. Noise gate — skips chunks whose RMS is below -20 dBFS (linear 0.1).
 *     Only sounds louder than ~20 dB relative to full scale are sent.
 *
 *  2. µ-law (G.711) encoding — compresses Float32 → Uint8 (8-bit per sample).
 *     Halves WebSocket payload vs raw Int16. Backend decodes back to PCM16
 *     before handing to Vosk.
 *
 * Target: 16 kHz mono (AudioContext must be created with sampleRate: 16000)
 * Chunk:  4096 samples ≈ 256 ms
 */

const CHUNK_SAMPLES   = 4096;   // ~256 ms at 16 kHz
const NOISE_GATE_RMS  = 0.01;   // -40 dBFS — filter true silence, pass all speech
const MU              = 255;    // µ-law compression constant (G.711)
const MULAW_BIAS      = 33;
const MULAW_CLIP      = 32635;

/**
 * Encode a single Float32 sample [-1, 1] to a µ-law byte (G.711 ITU-T).
 */
function floatToMulaw(f32) {
  // Clamp and scale to 16-bit signed integer range
  let s = Math.round(f32 * 32768);
  s = s < -32768 ? -32768 : s > 32767 ? 32767 : s;

  const sign = s < 0 ? 0x80 : 0x00;
  if (s < 0) s = -s;
  if (s > MULAW_CLIP) s = MULAW_CLIP;
  s += MULAW_BIAS;

  // Find exponent (position of highest set bit in bits 14..7)
  let exp = 7;
  let mask = 0x4000;
  while (exp > 0 && !(s & mask)) {
    exp--;
    mask >>= 1;
  }
  const mantissa = (s >> (exp + 1)) & 0x0f;

  // Complement (µ-law uses inverted bits)
  return (~(sign | (exp << 4) | mantissa)) & 0xff;
}

class AudioProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buffer  = new Float32Array(0);
    this._sent    = 0;   // chunks transmitted
    this._dropped = 0;   // chunks dropped by noise gate
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel || channel.length === 0) return true;

    // Append incoming samples to internal ring buffer
    const merged = new Float32Array(this._buffer.length + channel.length);
    merged.set(this._buffer);
    merged.set(channel, this._buffer.length);
    this._buffer = merged;

    // Emit complete chunks
    while (this._buffer.length >= CHUNK_SAMPLES) {
      const chunk = this._buffer.slice(0, CHUNK_SAMPLES);
      this._buffer = this._buffer.slice(CHUNK_SAMPLES);

      // ── Stage 1: Noise gate ────────────────────────────────────────────────
      // Compute RMS of the chunk; skip if below -20 dBFS threshold
      let sumSq = 0;
      for (let i = 0; i < CHUNK_SAMPLES; i++) sumSq += chunk[i] * chunk[i];
      const rms = Math.sqrt(sumSq / CHUNK_SAMPLES);
      if (rms < NOISE_GATE_RMS) {
        this._dropped++;
        // Log every 20 dropped chunks so the console shows gate activity
        if (this._dropped % 20 === 0) {
          this.port.postMessage({ type: "gate_stats", sent: this._sent, dropped: this._dropped, rms });
        }
        continue;
      }

      // ── Stage 2: µ-law encode Float32 → Uint8 ─────────────────────────────
      const mulaw = new Uint8Array(CHUNK_SAMPLES);
      for (let i = 0; i < CHUNK_SAMPLES; i++) {
        mulaw[i] = floatToMulaw(chunk[i]);
      }

      this._sent++;
      // Zero-copy transfer to main thread
      this.port.postMessage(mulaw.buffer, [mulaw.buffer]);
    }

    return true; // Keep processor alive
  }
}

registerProcessor("audio-processor", AudioProcessor);
