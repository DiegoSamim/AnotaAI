import { useEffect, useState } from "react";

const idle = { agent: "pending", automation: "pending", result: null, error: "", uncertain: false };

async function post(path, body, signal) {
  const response = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw { detail: data?.detail };
  return data;
}

function messageFor(error) {
  if (error.message === "Failed to fetch") return "Não foi possível conectar à API. Verifique se ela está em execução.";
  const { detail } = error;
  return typeof detail === "string" ? detail : "Não foi possível processar o comando.";
}

export function useOrderFlow(state, transcript) {
  const [flow, setFlow] = useState(idle);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (state !== "complete" || !transcript) {
      setFlow(idle);
      return;
    }

    const controller = new AbortController();
    let stage = "agent";
    setFlow({ ...idle, agent: "active" });

    (async () => {
      const interpretation = await post("/comandos/interpretar", { transcricao: transcript }, controller.signal);
      if (interpretation.status === "precisa_esclarecimento") {
        setFlow({ ...idle, agent: "done", automation: "skipped", result: interpretation });
        return;
      }

      stage = "automation";
      setFlow({ ...idle, agent: "done", automation: "active", result: interpretation });
      const { acao, itens, pergunta, forma_pagamento, pago } = interpretation;
      const executed = await post(
        "/comandos/executar",
        { acao, itens, pergunta, forma_pagamento, pago, transcricao: transcript },
        controller.signal,
      );
      setFlow({ ...idle, agent: "done", automation: "done", result: executed });
    })().catch((error) => {
      if (error.name === "AbortError") return;
      const detail = error.detail;
      const uncertain = stage === "automation" && typeof detail === "object" && detail !== null && Boolean(detail.comando_id);
      const message = uncertain
        ? `${detail.message} Referência: ${detail.comando_id}. Confira o histórico do n8n antes de gravar novamente.`
        : messageFor(error);
      setFlow((current) => ({ ...current, [stage]: "error", error: message, uncertain }));
    });

    return () => controller.abort();
  }, [state, transcript, attempt]);

  return { ...flow, retry: () => setAttempt((value) => value + 1) };
}
