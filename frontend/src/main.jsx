import { createRoot } from "react-dom/client";
import { useDictation } from "./use-dictation.js";
import "./styles.css";

const waveformBars = Array.from({ length: 11 }, (_, index) => index);

function App() {
  const { state, message, transcript, toggle } = useDictation();
  const busy = ["loading", "permission", "finishing", "unsupported"].includes(state);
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
        </section>
      </main>
    </>
  );
}

createRoot(document.getElementById("root")).render(<App />);
