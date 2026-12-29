/* Hands on what the microphone hears, in pieces of about a tenth of a second. */
registerProcessor('ears', class extends AudioWorkletProcessor {
  constructor() { super(); this.piece = new Float32Array(4096); this.at = 0; }
  process(inputs) {
    const sound = inputs[0][0];
    if (sound) {
      for (let i = 0; i < sound.length; i++) {
        this.piece[this.at++] = sound[i];
        if (this.at === this.piece.length) { this.port.postMessage(this.piece); this.piece = new Float32Array(4096); this.at = 0; }
      }
    }
    return true;
  }
});
