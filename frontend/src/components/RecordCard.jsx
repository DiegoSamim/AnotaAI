import { Timeline } from "./Timeline.jsx";

const dictating = ["loading", "permission", "listening", "finishing"];

function quantity(item) {
  if (item.quantidade == null) return "A definir";
  return `${item.quantidade}${item.unidade ? ` ${item.unidade}` : ""}`;
}

function money(cents) {
  return (cents / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
}

function payment({ status_pagamento, forma_pagamento, pago }) {
  if (status_pagamento === "pago" || pago) return forma_pagamento ? `pago (${forma_pagamento})` : "pago";
  return "pagamento pendente";
}

function badge({ state, agent, confirmation, automation, result, draft }) {
  if (state === "listening") return { text: "Gravando…", tone: "active" };
  if (dictating.includes(state)) return { text: "Preparando…", tone: "active" };
  if (agent === "error" || automation === "error" || confirmation === "error" || state === "error") return { text: "Erro", tone: "error" };
  if (automation === "done") return result.acao === "enviar_reposicao" ? { text: "Enviado", tone: "done" } : { text: "Salvo", tone: "done" };
  if (draft?.estado === "cancelado") return { text: "Cancelado", tone: "warn" };
  if (confirmation === "active") {
    if (draft?.estado === "aguardando_intencao") return { text: "Pedido ou reposição?", tone: "warn" };
    return draft?.estado === "aguardando_resposta" ? { text: "Preciso de uma ajuda", tone: "warn" } : { text: "Aguardando confirmação", tone: "warn" };
  }
  if (confirmation === "skipped" && result) return { text: "Precisa de esclarecimento", tone: "warn" };
  if (agent === "active" || automation === "active") return { text: "Processando…", tone: "active" };
  return null;
}

function steps({ state, agent, confirmation, automation, result, draft }) {
  const transcription = state === "complete" ? "done" : state === "error" ? "error" : dictating.includes(state) ? "active" : "pending";
  const done = result?.acao === "registrar_pedido" ? "Pedido salvo" : result?.acao === "enviar_reposicao" ? "Reposição enviada" : result?.acao === "registrar_compra" ? "Compra salva" : undefined;
  const waiting = confirmation === "active"
    ? draft?.estado === "aguardando_intencao" ? "Pedido ou reposição?" : draft?.estado === "aguardando_resposta" ? "Esclareça o item" : "Aguardando você"
    : undefined;
  return [
    { label: "Transcrição", state: transcription },
    { label: "Agente", state: agent },
    { label: "Confirmação", state: confirmation, detail: waiting ?? (confirmation === "done" ? "Confirmado" : undefined) },
    { label: "Automação", state: automation, detail: automation === "done" ? done : undefined },
  ];
}

function DraftItems({ draft }) {
  const order = draft.acao === "registrar_pedido";
  return (
    <>
      <ul className="items">
        {draft.itens.map((item, index) => (
          <li key={index}>
            <span>{order ? `${item.quantidade}x ` : ""}{item.nome}</span>
            <span className="qty">{item.valor_total_centavos != null ? money(item.valor_total_centavos) : order ? "?" : quantity(item)}</span>
          </li>
        ))}
      </ul>
      {order && draft.total_centavos != null && <p className="total">Total {money(draft.total_centavos)} · {payment(draft)}</p>}
    </>
  );
}

export function RecordCard({ state, transcript, flow, onRetry, onRecordAgain, onAnswer, onIntent, onConfirm, onCancel }) {
  const { result, draft, error, uncertain, busy } = flow;
  const tag = badge({ state, ...flow });
  const clarifying = flow.confirmation === "skipped" && result?.status === "precisa_esclarecimento";
  const choosingIntent = flow.confirmation === "active" && draft?.estado === "aguardando_intencao";
  const asking = flow.confirmation === "active" && draft?.estado === "aguardando_resposta";
  const confirming = flow.confirmation === "active" && draft?.estado === "aguardando_confirmacao";
  const cancelled = draft?.estado === "cancelado";
  const expired = flow.confirmation === "error" && draft?.estado === "expirado";
  const doubt = asking ? draft.duvidas[0] : null;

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

      {draft && choosingIntent && (
        <div className="record-section" aria-live="polite">
          <h3>Não ficou claro o que é</h3>
          <DraftItems draft={draft} />
          <div className="clarify" role="group" aria-label="Pedido ou reposição">
            <h3>Isso é um pedido ou uma reposição/compra?</h3>
            <div className="options">
              <button type="button" className="option" disabled={busy} onClick={() => onIntent("registrar_pedido")}>
                <span>É um pedido</span>
              </button>
              <button type="button" className="option" disabled={busy} onClick={() => onIntent("enviar_reposicao")}>
                <span>É uma reposição (a comprar)</span>
              </button>
              <button type="button" className="option" disabled={busy} onClick={() => onIntent("registrar_compra")}>
                <span>É uma compra (já comprei)</span>
              </button>
            </div>
          </div>
          <div className="actions">
            <button type="button" className="secondary-action" disabled={busy} onClick={onCancel}>Cancelar</button>
          </div>
        </div>
      )}

      {draft && (asking || confirming) && (
        <div className="record-section" aria-live="polite">
          <h3>{asking ? "Preciso de uma ajuda" : draft.acao === "registrar_pedido" ? "Confira o pedido" : draft.acao === "registrar_compra" ? "Confira a compra" : "Confira a reposição"}</h3>
          {draft.aviso && <p className="notice" role="status">{draft.aviso}</p>}
          <DraftItems draft={draft} />

          {doubt && (
            <div className="clarify" role="group" aria-label="Dúvida sobre um item">
              <h3>{doubt.pergunta}</h3>
              <div className="options">
                {doubt.opcoes.map((option) => (
                  <button key={option.id_produto} type="button" className="option" disabled={busy} onClick={() => onAnswer(doubt.indice, option.id_produto)}>
                    <span>{option.rotulo}</span>
                    {option.valor_centavos != null && <span className="qty">{money(option.valor_centavos)}</span>}
                  </button>
                ))}
              </div>
              <button type="button" className="text-button" disabled={busy} onClick={() => onAnswer(doubt.indice, null)}>Tirar este item</button>
            </div>
          )}

          <div className="actions">
            {confirming && (
              <button type="button" className="primary-action" disabled={busy} onClick={onConfirm}>
                {draft.acao === "registrar_pedido" ? "Confirmar pedido" : draft.acao === "registrar_compra" ? "Confirmar compra" : "Confirmar envio"}
              </button>
            )}
            <button type="button" className="secondary-action" disabled={busy} onClick={onCancel}>Cancelar</button>
          </div>
        </div>
      )}

      {cancelled && (
        <div className="record-section">
          <div className="clarify" role="status">
            <h3>Cancelado</h3>
            <p>Nada foi registrado.</p>
            <button type="button" className="text-button" onClick={onRecordAgain}>Gravar de novo</button>
          </div>
        </div>
      )}

      {result && !clarifying && (
        <div className="record-section" aria-live="polite">
          <h3>{result.acao === "registrar_pedido" ? "Itens do pedido" : result.acao === "registrar_compra" ? "Itens da compra" : "Itens da reposição"}</h3>
          <ul className="items">
            {result.linhas?.length > 0
              ? result.linhas.map((linha, index) => (
                  <li key={`${linha.id_produto ?? "avulso"}-${index}`}>
                    <span>{linha.quantidade}x {linha.nome}{linha.descricao ? ` (${linha.descricao})` : ""}</span>
                    <span className="qty">{linha.valor_total_centavos != null ? money(linha.valor_total_centavos) : "valor a informar"}</span>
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

      {expired && (
        <div className="record-section">
          <button type="button" className="text-button" onClick={onRecordAgain}>Gravar de novo</button>
        </div>
      )}

      {error && (
        <div className="record-section">
          <div className="problem" role="alert">
            <p>{error}</p>
            {flow.agent === "error" && !uncertain && <button type="button" className="text-button" onClick={onRetry}>Tentar novamente</button>}
          </div>
        </div>
      )}

      <Timeline steps={steps({ state, ...flow })} />
    </section>
  );
}
