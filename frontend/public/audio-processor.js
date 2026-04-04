/**
 * AudioWorkletProcessor — ClearScript
 *
 * Runs in the audio rendering thread. Buffers raw Float32 PCM samples
 * and emits Int16 PCM chunks to the main thread every CHUNK_SAMPLES frames.
 *
 * Target: 16kHz mono (AudioContext must be created with sampleRate: 16000)
 * Chunk size: 16000 samples = 1 second of audio
 */

const CHUNK_SAMPLES = 16000; // 1s at 16kHz — tune down to 8000 for 0.5s if needed

class AudioProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buffer = new Float32Array(0);
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel || channel.length === 0) return true;

    // Append incoming samples to internal buffer
    const merged = new Float32Array(this._buffer.length + channel.length);
    merged.set(this._buffer);
    merged.set(channel, this._buffer.length);
    this._buffer = merged;

    // Emit complete chunks
    while (this._buffer.length >= CHUNK_SAMPLES) {
      const float32Chunk = this._buffer.slice(0, CHUNK_SAMPLES);
      this._buffer = this._buffer.slice(CHUNK_SAMPLES);

      // Convert Float32 [-1, 1] → Int16 [-32768, 32767]
      const int16 = new Int16Array(CHUNK_SAMPLES);
      for (let i = 0; i < CHUNK_SAMPLES; i++) {
        int16[i] = Math.max(-32768, Math.min(32767, Math.round(float32Chunk[i] * 32767)));
      }

      // Transfer buffer to main thread (zero-copy)
      this.port.postMessage(int16.buffer, [int16.buffer]);
    }

    return true; // Keep processor alive
  }
}

registerProcessor("audio-processor", AudioProcessor);
