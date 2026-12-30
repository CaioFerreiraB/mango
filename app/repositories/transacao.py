"""Repositório de transação (Pluggy-owned): read/narrow + upsert do sync (Fase 1)."""

from datetime import datetime

from sqlalchemy import Select, func, literal, or_, select, union_all

from app.models.categoria import CATEGORIA_PAGAMENTO_FATURA
from app.models.divisao import DivisaoDespesa
from app.models.transacao import Transacao
from app.repositories.base import UserScopedRepository
from app.services.categoria_resolucao import com_assinatura, expr_categoria_efetiva
from app.services.revisao import expr_pendente_revisao
from app.services.transacao_visibilidade import ativa

# Campos do usuário — o re-sync NUNCA os sobrescreve (§4.5/§4.4).
CAMPOS_USUARIO = (
    "eh_transferencia",
    "revisada",
    "ignorada_usuario",
    "categoria_override_id",
    "categoria_ajustada_usuario",
    "descricao_usuario",
    "observacoes",
    "contraparte_id",
    "transferencia_origem",
    "assinatura_id",
    "nao_e_assinatura",
    "investimento_transacao_id",
    "despesa_fixa_id",
    "despesa_fixa_ocorrencia_id",
)

# Categoria efetiva: a precedência mora em `categoria_resolucao` (fonte única, §4.5) e depende do
# usuário (assinatura + desativadas), então é montada por query — não dá para ser constante aqui.

# Valor efetivo em reais: valor na moeda da conta (internacional), senão o `amount` cru.
_VALOR_EFETIVO = func.coalesce(
    Transacao.amount_in_account_currency_centavos, Transacao.amount_centavos
)

# Ordenação (allowlist — nunca interpolar nome de coluna, S4). Por valor usa o efetivo em reais.
ORDENACAO = {"id": Transacao.id, "date": Transacao.date, "amount_centavos": _VALOR_EFETIVO}


def _escape_like(termo: str) -> str:
    return termo.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class TransacaoRepository(UserScopedRepository[Transacao]):
    model = Transacao

    def get_by_pluggy_id(self, pluggy_transaction_id: str) -> Transacao | None:
        return self.db.scalars(
            self._scoped().where(Transacao.pluggy_transaction_id == pluggy_transaction_id)
        ).first()

    def tem_vinculo_financeiro(self, obj: Transacao) -> bool:
        return bool(
            obj.despesa_fixa_id
            or obj.investimento_transacao_id
            or obj.contraparte_id
            or self.db.scalar(
                select(DivisaoDespesa.id).where(
                    DivisaoDespesa.pago_por_usuario_id == self.usuario_id,
                    DivisaoDespesa.transacao_id == obj.id,
                )
            )
            or self.db.scalar(
                select(Transacao.id).where(
                    Transacao.usuario_id == self.usuario_id,
                    Transacao.contraparte_id == obj.id,
                )
            )
        )

    def listar_filtrado(
        self,
        *,
        inicio: datetime | None = None,
        fim: datetime | None = None,
        conta_id: int | None = None,
        categoria_id: str | None = None,
        fatura_id: int | None = None,
        tipo: str | None = None,
        revisada: bool | None = None,
        pendente_revisao: bool | None = None,
        corte_revisao: datetime | None = None,
        eh_transferencia: bool | None = None,
        ocultar_pagamento_fatura: bool = False,
        assinatura_id: int | None = None,
        tem_assinatura: bool | None = None,
        despesa_fixa_id: int | None = None,
        tem_despesa_fixa: bool | None = None,
        busca: str | None = None,
        tem_divisao: bool | None = None,
        exibicao: str = "ativas",
        order: str = "date",
        descendente: bool = True,
        limit: int = 50,
        offset: int = 0,
        antes_id: int | None = None,
        lancamentos: Select | None = None,
    ) -> tuple[list[Transacao | int], int]:
        """Listagem filtrada + paginada, sempre dentro do escopo do usuário (S3/S4).

        `lancamentos` (chaves `origem, id, data, valor` de `divisao.select_lancamentos`, já
        filtradas) entram na MESMA paginação via UNION ALL; voltam como `int` (id da divisão) na
        posição certa — quem chama hidrata.
        """
        filtros = [self._scope() == self.usuario_id]
        if exibicao == "ativas":
            filtros.append(ativa())
        elif exibicao == "excluidas":
            filtros.append(or_(Transacao.ignorada_usuario, Transacao.ausente_na_pluggy))
        if antes_id is not None:
            filtros.append(Transacao.id < antes_id)
        if inicio is not None:
            filtros.append(Transacao.date >= inicio)
        if fim is not None:
            filtros.append(Transacao.date < fim)
        if conta_id is not None:
            filtros.append(Transacao.conta_id == conta_id)
        # Filtrar por categoria exige a expressão de resolução, que referencia `assinatura` — o
        # outerjoin só entra quando o filtro é usado, para não pesar o caminho comum.
        precisa_assinatura = categoria_id is not None or ocultar_pagamento_fatura
        if categoria_id is not None:
            filtros.append(expr_categoria_efetiva(self.usuario_id) == categoria_id)
        if fatura_id is not None:
            filtros.append(Transacao.bill_id == fatura_id)
        if tipo is not None:
            filtros.append(Transacao.type == tipo)
        # `revisada` é o filtro CRU da coluna; `pendente_revisao` é o conceito de produto "está na
        # fila?", que também respeita a data de corte do usuário (§4.3). Os dois coexistem de
        # propósito — mudar o significado de `revisada` em silêncio seria a armadilha aqui.
        if revisada is not None:
            filtros.append(Transacao.revisada.is_(revisada))
        if pendente_revisao is not None:
            pendente = expr_pendente_revisao(corte_revisao)
            filtros.append(pendente if pendente_revisao else ~pendente)
        if eh_transferencia is not None:
            filtros.append(Transacao.eh_transferencia.is_(eh_transferencia))
        # Pagamento de fatura pela categoria EFETIVA (§4.4): recategorizar à mão, por regra ou por
        # assinatura tira a transação do filtro — o `transferencia.py` usa a categoria crua porque
        # responde outra pergunta, e a divergência está documentada lá.
        # `is_distinct_from` e não `!=`: com `!=`, categoria desconhecida (NULL) sumiria junto, já
        # que `NULL != '05100000'` é NULL, não TRUE. Vira `IS NOT` no SQLite e `IS DISTINCT FROM` no
        # Postgres — mesma semântica nos dois dialetos (§5.4).
        if ocultar_pagamento_fatura:
            filtros.append(
                expr_categoria_efetiva(self.usuario_id).is_distinct_from(CATEGORIA_PAGAMENTO_FATURA)
            )
        # Assinatura específica tem precedência sobre o "qualquer/nenhuma" (tem_assinatura).
        if assinatura_id is not None:
            filtros.append(Transacao.assinatura_id == assinatura_id)
        elif tem_assinatura is not None:
            filtros.append(
                Transacao.assinatura_id.is_not(None)
                if tem_assinatura
                else Transacao.assinatura_id.is_(None)
            )
        if despesa_fixa_id is not None:
            filtros.append(Transacao.despesa_fixa_id == despesa_fixa_id)
        elif tem_despesa_fixa is not None:
            filtros.append(
                Transacao.despesa_fixa_id.is_not(None)
                if tem_despesa_fixa
                else Transacao.despesa_fixa_id.is_(None)
            )
        if busca:
            termo = f"%{_escape_like(busca)}%"
            filtros.append(
                or_(
                    Transacao.description.ilike(termo, escape="\\"),
                    Transacao.merchant_nome.ilike(termo, escape="\\"),
                    Transacao.descricao_usuario.ilike(termo, escape="\\"),
                    Transacao.observacoes.ilike(termo, escape="\\"),
                )
            )

        if tem_divisao is not None:
            # Só o pagador vincula a própria transação (`divisao.definir_vinculo`).
            vinculadas = select(DivisaoDespesa.transacao_id).where(
                DivisaoDespesa.transacao_id.is_not(None),
                DivisaoDespesa.pago_por_usuario_id == self.usuario_id,
            )
            filtros.append(
                Transacao.id.in_(vinculadas) if tem_divisao else Transacao.id.not_in(vinculadas)
            )
        if lancamentos is not None:
            return self._listar_com_lancamentos(
                filtros, precisa_assinatura, lancamentos, order, descendente, limit, offset
            )

        contagem = select(func.count()).select_from(Transacao)
        listagem = select(Transacao)
        if precisa_assinatura:
            # `assinatura_id` → `assinatura.id` é muitos-para-um, então o LEFT JOIN não duplica
            # linha nem infla a contagem.
            contagem = com_assinatura(contagem, self.usuario_id)
            listagem = com_assinatura(listagem, self.usuario_id)

        total = self.db.scalar(contagem.where(*filtros))
        coluna = ORDENACAO.get(order, Transacao.date)
        ordem = coluna.desc() if descendente else coluna.asc()
        itens = self.db.scalars(
            listagem.where(*filtros)
            .order_by(ordem, Transacao.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return list(itens), total or 0

    def _listar_com_lancamentos(
        self,
        filtros: list,
        precisa_assinatura: bool,
        lancamentos: Select,
        order: str,
        descendente: bool,
        limit: int,
        offset: int,
    ) -> tuple[list[Transacao | int], int]:
        chaves_tx = select(
            literal(0).label("origem"),
            Transacao.id.label("id"),
            Transacao.date.label("data"),
            _VALOR_EFETIVO.label("valor"),
        )
        if precisa_assinatura:
            chaves_tx = com_assinatura(chaves_tx, self.usuario_id)
        chaves = union_all(chaves_tx.where(*filtros), lancamentos).subquery()
        total = self.db.scalar(select(func.count()).select_from(chaves)) or 0
        coluna = chaves.c.valor if order == "amount_centavos" else chaves.c.data
        ordem = coluna.desc() if descendente else coluna.asc()
        pagina = self.db.execute(
            select(chaves.c.origem, chaves.c.id)
            .order_by(ordem, chaves.c.origem, chaves.c.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        ids_tx = [i for o, i in pagina if o == 0]
        transacoes = {
            t.id: t for t in self.db.scalars(self._scoped().where(Transacao.id.in_(ids_tx)))
        }
        return [transacoes[i] if o == 0 else i for o, i in pagina], total

    def upsert_by_pluggy_id(self, pluggy_transaction_id: str, **fields) -> Transacao:
        obj = self.get_by_pluggy_id(pluggy_transaction_id)
        if obj is None:
            return self.create(pluggy_transaction_id=pluggy_transaction_id, **fields)
        for campo in CAMPOS_USUARIO:
            fields.pop(campo, None)
        return self.update(obj, **fields)
