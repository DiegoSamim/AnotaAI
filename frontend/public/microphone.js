class MicrophoneProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Float32Array(2048);
    this.length = 0;
    this.listening = true;

    this.port.onmessage = () => {
      this.listening = false;
      this.flush();
      this.port.postMessage("stopped");
    };
  }

  flush() {
    if (this.length === 0) {
      return;
    }

    const chunk = this.samples.slice(0, this.length);
    this.port.postMessage(chunk, [chunk.buffer]);
    this.length = 0;
  }

  process([channels]) {
    if (!this.listening) {
      return false;
    }

    const input = channels?.[0];
    for (let offset = 0; input && offset < input.length;) {
      const count = Math.min(input.length - offset, this.samples.length - this.length);
      this.samples.set(input.subarray(offset, offset + count), this.length);
      this.length += count;
      offset += count;
      if (this.length === this.samples.length) {
        this.flush();
      }
    }
    return true;
  }
}

registerProcessor("microphone", MicrophoneProcessor);
