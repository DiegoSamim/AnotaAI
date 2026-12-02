import { Timeline } from "./Timeline.jsx";

const dictating = ["loading", "permission", "listening", "finishing"];

function quantity(item) {
  if (item.quantidade == null) return "A definir";
  return `${item.quantidade}${item.unidade ? ` ${item.unidade}` : ""}`;
}

function money(cents) {
  return (cents / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
}

function payment({ status_pagamento, forma_pagamento }) {
  if (status_pagamento === "pago") return forma_pagamento ? `pago (${forma_pagamento})` : "pago";
  return "pagamento pendente";
}

function badge({ state, agent, automation, result }) {
  if (state === "listening") return { text: "Gravando…", tone: "active" };
  if (dictating.includes(state)) return { text: "Preparando…", tone: "active" };
  if (agent === "error" || automation === "error" || state === "error") return { text: "Erro", tone: "error" };
  if (automation === "done") return result.acao === "registrar_pedido" ? { text: "Salvo", tone: "done" } : { text: "Enviado", tone: "done" };
  if (automation === "skipped") return { text: "Precisa de esclarecimento", tone: "warn" };
  if (agent === "active" || automation === "active") return { text: "Processando…", tone: "active" };
  return null;
}

function steps({ state, agent, automation, result }) {
  const transcription = state === "complete" ? "done" : state === "error" ? "error" : dictating.includes(state) ? "active" : "pending";
  const done = result?.acao === "registrar_pedido" ? "Pedido salvo" : result?.acao === "enviar_reposicao" ? "Reposição enviada" : undefined;
  return [
    { label: "Transcrição", state: transcription },
    { label: "Agente", state: agent },
    { label: "Automação", state: automation, detail: automation === "done" ? done : undefined },
  ];
}

export function RecordCard({ state, transcript, flow, onRetry, onRecordAgain }) {
  const { result, error, uncertain } = flow;
  const tag = badge({ state, ...flow });
  const clarifying = flow.automation === "skipped";

  return (
    <section className="record-card" aria-labelledby="record-title">
      <header className="record-header">
        <h2 id="record-title">Último registro</h2>
        {tag && <span className="badge" data-tone={tag.tone}>{tag.text}</span>}
      </header>

      <div className="record-section">
        <h3>Transcrição</h3>
        {transcript ? (
          <p id="transcription-text" className={state === "complete" ? "transcript" : "transcript provisional"}>
            “{transcript}”
          </p>
        ) : (
          <p id="transcription-placeholder" className="placeholder">O pedido ditado aparece aqui.</p>
        )}
      </div>

      {clarifying && (
        <div className="record-section">
          <div className="clarify" role="status">
            <h3>Precisa de esclarecimento</h3>
            <p>{result.pergunta}</p>
            <button type="button" className="text-button" onClick={onRecordAgain}>Gravar de novo</button>
          </div>
        </div>
      )}

      {result && !clarifying && (
        <div className="record-section" aria-live="polite">
          <h3>{result.acao === "registrar_pedido" ? "Itens do pedido" : "Itens da reposição"}</h3>
          <ul className="items">
            {result.linhas?.length > 0
              ? result.linhas.map((linha) => (
                  <li key={linha.id_produto}>
                    <span>{linha.quantidade}x {linha.nome}</span>
                    <span className="qty">{money(linha.valor_total_centavos)}</span>
                  </li>
                ))
              : result.itens.map((item, index) => (
                  <li key={index}>
                    <span>{item.nome}{item.variacao ? ` · ${item.variacao}` : ""}</span>
                    <span className="qty">{quantity(item)}</span>
                  </li>
                ))}
          </ul>
          {result.total_centavos != null && (
            <p className="total">Total {money(result.total_centavos)} · {payment(result)}</p>
          )}
          {result.referencia && <p className="reference">Referência {result.referencia}</p>}
        </div>
      )}

      {error && (
        <div className="record-section">
          <div className="problem" role="alert">
            <p>{error}</p>
            {!uncertain && <button type="button" className="text-button" onClick={onRetry}>Tentar novamente</button>}
          </div>
        </div>
      )}

      <Timeline steps={steps({ state, ...flow })} />
    </section>
  );
}
