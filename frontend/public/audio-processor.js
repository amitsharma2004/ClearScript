/**
 * AudioWorkletProcessor — ClearScript v1.9.0
 *
 * Runs in the audio rendering thread (zero-gap, no GC pauses).
 *
 *  1. Noise gate — skips chunks whose RMS is below -40 dBFS (linear 0.01).
 *     Filters true silence; passes all real speech.
 *
 *  2. Int16 PCM output — Float32 → Int16 (raw, no µ-law).
 *     Vosk requires full-range Int16 [-32768, 32767] for VAD to trigger.
 *
 * Target: 16 kHz mono (AudioContext must be created with sampleRate: 16000)
 * Chunk:  4096 samples ≈ 256 ms
 */

const CHUNK_SAMPLES  = 4096;   // ~256 ms at 16 kHz
const NOISE_GATE_RMS = 0.01;   // -40 dBFS — only drop true silence

class AudioProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buffer  = new Float32Array(0);
    this._sent    = 0;
    this._dropped = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel || channel.length === 0) return true;

    // Append incoming samples to ring buffer
    const merged = new Float32Array(this._buffer.length + channel.length);
    merged.set(this._buffer);
    merged.set(channel, this._buffer.length);
    this._buffer = merged;

    while (this._buffer.length >= CHUNK_SAMPLES) {
      const chunk = this._buffer.slice(0, CHUNK_SAMPLES);
      this._buffer = this._buffer.slice(CHUNK_SAMPLES);

      // ── Noise gate: skip chunks that are pure silence ──────────────────────
      let sumSq = 0;
      for (let i = 0; i < CHUNK_SAMPLES; i++) sumSq += chunk[i] * chunk[i];
      const rms = Math.sqrt(sumSq / CHUNK_SAMPLES);

      if (rms < NOISE_GATE_RMS) {
        this._dropped++;
        if (this._dropped % 20 === 0) {
          this.port.postMessage({
            type: "gate_stats",
            sent: this._sent,
            dropped: this._dropped,
            rms,
          });
        }
        continue;
      }

      // ── Float32 → Int16 PCM (full range — required for Vosk VAD) ──────────
      const int16 = new Int16Array(CHUNK_SAMPLES);
      for (let i = 0; i < CHUNK_SAMPLES; i++) {
        int16[i] = Math.max(-32768, Math.min(32767, Math.round(chunk[i] * 32767)));
      }

      this._sent++;
      // Zero-copy transfer to main thread
      this.port.postMessage(int16.buffer, [int16.buffer]);
    }

    return true;
  }
}

registerProcessor("audio-processor", AudioProcessor);
