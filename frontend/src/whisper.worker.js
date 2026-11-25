import { env, pipeline } from "@huggingface/transformers";
import wasmFactory from "onnxruntime-web/ort-wasm-simd-threaded.asyncify.mjs?url";
import wasmBinary from "onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url";
import { WHISPER_MODEL } from "./whisper-model.js";

env.allowLocalModels = true;
env.allowRemoteModels = false;
env.localModelPath = `${import.meta.env.BASE_URL}models/`;
env.useBrowserCache = false;
env.useWasmCache = false;
env.backends.onnx.wasm.wasmPaths = {
  mjs: new URL(wasmFactory, self.location.origin).href,
  wasm: new URL(wasmBinary, self.location.origin).href,
};
env.backends.onnx.wasm.numThreads = self.crossOriginIsolated
  ? Math.min(self.navigator.hardwareConcurrency || 1, 4)
  : 1;

let model;

self.onmessage = async ({ data }) => {
  try {
    model ??= await pipeline("automatic-speech-recognition", WHISPER_MODEL, {
      device: "wasm",
      dtype: "q8",
    });
    if (!model.processor || !model.tokenizer) {
      throw new Error("Não foi possível carregar o pré-processador ou o tokenizador do Whisper.");
    }

    if (data.type === "prepare") {
      self.postMessage({});
      return;
    }

    const result = await model(data.audio, {
      language: "portuguese",
      task: "transcribe",
      num_beams: data.final ? 3 : 1,
      chunk_length_s: 25,
      stride_length_s: 4,
    });
    self.postMessage({ text: result.text.trim() });
  } catch (error) {
    self.postMessage({ error: error.message || String(error) });
  }
};
