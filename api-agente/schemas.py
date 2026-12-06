from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

class Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    transcricao: str = Field(min_length=1, max_length=3000)

class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    nome: str = Field(min_length=1)
    quantidade: float | None
    unidade: str | None
    variacao: str | None
    # Produto do catálogo. A API preenche ou confere; o agente só aponta um id da lista que recebeu.
    id_produto: int | None = None
    # Só se a pessoa disser o valor no áudio. Pedido: preço de UMA unidade, vale só para item avulso ("por 18 reais").
    # Compra ou reposição: valor da linha inteira daquele item ("banana doze reais").
    valor_centavos: int | None = Field(default=None, ge=0)
    # Item avulso (fora do cardápio, como uma tapioca montada na hora). Preenchidos pela API, nunca pelo agente.
    avulso: bool = False
    descricao: str | None = None

    @field_validator("quantidade", mode="before")
    @classmethod
    def validar_quantidade(cls, value):
        if isinstance(value, bool) or (value is not None and not isinstance(value, (int, float))):
            raise ValueError("Quantidade deve ser numérica.")
        return value

    @model_validator(mode="after")
    def validar_item(self):
        if self.quantidade is not None and not (0 < self.quantidade < float("inf")):
            raise ValueError("Quantidade deve ser positiva e finita.")
        if self.unidade == "" or self.variacao == "":
            raise ValueError("Unidade e variação devem ter texto ou ser nulas.")
        return self

FormaPagamento = Literal["dinheiro", "pix", "debito", "credito"]


class Interpretacao(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    # intencao_incerta: sem a palavra inicial nem pistas, não dá para saber se é pedido ou reposição/compra.
    acao: Literal["registrar_pedido", "enviar_reposicao", "registrar_compra", "pedir_esclarecimento", "intencao_incerta"]
    itens: list[Item]
    pergunta: str | None
    # Só em pedido, e só quando dito no áudio. Sem menção: forma nula e pagamento pendente.
    forma_pagamento: FormaPagamento | None = None
    pago: bool = False
    # Só em compra ou reposição, e só quando a pessoa disser o total gasto ("deu 80 reais no total").
    valor_total_centavos: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validar_acao(self):
        if self.acao in ("enviar_reposicao", "registrar_compra", "pedir_esclarecimento"):
            self.forma_pagamento, self.pago = None, False
        if self.acao not in ("enviar_reposicao", "registrar_compra", "intencao_incerta"):
            self.valor_total_centavos = None
        if self.acao == "pedir_esclarecimento":
            if self.itens or not self.pergunta:
                raise ValueError("Esclarecimento exige pergunta e lista vazia.")
        else:
            if not self.itens or self.pergunta is not None:
                raise ValueError("Ação exige itens e pergunta nula.")
            if self.acao == "registrar_pedido":  # em intencao_incerta a quantidade ainda pode faltar
                if any(item.quantidade is None or not item.quantidade.is_integer() for item in self.itens):
                    raise ValueError("Quantidade de pedido deve ser inteira e positiva.")
        return self

class Execucao(Interpretacao):
    # Texto ouvido, guardado junto do pedido para auditoria.
    transcricao: str | None = Field(default=None, max_length=3000)

    @model_validator(mode="after")
    def validar_executavel(self):
        if self.acao in ("pedir_esclarecimento", "intencao_incerta"):
            raise ValueError("Esclarecimento ou intenção incerta não pode ser executado.")
        return self


class Resposta(Interpretacao):
    status: Literal["interpretado", "precisa_esclarecimento"]


class LinhaPedido(BaseModel):
    id_produto: int | None = None  # nulo no item avulso
    nome: str
    descricao: str | None = None
    quantidade: int
    valor_unitario_centavos: int | None = None  # nulo quando o valor do item avulso ainda não foi informado
    valor_total_centavos: int | None = None


class ItemDespesa(BaseModel):
    ordem: int
    nome: str
    quantidade: float | None = None
    unidade: str | None = None
    valor_centavos: int | None = None


class Despesa(BaseModel):
    """Uma reposição (pendente) ou compra (feita) guardada no banco."""
    id: int
    codigo: str
    status: Literal["pendente", "comprada", "cancelada"]
    origem: Literal["reposicao", "compra"]
    data_hora: str
    comprada_em: str | None = None
    itens: list[ItemDespesa]
    total_centavos: int | None = None  # o que vale: o informado, ou a soma dos itens com valor
    total_informado_centavos: int | None = None
    detalhado_centavos: int | None = None
    sem_detalhe_centavos: int | None = None
    itens_somam_mais_que_o_total: bool = False


class Executado(Interpretacao):
    status: Literal["executado"]
    comando_id: str
    referencia: str | None
    # Preenchidos só em pedido, a partir do banco.
    status_pagamento: Literal["pendente", "pago", "cancelado"] | None = None
    total_centavos: int | None = None
    linhas: list[LinhaPedido] = []
    # Compra ou reposição: a despesa gravada e como foi a entrega ao grupo e ao e-mail.
    despesa: Despesa | None = None
    entregas: dict[str, str] = {}



# ---- Rascunho: o comando interpretado que espera a confirmação da pessoa antes de virar pedido ----

class Opcao(BaseModel):
    id_produto: int
    rotulo: str
    valor_centavos: int | None = None


class Duvida(BaseModel):
    indice: int  # posição do item no rascunho
    dito: str
    pergunta: str
    opcoes: list[Opcao]
    permite_avulso: bool = False  # oferece "registrar como item avulso" além das opções do cardápio


class ItemRascunho(BaseModel):
    nome: str
    quantidade: float | None = None
    unidade: str | None = None
    variacao: str | None = None
    id_produto: int | None = None
    valor_unitario_centavos: int | None = None
    valor_total_centavos: int | None = None
    # Item avulso: fora do cardápio, com os ingredientes em `descricao` e o valor, se foi falado ou informado.
    avulso: bool = False
    descricao: str | None = None
    valor_falado_centavos: int | None = None


class Rascunho(BaseModel):
    status: Literal["rascunho"] = "rascunho"
    id: str
    estado: Literal["aguardando_intencao", "aguardando_resposta", "aguardando_confirmacao", "confirmado", "cancelado", "expirado", "incerto"]
    # "indefinida": a pessoa ainda vai dizer se é pedido ou reposição/compra (estado aguardando_intencao).
    acao: Literal["registrar_pedido", "enviar_reposicao", "registrar_compra", "indefinida"]
    itens: list[ItemRascunho]
    duvidas: list[Duvida] = []
    total_centavos: int | None = None
    forma_pagamento: FormaPagamento | None = None
    pago: bool = False
    transcricao: str
    expira_em: str
    aviso: str | None = None


class RespostaDuvida(BaseModel):
    """Corpo de POST /rascunhos/{id}/responder."""
    model_config = ConfigDict(extra="forbid")
    indice: int
    id_produto: int | None = None  # nulo = remover o item
    avulso: bool = False  # registrar o item como avulso (fora do cardápio)
    chat_id: str | None = None


class ValorDoItem(BaseModel):
    """Corpo de POST /rascunhos/{id}/valor: o valor de uma unidade de um item avulso."""
    model_config = ConfigDict(extra="forbid")
    indice: int
    valor_centavos: int = Field(ge=0)
    chat_id: str | None = None


class EscolhaDeIntencao(BaseModel):
    """Corpo de POST /rascunhos/{id}/intencao."""
    model_config = ConfigDict(extra="forbid")
    acao: Literal["registrar_pedido", "enviar_reposicao", "registrar_compra"]
    chat_id: str | None = None


class DonoDoRascunho(BaseModel):
    """Corpo de confirmar e cancelar: no Telegram, o chat de quem clicou precisa ser o do rascunho."""
    model_config = ConfigDict(extra="forbid")
    chat_id: str | None = None


class NovoRascunho(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    transcricao: str = Field(min_length=1, max_length=3000)
    chat_id: str | None = None
    canal: Literal["telegram", "web"] = "web"


class ComandoAudio(BaseModel):
    transcricao: str
    # None quando o agente está desativado (AGENTE_ATIVO=false), só com a transcrição.
    # Rascunho: o que a API entendeu, esperando a confirmação (nada foi gravado).
    resultado: Rascunho | Resposta | Executado | None = None
    # Dia (AAAA-MM-DD) quando o áudio pediu o relatório ("resumo do dia"): nada foi interpretado nem gravado.
    relatorio_dia: str | None = None
    # True quando este áudio já tinha sido recebido (mesma mensagem do Telegram): o n8n não responde de novo.
    duplicado: bool = False
