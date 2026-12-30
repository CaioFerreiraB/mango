"""Regras compartilhadas de visibilidade e realização de transações."""

from sqlalchemy import and_, or_, select

from app.models.conta import Conta
from app.models.transacao import Transacao


def ativa():
    return and_(Transacao.ignorada_usuario.is_(False), Transacao.ausente_na_pluggy.is_(False))


def realizada():
    """Agendamentos bancários não movimentaram a conta; cartão pendente conta por competência."""
    contas_bancarias = select(Conta.id).where(Conta.type == "BANK")
    return or_(Transacao.status == "POSTED", Transacao.conta_id.not_in(contas_bancarias))
