/* Hands on what the microphone hears, in pieces: of about a quarter of a second, or as short as asked for. */
registerProcessor('ears', class extends AudioWorkletProcessor {
  constructor(options) { super(); this.size = (options.processorOptions || {}).size || 4096; this.piece = new Float32Array(this.size); this.at = 0; }
  process(inputs) {
    const sound = inputs[0][0];
    if (sound) {
      for (let i = 0; i < sound.length; i++) {
        this.piece[this.at++] = sound[i];
        if (this.at === this.size) { this.port.postMessage(this.piece); this.piece = new Float32Array(this.size); this.at = 0; }
      }
    }
    return true;
  }
});
