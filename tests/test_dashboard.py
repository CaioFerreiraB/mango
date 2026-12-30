"""Agregações do dashboard (§4.10): exclusão de transferências, corte de período, isolamento."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.cartao_fatura import Cartao, Fatura
from app.models.categoria import Categoria
from app.models.pluggy import CredencialPluggy, Instituicao, ItemPluggy
from app.models.transacao import Transacao
from app.models.usuario import Usuario
from app.repositories.conta import ContaRepository
from app.repositories.transacao import TransacaoRepository
from app.services.dashboard import (
    FiltroLancamentos,
    lancamentos_da_analise,
    montar_dashboard,
    montar_series,
    resumo_faturas,
)
from app.services.periodo import mes_corrente
from app.services.revisao import corte_revisao


def _usuario(db: Session, email: str) -> Usuario:
    u = Usuario(nome="U", email=email)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _contas(db: Session, usuario_id: int):
    inst = Instituicao(usuario_id=usuario_id, nome="B", pluggy_connector_id=1)
    cred = CredencialPluggy(usuario_id=usuario_id, client_id_cifrado="c", client_secret_cifrado="s")
    db.add_all([inst, cred])
    db.commit()
    db.refresh(inst)
    db.refresh(cred)
    item = ItemPluggy(usuario_id=usuario_id, credencial_id=cred.id, pluggy_item_id="i")
    db.add(item)
    db.commit()
    db.refresh(item)
    repo = ContaRepository(db, usuario_id)
    base = {"item_id": item.id, "instituicao_id": inst.id, "subtype": None, "currency_code": "BRL"}
    bank = repo.upsert_by_pluggy_id(f"b{usuario_id}", type="BANK", saldo_centavos=100_000, **base)
    credit = repo.upsert_by_pluggy_id(
        f"c{usuario_id}", type="CREDIT", saldo_centavos=-5_000, **base
    )
    return bank, credit


def _tx(repo, conta, pid, amount, *, cat=None, eh=False, quando=None, acc=None, moeda="BRL"):
    return repo.create(
        conta_id=conta.id,
        pluggy_transaction_id=pid,
        date=quando or datetime.now(UTC),
        amount_centavos=amount,
        amount_in_account_currency_centavos=acc,  # valor na moeda da conta (compra internacional)
        currency_code=moeda,
        type="CREDIT" if amount > 0 else "DEBIT",
        status="POSTED",
        categoria_pluggy_id=cat,
        eh_transferencia=eh,
    )


@pytest.fixture
def usuario(db: Session) -> Usuario:
    return _usuario(db, "dash@mango.test")


def test_dashboard_exclui_transferencias_e_soma_saldo_bank(db, usuario):
    for cid in ["07010000", "05100000"]:
        db.add(Categoria(pluggy_id=cid, description=cid))
    bank, _credit = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "sal", 850_000)
    _tx(repo, bank, "vivo", -12_000, cat="07010000")
    _tx(repo, bank, "pgto-fatura", -30_000, cat="05100000", eh=True)  # transferência → fora
    _tx(repo, bank, "antigo", 500_000, quando=datetime(2000, 1, 1, tzinfo=UTC))  # fora do período

    d = montar_dashboard(db, usuario.id, *mes_corrente())

    assert d.entradas_centavos == 850_000  # 'antigo' fora do período
    assert d.saidas_centavos == 12_000  # pagamento de fatura excluído (§4.2)
    assert d.resultado_centavos == 838_000
    assert d.saldo_total_centavos == 100_000  # só contas BANK
    assert {g.categoria_id: g.total_centavos for g in d.gasto_por_categoria} == {"07010000": 12_000}
    assert d.nao_revisadas == 4  # contagem é global (todas ainda não revisadas)


def test_receita_pendente_nao_conta_e_ignorada_nao_altera_saldo(db, usuario):
    bank, credit = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    pendente = _tx(repo, bank, "sal-pendente", 850_000)
    repo.update(pendente, status="PENDING")
    _tx(repo, bank, "sal-lancado", 850_000)
    ignorada = _tx(repo, bank, "indevida", 100_000)
    repo.update(ignorada, ignorada_usuario=True)
    compra = _tx(repo, credit, "compra-pendente", -2_000)
    repo.update(compra, status="PENDING")

    d = montar_dashboard(db, usuario.id, *mes_corrente())
    assert d.entradas_centavos == 850_000
    assert d.saidas_centavos == 2_000
    assert d.saldo_total_centavos == 100_000
    assert ignorada.id not in [t.id for t in d.ultimas_transacoes]

    _tx(repo, bank, "salario-legitimo-igual", 850_000)
    assert montar_dashboard(db, usuario.id, *mes_corrente()).entradas_centavos == 1_700_000


def test_dashboard_usa_valor_convertido_em_compra_internacional(db, usuario):
    """Compra internacional: soma o valor convertido em reais (`amountInAccountCurrency`), não o
    valor na moeda estrangeira. Ex.: Anthropic US$ 21,67 → R$ 117,88 na fatura."""
    db.add(Categoria(pluggy_id="07010000", description="c"))
    bank, _ = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "anthropic", -2_167, cat="07010000", acc=-11_788, moeda="USD")

    d = montar_dashboard(db, usuario.id, *mes_corrente())
    assert d.saidas_centavos == 11_788  # BRL convertido, não 2_167 (USD cru)
    assert {g.categoria_id: g.total_centavos for g in d.gasto_por_categoria} == {"07010000": 11_788}


def test_dashboard_nao_enxerga_outro_usuario(db, usuario):
    """Isolamento (S3): as somas de A nunca incluem transações de B."""
    outro = _usuario(db, "outro@mango.test")
    bank_a, _ = _contas(db, usuario.id)
    bank_b, _ = _contas(db, outro.id)
    _tx(TransacaoRepository(db, usuario.id), bank_a, "a1", 100_000)
    _tx(TransacaoRepository(db, outro.id), bank_b, "b1", 999_000)

    d = montar_dashboard(db, usuario.id, *mes_corrente())
    assert d.entradas_centavos == 100_000  # sem os 999_000 de B
    assert d.nao_revisadas == 1


# 12:00 UTC = 09:00 SP → mesmo dia civil, evita ambiguidade de fuso nos buckets.
def _em(y, m, d):
    return datetime(y, m, d, 12, tzinfo=UTC)


def test_series_semanal_reconcilia_com_kpis_e_preenche_lacunas(db, usuario):
    db.add(Categoria(pluggy_id="07010000", description="c"))
    bank, _ = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "e1", 850_000, quando=_em(2026, 6, 2))
    _tx(repo, bank, "s1", -12_000, cat="07010000", quando=_em(2026, 6, 3))
    _tx(repo, bank, "e2", 20_000, quando=_em(2026, 6, 17))  # semana diferente
    _tx(repo, bank, "transf", -30_000, eh=True, quando=_em(2026, 6, 4))  # excluída

    inicio, fim = date(2026, 6, 1), date(2026, 6, 30)
    serie = montar_series(db, usuario.id, inicio, fim, "semanal")
    d = montar_dashboard(db, usuario.id, inicio, fim)

    # a soma dos buckets bate com os KPIs do mesmo período (invariante central)
    assert sum(b.entradas_centavos for b in serie.buckets) == d.entradas_centavos == 870_000
    assert sum(b.saidas_centavos for b in serie.buckets) == d.saidas_centavos == 12_000

    cat_total: dict[str | None, int] = {}
    for b in serie.buckets:
        for g in b.por_categoria:
            cat_total[g.categoria_id] = cat_total.get(g.categoria_id, 0) + g.total_centavos
    assert cat_total == {"07010000": 12_000}  # transferência fora, categoria agregada

    # gap-filling: buckets contíguos de segunda em segunda cobrindo o período
    inicios = [b.inicio for b in serie.buckets]
    assert inicios == sorted(inicios) and len(inicios) >= 4
    assert all(b - a == timedelta(days=7) for a, b in zip(inicios, inicios[1:], strict=False))


def test_series_mensal_agrupa_por_mes(db, usuario):
    bank, _ = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "m1", 100_000, quando=_em(2026, 5, 10))
    _tx(repo, bank, "m2", 200_000, quando=_em(2026, 7, 10))

    serie = montar_series(db, usuario.id, date(2026, 5, 1), date(2026, 7, 31), "mensal")
    por_mes = {b.inicio: b.entradas_centavos for b in serie.buckets}
    assert por_mes == {date(2026, 5, 1): 100_000, date(2026, 6, 1): 0, date(2026, 7, 1): 200_000}


def test_series_diaria_agrupa_por_dia(db, usuario):
    bank, _ = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "d1", 100_000, quando=_em(2026, 6, 10))
    _tx(repo, bank, "d2", 200_000, quando=_em(2026, 6, 12))  # dia 11 fica vazio no meio

    serie = montar_series(db, usuario.id, date(2026, 6, 10), date(2026, 6, 12), "diaria")
    por_dia = {b.inicio: b.entradas_centavos for b in serie.buckets}
    assert por_dia == {
        date(2026, 6, 10): 100_000,
        date(2026, 6, 11): 0,
        date(2026, 6, 12): 200_000,
    }


def _fatura(db, usuario_id, cartao, pid, total, quando) -> Fatura:
    f = Fatura(
        usuario_id=usuario_id,
        cartao_id=cartao.id,
        pluggy_bill_id=pid,
        due_date=quando,
        total_amount_centavos=total,
    )
    db.add(f)
    db.commit()
    db.refresh(f)
    return f


def test_resumo_faturas_ordena_e_quebra_por_categoria(db, usuario):
    for cid in ["07010000", "05100000"]:
        db.add(Categoria(pluggy_id=cid, description=cid))
    _bank, credit = _contas(db, usuario.id)
    db.add(Cartao(conta_id=credit.id))
    db.commit()

    f_jun = _fatura(db, usuario.id, credit, "fj", 30_000, _em(2026, 6, 15))
    f_jul = _fatura(db, usuario.id, credit, "fl", 50_000, _em(2026, 7, 15))
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, credit, "c1", -20_000, cat="07010000", quando=_em(2026, 7, 2))
    _tx(repo, credit, "c2", -5_000, cat="05100000", quando=_em(2026, 7, 3))
    _tx(repo, credit, "c3", -8_000, cat="07010000", quando=_em(2026, 6, 2))
    # Vincula as compras às faturas (bill_id).
    for pid, fatura in [("c1", f_jul), ("c2", f_jul), ("c3", f_jun)]:
        tx = repo.get_by_pluggy_id(pid)
        tx.bill_id = fatura.id
    db.commit()

    r = resumo_faturas(db, usuario.id, credit.id)
    assert [b.fatura_id for b in r.buckets] == [f_jun.id, f_jul.id]  # cronológico
    assert [b.total_centavos for b in r.buckets] == [30_000, 50_000]  # total da própria fatura
    jul = r.buckets[1]
    cats = {g.categoria_id: g.total_centavos for g in jul.por_categoria}
    assert cats["07010000"] == 20_000
    assert cats["05100000"] == 5_000
    # Ajuste = total − compras (50_000 − 25_000); fecha a quebra no total da fatura.
    assert cats["__ajuste__"] == 25_000
    # Invariante central: os segmentos somam o total da fatura na vírgula, em toda fatura.
    for b in r.buckets:
        assert sum(g.total_centavos for g in b.por_categoria) == b.total_centavos


def test_resumo_faturas_gasto_e_positivo_com_amount_de_cartao(db, usuario):
    """Cartão traz a compra (DEBIT) com `amount` POSITIVO — sinal oposto ao da conta bancária.
    O gasto por categoria tem de sair positivo mesmo assim (senão a barra inverte e o top-N por
    categoria escolhe as menores)."""
    db.add(Categoria(pluggy_id="07010000", description="c"))
    _b, credit = _contas(db, usuario.id)
    db.add(Cartao(conta_id=credit.id))
    db.commit()
    fatura = _fatura(db, usuario.id, credit, "fp", 30_000, _em(2026, 7, 15))
    repo = TransacaoRepository(db, usuario.id)
    # amount positivo + type DEBIT: a convenção real do cartão (não expressável pelo helper _tx).
    tx = repo.create(
        conta_id=credit.id,
        pluggy_transaction_id="compra",
        date=_em(2026, 7, 2),
        amount_centavos=25_000,  # positivo!
        currency_code="BRL",
        type="DEBIT",
        status="POSTED",
        categoria_pluggy_id="07010000",
        bill_id=fatura.id,
    )
    assert tx.amount_centavos == 25_000

    r = resumo_faturas(db, usuario.id, credit.id)
    assert r.buckets[0].por_categoria[0].total_centavos == 25_000  # positivo, não -25_000
    assert sum(g.total_centavos for g in r.buckets[0].por_categoria) == 30_000  # fecha no total


def test_resumo_faturas_isola_usuario(db, usuario):
    outro = _usuario(db, "outro-fat@mango.test")
    _b, credit = _contas(db, usuario.id)
    db.add(Cartao(conta_id=credit.id))
    db.commit()
    _fatura(db, usuario.id, credit, "meu", 10_000, _em(2026, 7, 15))

    assert resumo_faturas(db, outro.id, credit.id).buckets == []  # cartão de A invisível p/ B


def test_series_isola_usuario(db, usuario):
    outro = _usuario(db, "outro-serie@mango.test")
    bank_a, _ = _contas(db, usuario.id)
    bank_b, _ = _contas(db, outro.id)
    _tx(TransacaoRepository(db, usuario.id), bank_a, "a", 100_000, quando=_em(2026, 6, 10))
    _tx(TransacaoRepository(db, outro.id), bank_b, "b", 999_000, quando=_em(2026, 6, 10))

    serie = montar_series(db, usuario.id, date(2026, 6, 1), date(2026, 6, 30), "semanal")
    assert sum(b.entradas_centavos for b in serie.buckets) == 100_000  # sem os 999_000 de B


def test_dashboard_corte_da_revisao(db, usuario):
    """A data de corte (§4.3) tira da contagem o histórico que o usuário não vai revisar — sem
    marcar nada como revisado. A contagem segue global (não respeita o período do dashboard)."""
    bank, _ = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "velha", -1_000, quando=datetime(2020, 5, 10, tzinfo=UTC))
    # 01/06 02:00 UTC = 31/05 23:00 em SP → antes do corte de 01/06.
    _tx(repo, bank, "borda", -2_000, quando=datetime(2020, 6, 1, 2, tzinfo=UTC))
    _tx(repo, bank, "no-corte", -3_000, quando=datetime(2020, 6, 1, 12, tzinfo=UTC))
    _tx(repo, bank, "recente", -4_000, quando=datetime(2026, 7, 1, tzinfo=UTC))

    periodo = mes_corrente()
    assert montar_dashboard(db, usuario.id, *periodo).nao_revisadas == 4  # sem corte

    corte = corte_revisao(date(2020, 6, 1))
    d = montar_dashboard(db, usuario.id, *periodo, corte)
    assert d.nao_revisadas == 2  # 'no-corte' (inclusivo) e 'recente'

    # Nenhuma transação foi marcada como revisada — o corte só filtra.
    db.expire_all()
    assert all(t.revisada is False for t in db.scalars(select(Transacao)).all())

    # E limpar o corte devolve a contagem cheia.
    assert montar_dashboard(db, usuario.id, *periodo, None).nao_revisadas == 4


def test_compra_de_cartao_com_debit_positivo_conta_como_saida(db, usuario):
    """O Pluggy manda compra de cartão como DEBIT com valor POSITIVO (na conta corrente vem
    negativo). Somar com sinal fazia o gasto no cartão ABATER as saídas e o gasto da categoria."""
    db.add(Categoria(pluggy_id="02000000", description="Food"))
    bank, credit = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    quando = datetime(2026, 3, 10, 15, tzinfo=UTC)
    _tx(repo, bank, "banco", -15_000, cat="02000000", quando=quando)
    repo.create(
        conta_id=credit.id,
        pluggy_transaction_id="cartao",
        date=quando,
        amount_centavos=25_000,
        currency_code="BRL",
        type="DEBIT",
        status="POSTED",
        categoria_pluggy_id="02000000",
    )
    resumo = montar_dashboard(db, usuario.id, date(2026, 3, 1), date(2026, 3, 31), None)
    assert resumo.saidas_centavos == 40_000
    assert [(g.categoria_id, g.total_centavos) for g in resumo.gasto_por_categoria] == [
        ("02000000", 40_000)
    ]
    serie = montar_series(db, usuario.id, date(2026, 3, 1), date(2026, 3, 31), "mensal")
    assert serie.buckets[0].saidas_centavos == 40_000
    assert serie.buckets[0].por_categoria[0].total_centavos == 40_000


def test_investimento_nao_e_despesa_nem_receita(db, usuario):
    """Aporte/resgate em categoria de investimento (subárvore 03 menos 0306) sai de saídas,
    entradas e gasto por categoria e vai para `investido` (aporte − resgate). Rendimento (0306)
    continua entrada. Série reconcilia com o resumo."""
    db.add_all(
        [
            Categoria(pluggy_id="03000000", description="Investimentos"),
            Categoria(pluggy_id="03010000", description="Renda fixa", parent_id="03000000"),
            Categoria(pluggy_id="03060000", description="Juros", parent_id="03000000"),
            Categoria(pluggy_id="07010000", description="Telefone"),
        ]
    )
    db.commit()
    bank, _credit = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "sal", 500_000)
    _tx(repo, bank, "vivo", -10_000, cat="07010000")
    _tx(repo, bank, "aporte", -200_000, cat="03010000")
    _tx(repo, bank, "resgate", 50_000, cat="03010000")
    _tx(repo, bank, "juros", 3_000, cat="03060000")

    d = montar_dashboard(db, usuario.id, *mes_corrente())

    assert d.entradas_centavos == 503_000  # salário + juros; resgate fora
    assert d.saidas_centavos == 10_000  # aporte fora
    assert d.resultado_centavos == 493_000
    assert d.investido_centavos == 150_000
    assert {g.categoria_id for g in d.gasto_por_categoria} == {"07010000"}

    s = montar_series(db, usuario.id, *mes_corrente(), "semanal")
    assert sum(b.investido_centavos for b in s.buckets) == 150_000
    assert sum(b.saidas_centavos for b in s.buckets) == 10_000
    assert sum(b.entradas_centavos for b in s.buckets) == 503_000


def test_investido_negativo_quando_resgata_mais(db, usuario):
    db.add(Categoria(pluggy_id="03000000", description="Investimentos"))
    db.commit()
    bank, _credit = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "aporte", -10_000, cat="03000000")
    _tx(repo, bank, "resgate", 40_000, cat="03000000")

    d = montar_dashboard(db, usuario.id, *mes_corrente())

    assert d.investido_centavos == -30_000
    assert d.entradas_centavos == 0 and d.saidas_centavos == 0


def test_gasto_por_categoria_traz_todas(db, usuario):
    """Sem corte de top-N: a rosca do dashboard mostra todas as despesas."""
    cats = [f"07{i:02d}0000" for i in range(1, 13)]
    db.add_all([Categoria(pluggy_id=c, description=c) for c in cats])
    db.commit()
    bank, _credit = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    for i, c in enumerate(cats):
        _tx(repo, bank, f"t{i}", -(1_000 + i), cat=c)

    d = montar_dashboard(db, usuario.id, *mes_corrente())

    assert len(d.gasto_por_categoria) == 12
    assert d.gasto_por_categoria[0].categoria_id == cats[-1]  # maior primeiro


# --- evolução patrimonial -------------------------------------------------------------------


def _investimento(db, usuario_id, bank, pid, bruto, ir=None):
    from app.models.investimento import Investimento

    inv = Investimento(
        usuario_id=usuario_id,
        item_id=bank.item_id,
        pluggy_investment_id=pid,
        type="FIXED_INCOME",
        saldo_centavos=bruto,
        amount_centavos=bruto,
        taxes_centavos=ir,
    )
    db.add(inv)
    db.commit()
    return inv


def _snap(db, inv, dia, valor, liquido=None):
    from app.models.investimento_saldo_diario import InvestimentoSaldoDiario

    db.add(
        InvestimentoSaldoDiario(
            usuario_id=inv.usuario_id,
            investimento_id=inv.id,
            data=dia,
            valor_centavos=valor,
            liquido_centavos=liquido,
        )
    )
    db.commit()


def test_patrimonio_contas_bank_reconstruidas_e_investimentos_por_snapshot(db, usuario):
    """Conta BANK no fecho de cada mês (saldo atual − movimento posterior); cartão fora;
    investimento só a partir do 1º snapshot; líquido gravado vs. estimado pela razão atual."""
    from app.services.dashboard import montar_patrimonio
    from app.services.periodo import hoje_sp

    bank, _credit = _contas(db, usuario.id)  # BANK 100_000; CREDIT −5_000 (ignorado)
    TransacaoRepository(db, usuario.id).create(
        conta_id=bank.id,
        pluggy_transaction_id="hoje",
        date=datetime.now(UTC),
        amount_centavos=30_000,
        currency_code="BRL",
        type="CREDIT",
        status="POSTED",
    )
    hoje = hoje_sp()
    mes_passado = hoje.replace(day=1) - timedelta(days=1)
    inv = _investimento(db, usuario.id, bank, "cdb", bruto=200_000, ir=20_000)  # razão 0,9
    _snap(db, inv, mes_passado, 100_000)  # antigo, sem líquido → estimado 90_000
    _snap(db, inv, hoje, 200_000, liquido=185_000)

    pontos = montar_patrimonio(db, usuario.id, meses=3).pontos

    assert [p.mes for p in pontos][-1] == hoje.strftime("%Y-%m")
    retrasado, passado, atual = pontos
    assert retrasado.tem_investimentos is False
    assert retrasado.investimentos_centavos == 0
    assert retrasado.contas_centavos == 70_000  # antes do crédito de hoje
    assert passado.contas_centavos == 70_000
    assert passado.investimentos_centavos == 100_000
    assert passado.investimentos_liquido_centavos == 90_000
    assert passado.liquido_estimado is True
    assert passado.total_centavos == 170_000 and passado.liquido_centavos == 160_000
    assert atual.contas_centavos == 100_000  # só BANK (o cartão −5_000 não entra)
    assert atual.total_centavos == 300_000
    assert atual.liquido_centavos == 285_000
    assert atual.liquido_estimado is False


def test_patrimonio_isola_usuario(db, usuario):
    from app.services.dashboard import montar_patrimonio
    from app.services.periodo import hoje_sp

    outro = _usuario(db, "outro@mango.test")
    bank_outro, _ = _contas(db, outro.id)
    inv = _investimento(db, outro.id, bank_outro, "alheio", bruto=999_000)
    _snap(db, inv, hoje_sp(), 999_000, liquido=999_000)

    atual = montar_patrimonio(db, usuario.id, meses=1).pontos[-1]

    assert atual.total_centavos == 0 and atual.tem_investimentos is False


def test_patrimonio_valida_meses(client_factory, usuario):
    c = client_factory(usuario)
    assert c.get("/api/dashboard/patrimonio", params={"meses": 0}).status_code == 422
    assert c.get("/api/dashboard/patrimonio", params={"meses": 37}).status_code == 422
    r = c.get("/api/dashboard/patrimonio", params={"meses": 2})
    assert r.status_code == 200 and len(r.json()["pontos"]) == 2


def test_snapshot_investimento_grava_liquido(db, usuario):
    from app.services.saldo_diario import registrar_snapshot_investimento

    bank, _ = _contas(db, usuario.id)
    inv = _investimento(db, usuario.id, bank, "cdb2", bruto=50_000, ir=4_000)
    registrar_snapshot_investimento(db, inv)
    db.commit()
    from app.models.investimento_saldo_diario import InvestimentoSaldoDiario

    snap = db.scalars(select(InvestimentoSaldoDiario)).one()
    assert (snap.valor_centavos, snap.liquido_centavos) == (50_000, 46_000)


# --- painel de cartões ------------------------------------------------------------------------


def test_cartoes_compras_mes_ano_futuras_e_limite(db, usuario):
    from app.services.dashboard import montar_cartoes
    from app.services.periodo import hoje_sp

    _bank, credit = _contas(db, usuario.id)  # CREDIT saldo −5_000 → fatura atual 5_000
    db.add(
        Cartao(
            conta_id=credit.id,
            credit_limit_centavos=100_000,
            available_credit_limit_centavos=80_000,
        )
    )
    db.commit()
    repo = TransacaoRepository(db, usuario.id)
    agora = datetime.now(UTC)
    hoje = hoje_sp()
    _tx(repo, credit, "mes", 3_000, quando=agora)  # DEBIT com amount positivo (Pluggy)
    repo.create(
        conta_id=credit.id,
        pluggy_transaction_id="mes-debit",
        date=agora,
        amount_centavos=2_000,
        currency_code="BRL",
        type="DEBIT",
        status="POSTED",
    )
    repo.create(
        conta_id=credit.id,
        pluggy_transaction_id="parcela-futura",
        date=agora + timedelta(days=40),
        amount_centavos=7_000,
        currency_code="BRL",
        type="DEBIT",
        status="POSTED",
    )
    repo.create(
        conta_id=credit.id,
        pluggy_transaction_id="pgto",
        date=agora,
        amount_centavos=-9_999,
        currency_code="BRL",
        type="DEBIT",
        status="POSTED",
        eh_transferencia=True,  # pagamento de fatura não é compra
    )
    if hoje.month > 1:  # compra de um mês anterior do mesmo ano: entra só no total do ano
        repo.create(
            conta_id=credit.id,
            pluggy_transaction_id="antes",
            # Último dia do mês anterior no fuso SP (12h UTC = 9h SP), não derivado do UTC.
            date=datetime(hoje.year, hoje.month, 1, 12, tzinfo=UTC) - timedelta(days=1),
            amount_centavos=4_000,
            currency_code="BRL",
            type="DEBIT",
            status="POSTED",
        )

    r = montar_cartoes(db, usuario.id)

    (c,) = r.cartoes
    assert c.limite_centavos == 100_000 and c.disponivel_centavos == 80_000
    assert c.fatura_atual_centavos == 5_000
    assert c.proximas_centavos == 7_000
    # `_tx` com valor positivo vira CREDIT (estorno) e não conta; só o DEBIT de 2_000 é compra.
    assert c.compras_mes_centavos == 2_000
    ano = 2_000 + (4_000 if hoje.month > 1 else 0)
    assert r.total_ano_centavos == ano
    assert r.media_mes_centavos == round(ano / hoje.month)
    assert r.compras_mes_centavos == 2_000 and r.proximas_centavos == 7_000


def test_cartoes_vazio_e_isolado(db, usuario):
    from app.services.dashboard import montar_cartoes

    outro = _usuario(db, "outro-cartao@mango.test")
    _contas(db, outro.id)  # o cartão é do outro
    r = montar_cartoes(db, usuario.id)
    assert r.cartoes == [] and r.total_ano_centavos == 0


def test_pagamento_de_fatura_pela_categoria_efetiva_fica_fora_mesmo_sem_flag(db, usuario):
    """Regra/override que diz "pagamento de fatura" tira a transação das somas na hora, sem
    esperar o pós-sync marcar `eh_transferencia` — senão o gasto do cartão conta duas vezes."""
    for cid in ["05010000", "05100000", "07010000"]:
        db.add(Categoria(pluggy_id=cid, description=cid))
    bank, _ = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "vivo", -12_000, cat="07010000")
    por_regra = _tx(repo, bank, "boleto-fatura", -30_000, cat="05010000")
    repo.update(por_regra, categoria_regra_id="05100000")

    d = montar_dashboard(db, usuario.id, *mes_corrente())
    assert d.saidas_centavos == 12_000
    assert {g.categoria_id: g.total_centavos for g in d.gasto_por_categoria} == {"07010000": 12_000}


def test_visao_caixa_troca_compras_do_cartao_pelo_pagamento_da_fatura(db, usuario):
    """Competência: compras no cartão, sem pagamento de fatura. Caixa: só o que saiu da conta —
    pagamento de fatura entra (inclusive o que o banco chamou de boleto, pareado com o cartão) e
    as compras/estornos do cartão saem. Transferência entre contas próprias fica fora nas duas."""
    for cid in ["04020000", "05010000", "05100000", "07010000"]:
        db.add(Categoria(pluggy_id=cid, description=cid))
    bank, credit = _contas(db, usuario.id)
    repo = TransacaoRepository(db, usuario.id)
    _tx(repo, bank, "sal", 850_000)
    _tx(repo, bank, "pix", -12_000, cat="07010000")
    _tx(repo, bank, "pgto", -30_000, cat="05100000", eh=True)
    _tx(repo, bank, "propria", -40_000, cat="04020000", eh=True)
    compra = _tx(repo, credit, "compra", 20_000, cat="07010000")
    repo.update(compra, type="DEBIT")  # cartão: compra DEBIT com amount positivo (Pluggy)
    recebido = _tx(repo, credit, "recebido", -5_000, cat="05010000", eh=True)
    repo.update(recebido, type="CREDIT")
    boleto = _tx(repo, bank, "boleto", -5_000, cat="05010000", eh=True)
    repo.update(boleto, contraparte_id=recebido.id)
    repo.update(recebido, contraparte_id=boleto.id)

    comp = montar_dashboard(db, usuario.id, *mes_corrente())
    assert comp.entradas_centavos == 850_000
    assert comp.saidas_centavos == 32_000  # pix + compra no cartão
    assert {g.categoria_id: g.total_centavos for g in comp.gasto_por_categoria} == {
        "07010000": 32_000
    }

    caixa = montar_dashboard(db, usuario.id, *mes_corrente(), visao="caixa")
    assert caixa.entradas_centavos == 850_000
    assert caixa.saidas_centavos == 47_000  # pix + fatura + boleto pareado com o cartão
    assert {g.categoria_id: g.total_centavos for g in caixa.gasto_por_categoria} == {
        "05100000": 35_000,
        "07010000": 12_000,
    }
    serie = montar_series(db, usuario.id, *mes_corrente(), "mensal", "caixa")
    assert sum(b.saidas_centavos for b in serie.buckets) == 47_000

    # Lista "todos os lançamentos" do período (natureza=None, modal do calendário): mesmo recorte.
    def pids(visao):
        lancs = lancamentos_da_analise(
            db, usuario.id, None, mes_corrente(), FiltroLancamentos(), visao
        )
        ids = [x.transacao_id for x in lancs]
        return set(db.scalars(select(Transacao.pluggy_transaction_id).where(Transacao.id.in_(ids))))

    assert pids("competencia") == {"sal", "pix", "compra"}
    assert pids("caixa") == {"sal", "pix", "pgto", "boleto"}
