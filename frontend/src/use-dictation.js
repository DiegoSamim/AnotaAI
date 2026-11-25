import { useEffect, useRef, useState } from "react";
import { createTranscriber } from "./whisper-client.js";

const SAMPLE_RATE = 16000;
const PREVIEW_INTERVAL = SAMPLE_RATE * 2.5;
const MAX_PREVIEW_SAMPLES = SAMPLE_RATE * 25;
const MIN_SPEECH_SAMPLES = SAMPLE_RATE * 0.12;
const MIN_SPEECH_RMS = 0.006;
const speechError = "Não foi possível transcrever o áudio. Tente novamente.";
const noSpeech = "Nenhuma fala reconhecida. Tente falar mais perto do microfone.";

function releaseMicrophone(session) {
  if (session.microphoneReleased) return;
  session.microphoneReleased = true;

  session.processor?.port.close();
  session.stream?.getTracks().forEach((track) => track.stop());
  if (session.audio && session.audio.state !== "closed") {
    void session.audio.close();
  }
}

function audioSnapshot(session) {
  // Uma pausa longa no fim não precisa entrar na janela de inferência.
  const end = Math.min(session.sampleCount, session.lastSpeechEnd + SAMPLE_RATE / 2);
  const audio = new Float32Array(end);
  let offset = 0;
  for (const chunk of session.chunks) {
    if (offset >= end) break;
    const samples = chunk.subarray(0, end - offset);
    audio.set(samples, offset);
    offset += samples.length;
  }
  return audio;
}

function hasVoice(samples) {
  let energy = 0;
  for (const sample of samples) energy += sample * sample;
  return energy >= samples.length * MIN_SPEECH_RMS ** 2;
}

function microphoneError(error) {
  switch (error.name) {
    case "NotAllowedError":
      return "Permita o acesso ao microfone no navegador e tente novamente.";
    case "NotFoundError":
      return "Microfone indisponível. Conecte um microfone e tente novamente.";
    case "NotReadableError":
      return "Não foi possível abrir o microfone. Verifique se ele está disponível.";
    default:
      return speechError;
  }
}

export function useDictation() {
  const supported = Boolean(navigator.mediaDevices?.getUserMedia && window.AudioContext && window.AudioWorkletNode);
  const [status, setStatus] = useState(() => supported
    ? { state: "idle", message: "Microfone desligado" }
    : { state: "unsupported", message: "Abra a página em localhost ou HTTPS em um navegador com acesso ao microfone." });
  const [transcript, setTranscript] = useState("");
  const active = useRef(null);
  const transcriber = useRef(null);

  useEffect(() => () => {
    if (active.current) releaseMicrophone(active.current);
    active.current = null;
    transcriber.current?.dispose();
    transcriber.current = null;
  }, []);

  function endWithError(session, message, error) {
    if (active.current !== session) return;

    active.current = null;
    releaseMicrophone(session);
    if (session.preview) {
      transcriber.current?.dispose();
      transcriber.current = null;
    }
    setStatus({ state: "error", message });
    if (error) console.error(error);
  }

  function maybePreview(session) {
    if (session.stopping || session.preview || session.sampleCount < session.nextPreviewAt ||
        session.sampleCount > MAX_PREVIEW_SAMPLES || session.voiceSamples < MIN_SPEECH_SAMPLES ||
        session.voiceSamples === session.previewVoiceSamples) return;

    session.nextPreviewAt = session.sampleCount + PREVIEW_INTERVAL;
    session.previewVoiceSamples = session.voiceSamples;
    session.preview = transcriber.current.transcribe(audioSnapshot(session)).then((text) => {
      if (active.current === session && text) setTranscript(text);
    }).catch((error) => {
      // A gravação inteira ainda será tentada ao finalizar.
      console.error(error);
    }).finally(() => {
      session.preview = undefined;
    });
  }

  async function finalize(session) {
    releaseMicrophone(session);
    await session.preview;
    if (active.current !== session) return;

    if (session.voiceSamples < MIN_SPEECH_SAMPLES) {
      endWithError(session, noSpeech);
      return;
    }

    try {
      const text = await transcriber.current.transcribe(audioSnapshot(session), true);
      if (active.current !== session) return;
      setTranscript(text);
      if (text) {
        active.current = null;
        setStatus({ state: "complete", message: "Transcrição concluída." });
      } else {
        endWithError(session, noSpeech);
      }
    } catch (error) {
      if (active.current !== session) return;
      transcriber.current?.dispose();
      transcriber.current = null;
      endWithError(session, speechError, error);
    }
  }

  async function start() {
    const session = {
      chunks: [],
      sampleCount: 0,
      voiceSamples: 0,
      lastSpeechEnd: 0,
      previewVoiceSamples: 0,
      nextPreviewAt: PREVIEW_INTERVAL,
    };
    active.current = session;
    let phase = "loading";
    setStatus({ state: phase, message: "Carregando o Whisper em português…" });

    try {
      session.audio = new AudioContext({ sampleRate: SAMPLE_RATE });
      await session.audio.resume();
      if (active.current !== session) return;
      transcriber.current ??= createTranscriber();
      await transcriber.current.prepare();
      if (active.current !== session) return;
      await session.audio.audioWorklet.addModule(`${import.meta.env.BASE_URL}microphone.js`);
      if (active.current !== session) return;

      phase = "permission";
      setStatus({ state: phase, message: "Conectando ao microfone…" });
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
      if (active.current !== session) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }

      session.stream = stream;
      const source = session.audio.createMediaStreamSource(stream);
      const processor = new AudioWorkletNode(session.audio, "microphone", { channelCount: 1 });
      session.processor = processor;

      processor.onprocessorerror = () => endWithError(session, speechError);
      processor.port.onmessage = ({ data }) => {
        if (active.current !== session) return;
        if (data === "stopped") {
          void finalize(session);
          return;
        }

        session.chunks.push(data);
        session.sampleCount += data.length;
        if (hasVoice(data)) {
          session.voiceSamples += data.length;
          session.lastSpeechEnd = session.sampleCount;
        }
        maybePreview(session);
      };
      for (const track of stream.getAudioTracks()) {
        track.addEventListener("ended", () => endWithError(session, "O microfone foi desconectado. Conecte-o novamente para continuar."));
      }

      // O processador envia silêncio à saída enquanto entrega as amostras ao worker.
      source.connect(processor).connect(session.audio.destination);
      setTranscript("");
      setStatus({ state: "listening", message: "Ouvindo…" });
    } catch (error) {
      if (active.current !== session) return;
      if (phase === "loading") {
        transcriber.current?.dispose();
        transcriber.current = null;
        endWithError(session, "Não foi possível carregar o Whisper. Execute npm run prepare:model e recarregue.", error);
      } else {
        endWithError(session, microphoneError(error), error);
      }
    }
  }

  function toggle() {
    const session = active.current;
    if (session?.processor && !session.stopping) {
      session.stopping = true;
      setStatus({ state: "finishing", message: "Concluindo a transcrição…" });
      session.processor.port.postMessage("stop");
    } else if (supported && !session) {
      void start();
    }
  }

  return { ...status, transcript, toggle };
}
