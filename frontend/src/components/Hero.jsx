const labels = {
  loading: "Preparando…",
  permission: "Permita o microfone",
  listening: "Parar",
  finishing: "Finalizando…",
  error: "Tentar de novo",
};

export function Hero({ state, message, busy, onToggle }) {
  return (
    <section className="hero" data-state={state} aria-label="Gravação de áudio">
      <img
        className="hero-image"
        src={`${import.meta.env.BASE_URL}images/atendente.webp`}
        width="1000"
        height="1000"
        alt="Atendente de balcão falando ao celular, com uma bandeja de hambúrguer, batata e refrigerante à frente."
      />
      <button
        type="button"
        className="record-bubble"
        id="capture-button"
        aria-describedby="capture-status"
        aria-disabled={busy}
        onClick={onToggle}
      >
        <span className="record-icon" aria-hidden="true" />
        {labels[state] ?? "Gravar áudio"}
      </button>
      <p className="capture-status" id="capture-status" role="status">{message}</p>
    </section>
  );
}
