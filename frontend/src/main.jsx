import { createRoot } from "react-dom/client";
import { useEffect, useState } from "react";
import { useDictation } from "./use-dictation.js";
import "./styles.css";

const waveformBars = Array.from({ length: 11 }, (_, index) => index);

function App() {
  const { state, message, transcript, toggle } = useDictation();
  const [result, setResult] = useState(null);
  const [interpretation, setInterpretation] = useState("idle");
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const busy = ["loading", "permission", "finishing", "unsupported"].includes(state) || interpretation === "loading";

  useEffect(() => {
    if (state !== "complete" || !transcript) {
      setResult(null);
      setInterpretation("idle");
      setError("");
      setUncertain(false);
      return;
    }

    const controller = new AbortController();
    setResult(null);
    setInterpretation("loading");
    setError("");
    setUncertain(false);
    fetch("/api/comandos", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transcricao: transcript }),
      signal: controller.signal,
    }).then(async (response) => {
      const data = await response.json().catch(() => null);
      if (!response.ok) {
        const detail = data?.detail;
        if (detail && typeof detail === "object" && detail.comando_id) {
          setUncertain(true);
          throw new Error(`${detail.message} Referência: ${detail.comando_id}. Confira o histórico do n8n antes de gravar novamente.`);
        }
        throw new Error(typeof detail === "string" ? detail : "Não foi possível processar o comando.");
      }
      setResult(data);
      setInterpretation("complete");
    }).catch((err) => {
      if (err.name === "AbortError") return;
      setError(err.message === "Failed to fetch" ? "Não foi possível conectar à API. Verifique se ela está em execução." : err.message);
      setInterpretation("error");
    });
    return () => controller.abort();
  }, [state, transcript, attempt]);
  const labels = {
    loading: "Preparando…",
    permission: "Aguardando microfone…",
    listening: "Parar de ouvir",
    finishing: "Finalizando…",
    error: "Tentar novamente",
  };

  return (
    <>
      <header className="site-header">
        <div className="shell site-header-inner">
          <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
          <span className="brand-name">AnotaAI</span>
        </div>
      </header>

      <main className="shell desk">
        <section className="capture panel" id="capture" data-state={state} aria-labelledby="capture-title">
          <div className="capture-intro">
            <h1 id="capture-title">Qual é o<br className="title-break" /> pedido?</h1>
            <p>Dite os itens e as quantidades do pedido.</p>
          </div>
          <div className="waveform" aria-hidden="true">
            {waveformBars.map((bar) => <i key={bar} />)}
          </div>
          <div className="capture-controls">
            <button
              type="button"
              className="capture-button"
              id="capture-button"
              aria-describedby="capture-status"
              aria-disabled={busy}
              onClick={toggle}
            >
              <span className="button-icon" aria-hidden="true" />
              {labels[state] ?? "Começar a falar"}
            </button>
            <p className="capture-status" id="capture-status" role="status">{message}</p>
          </div>
        </section>

        <section className="transcription panel" aria-labelledby="transcription-title">
          <header className="transcription-header">
            <span className="transcription-icon" aria-hidden="true"><i /><i /><i /></span>
            <h2 id="transcription-title">Transcrição</h2>
          </header>
          <div className="transcription-body">
            {transcript ? (
              <p id="transcription-text" className={state === "complete" ? undefined : "provisional"}>
                {transcript}
              </p>
            ) : (
              <p id="transcription-placeholder">O pedido ditado aparece aqui.</p>
            )}
          </div>
          {interpretation === "loading" && <p className="result-status" role="status">Interpretando a transcrição…</p>}
          {interpretation === "error" && <div className="result-status" role="alert"><p>{error}</p>{!uncertain && <button type="button" className="retry-button" onClick={() => setAttempt((value) => value + 1)}>Tentar novamente</button>}</div>}
          {result && <div className="interpreted" aria-live="polite">
            <h3>{result.status === "precisa_esclarecimento" ? "Esclarecimento" : result.acao === "registrar_pedido" ? "Pedido registrado" : "Reposição enviada à caixa de teste"}</h3>
            {result.pergunta ? <p>{result.pergunta} Grave novamente o comando completo.</p> : <ul>{result.itens.map((item, index) => <li key={index}><strong>{item.nome}</strong><span>{item.quantidade == null ? "Quantidade a definir" : `${item.quantidade}${item.unidade ? ` ${item.unidade}` : ""}`}{item.variacao ? ` · ${item.variacao}` : ""}</span></li>)}</ul>}
            {result.referencia && <p>Referência: {result.referencia}</p>}
          </div>}
        </section>
      </main>
    </>
  );
}

createRoot(document.getElementById("root")).render(<App />);
