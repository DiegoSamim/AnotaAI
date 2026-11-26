const stateText = {
  pending: "Aguardando",
  active: "Em andamento",
  done: "Concluída",
  error: "Falhou",
  skipped: "Sem ação",
};

export function Timeline({ steps }) {
  return (
    <ol className="timeline" aria-label="Etapas do registro">
      {steps.map((step) => (
        <li
          key={step.label}
          className="timeline-step"
          data-state={step.state}
          aria-current={step.state === "active" ? "step" : undefined}
        >
          <span className="timeline-dot" aria-hidden="true" />
          <span className="timeline-label">{step.label}</span>
          <span className="timeline-state">{step.detail ?? stateText[step.state]}</span>
        </li>
      ))}
    </ol>
  );
}
