/**
 * AudioWorklet: microphone Float32 (context rate, usually 48 kHz) -> PCM16LE mono 16 kHz,
 * posted to the main thread in 40 ms frames (640 samples = 1280 bytes).
 * Downsampling averages each input window (simple low-pass) before decimation.
 */
const TARGET_RATE = 16000;
const FRAME_SAMPLES = 640;

class Pcm16Recorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET_RATE;
    this.carry = 0; // fractional input position carried across blocks
    this.acc = 0;
    this.accCount = 0;
    this.frame = new Int16Array(FRAME_SAMPLES);
    this.frameLen = 0;
    this.level = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;
    const channel = input[0];
    let peak = 0;
    for (let i = 0; i < channel.length; i++) {
      const s = channel[i];
      if (Math.abs(s) > peak) peak = Math.abs(s);
      this.acc += s;
      this.accCount += 1;
      this.carry += 1;
      if (this.carry >= this.ratio) {
        this.carry -= this.ratio;
        const avg = this.acc / this.accCount;
        this.acc = 0;
        this.accCount = 0;
        const clamped = Math.max(-1, Math.min(1, avg));
        this.frame[this.frameLen++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
        if (this.frameLen === FRAME_SAMPLES) {
          const out = this.frame.slice(0);
          this.port.postMessage({ type: "frame", pcm: out.buffer, level: this.level }, [out.buffer]);
          this.frameLen = 0;
          this.level = 0;
        }
      }
    }
    this.level = Math.max(this.level, peak);
    return true;
  }
}

registerProcessor("pcm16-recorder", Pcm16Recorder);
