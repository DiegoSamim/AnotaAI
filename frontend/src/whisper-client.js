export function createTranscriber() {
  const worker = new Worker(new URL("./whisper.worker.js", import.meta.url), { type: "module" });
  let pending;

  function fail(error) {
    const request = pending;
    pending = undefined;
    request?.reject(error);
  }

  worker.onmessage = ({ data }) => {
    const request = pending;
    pending = undefined;
    if (data.error) {
      request?.reject(new Error(data.error));
    } else {
      request?.resolve(data.text);
    }
  };

  worker.onerror = (event) => fail(new Error(event.message || "O worker de transcrição falhou."));
  worker.onmessageerror = () => fail(new Error("Falha ao ler a resposta do worker de transcrição."));

  function request(message, transfer) {
    if (pending) return Promise.reject(new Error("Já há uma transcrição em andamento."));

    return new Promise((resolve, reject) => {
      pending = { resolve, reject };
      try {
        worker.postMessage(message, transfer);
      } catch (error) {
        fail(error);
      }
    });
  }

  return {
    prepare: () => request({ type: "prepare" }, []),
    transcribe: (audio, final = false) => request({ type: "transcribe", audio, final }, [audio.buffer]),
    dispose() {
      fail(new Error("Worker de transcrição encerrado."));
      worker.terminate();
    },
  };
}
