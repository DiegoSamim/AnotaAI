import { createHash } from "node:crypto";
import { createReadStream, createWriteStream } from "node:fs";
import { mkdir, rename, rm, stat } from "node:fs/promises";
import { dirname, join } from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";
import { WHISPER_MODEL, WHISPER_REVISION } from "../src/whisper-model.js";

const directory = fileURLToPath(new URL(`../public/models/${WHISPER_MODEL}/`, import.meta.url));
const source = `https://huggingface.co/${WHISPER_MODEL}/resolve/${WHISPER_REVISION}/`;
const files = [
  ["config.json", 2227],
  ["generation_config.json", 3893],
  ["preprocessor_config.json", 339],
  ["tokenizer.json", 2480466],
  ["tokenizer_config.json", 282683],
  ["onnx/encoder_model_quantized.onnx", 92326160,
    "a43a83f3c5361cd591cfa7c36f14b43cf7cb22f47a415cc14a8d557be800fa92"],
  ["onnx/decoder_model_merged_quantized.onnx", 156750845,
    "ec07c3cbb64172c39791e26ee870a65ac22b458c36722bfe2776b3dbf741e0c9"],
];

async function download([name, size, sha256]) {
  const destination = join(directory, name);
  const existing = await stat(destination).catch((error) => {
    if (error.code !== "ENOENT") throw error;
  });
  if (existing?.size === size) return;

  await mkdir(dirname(destination), { recursive: true });
  const temporary = `${destination}.${process.pid}.part`;
  try {
    const response = await fetch(new URL(`${name}?download=true`, source), {
      signal: AbortSignal.timeout(180_000),
    });
    if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);
    await pipeline(Readable.fromWeb(response.body), createWriteStream(temporary));

    if ((await stat(temporary)).size !== size) throw new Error("arquivo incompleto");
    if (sha256) {
      const hash = createHash("sha256");
      for await (const chunk of createReadStream(temporary)) hash.update(chunk);
      if (hash.digest("hex") !== sha256) throw new Error("integridade do arquivo inválida");
    }
    await rename(temporary, destination);
  } catch (error) {
    throw new Error(`${name}: ${error.message}`, { cause: error });
  } finally {
    await rm(temporary, { force: true });
  }
}

console.log("Preparando o Whisper Small em português. O modelo ocupa cerca de 250 MB.");
const results = await Promise.allSettled(files.map(download));
const failures = results.filter((result) => result.status === "rejected");
if (failures.length) {
  for (const { reason } of failures) console.error(reason.message);
  process.exitCode = 1;
} else {
  console.log("Modelo preparado.");
}
