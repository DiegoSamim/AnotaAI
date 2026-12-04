import { useEffect, useState } from "react";

// Etapas: transcrição (use-dictation) -> agente (cria o rascunho) -> confirmação (a pessoa) -> automação (grava ou envia).
const idle = {
  agent: "pending",
  confirmation: "pending",
  automation: "pending",
  draft: null,
  result: null,
  error: "",
  uncertain: false,
  busy: false,
};

async function post(path, body, signal) {
  const response = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw { detail: data?.detail, status: response.status };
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

  // Texto pronto: a API interpreta, confere o catálogo e devolve um rascunho. Nada é gravado aqui.
  useEffect(() => {
    if (state !== "complete" || !transcript) {
      setFlow(idle);
      return;
    }

    const controller = new AbortController();
    setFlow({ ...idle, agent: "active" });

    post("/rascunhos", { transcricao: transcript, canal: "web" }, controller.signal)
      .then((resposta) => {
        if (resposta.status === "precisa_esclarecimento") {
          setFlow({ ...idle, agent: "done", confirmation: "skipped", automation: "skipped", result: resposta });
        } else {
          setFlow({ ...idle, agent: "done", confirmation: "active", draft: resposta });
        }
      })
      .catch((error) => {
        if (error.name === "AbortError") return;
        setFlow({ ...idle, agent: "error", error: messageFor(error) });
      });

    return () => controller.abort();
  }, [state, transcript, attempt]);

  const draftId = flow.draft?.id;

  // Escolhe uma opção da dúvida (idProduto) ou tira o item (idProduto nulo).
  async function answer(indice, idProduto) {
    setFlow((f) => ({ ...f, busy: true, error: "" }));
    try {
      const draft = await post(`/rascunhos/${draftId}/responder`, { indice, id_produto: idProduto });
      const cancelled = draft.estado === "cancelado";
      setFlow((f) => ({
        ...f,
        busy: false,
        draft,
        confirmation: cancelled ? "skipped" : "active",
        automation: cancelled ? "skipped" : "pending",
      }));
    } catch (error) {
      setFlow((f) => ({ ...f, busy: false, error: messageFor(error) }));
    }
  }

  // A pessoa não disse "pedido" nem "reposição" e a IA ficou em dúvida: ela escolhe, sem regravar.
  async function chooseIntent(acao) {
    setFlow((f) => ({ ...f, busy: true, error: "" }));
    try {
      const draft = await post(`/rascunhos/${draftId}/intencao`, { acao });
      setFlow((f) => ({ ...f, busy: false, draft, confirmation: "active", automation: "pending" }));
    } catch (error) {
      setFlow((f) => ({ ...f, busy: false, error: messageFor(error) }));
    }
  }

  async function confirm() {
    setFlow((f) => ({ ...f, busy: true, error: "", confirmation: "done", automation: "active" }));
    try {
      const resposta = await post(`/rascunhos/${draftId}/confirmar`, {});
      if (resposta.status === "executado") {
        setFlow((f) => ({ ...f, busy: false, automation: "done", result: resposta, draft: { ...f.draft, estado: "confirmado" } }));
      } else {
        // O valor mudou desde o resumo: mostra o novo e pede para confirmar de novo.
        setFlow((f) => ({ ...f, busy: false, confirmation: "active", automation: "pending", draft: resposta }));
      }
    } catch (error) {
      const detail = error.detail;
      const uncertain = typeof detail === "object" && detail !== null && Boolean(detail.comando_id);
      if (uncertain) {
        const message = `${detail.message} Referência: ${detail.comando_id}. Confira o histórico do n8n antes de enviar novamente.`;
        setFlow((f) => ({ ...f, busy: false, automation: "error", error: message, uncertain: true }));
      } else if (error.status === 410) {
        setFlow((f) => ({ ...f, busy: false, confirmation: "error", automation: "skipped", error: messageFor(error), draft: { ...f.draft, estado: "expirado" } }));
      } else {
        // O pedido não foi gravado: dá para confirmar de novo.
        setFlow((f) => ({ ...f, busy: false, confirmation: "active", automation: "pending", error: messageFor(error) }));
      }
    }
  }

  async function cancel() {
    setFlow((f) => ({ ...f, busy: true, error: "" }));
    try {
      const draft = await post(`/rascunhos/${draftId}/cancelar`, {});
      setFlow((f) => ({ ...f, busy: false, draft, confirmation: "skipped", automation: "skipped" }));
    } catch (error) {
      setFlow((f) => ({ ...f, busy: false, error: messageFor(error) }));
    }
  }

  return { ...flow, retry: () => setAttempt((value) => value + 1), answer, chooseIntent, confirm, cancel };
}
