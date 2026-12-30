"""Cliente HTTP do Pluggy — paginação por cursor do /v2/transactions (sem rede).

Regressão: o `next` do v2 vem relativo e só-query (`?accountId=…&after=…`), sem o path.
O cursor tem de preservar `/v2/transactions`; se cair na raiz, o Pluggy responde 403 e o
sync inteiro quebra (só dispara com >1 página de transações).
"""

from datetime import UTC, date, datetime

import httpx
import pytest

from app.pluggy.client import PluggyClient, PluggyError


def _client(handler) -> PluggyClient:
    c = PluggyClient("cid", "secret", base_url="https://api.pluggy.ai")
    c._api_key = "fake"  # pula o POST /auth
    c._http = httpx.Client(base_url=c._base_url, transport=httpx.MockTransport(handler))
    return c


def test_cursor_segue_next_query_relativo():
    paginas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paginas.append(request.url.path)
        if request.url.path != "/v2/transactions":  # raiz → como o Pluggy real: 403
            return httpx.Response(403, json={"message": "forbidden"})
        if "after" not in request.url.params:
            return httpx.Response(
                200, json={"results": [{"id": "a"}], "next": "?accountId=acc-1&after=CURSOR"}
            )
        return httpx.Response(200, json={"results": [{"id": "b"}], "next": None})

    with _client(handler) as c:
        txs = c.transacoes("acc-1")

    assert [t["id"] for t in txs] == ["a", "b"]
    assert paginas == ["/v2/transactions", "/v2/transactions"]  # nunca a raiz


def test_transacoes_janela_usa_dateFrom_nao_from():
    """Regressão: v2 rejeita `from` (HTTP 400). A janela incremental tem de ir em `dateFrom`."""
    params_vistos: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        params_vistos.update(request.url.params)
        return httpx.Response(200, json={"results": [], "next": None})

    with _client(handler) as c:
        c.transacoes("acc-1", desde=date(2026, 6, 10))

    assert params_vistos.get("dateFrom") == "2026-06-10"
    assert "from" not in params_vistos  # o param que dava 400


def test_consultas_por_criacao_e_ids_nao_usam_dateFrom():
    consultas = []

    def handler(request: httpx.Request) -> httpx.Response:
        consultas.append(dict(request.url.params))
        return httpx.Response(200, json={"results": [], "next": None})

    with _client(handler) as c:
        c.transacoes_criadas("acc-1", datetime(2026, 6, 10, tzinfo=UTC))
        c.transacoes_ids("acc-1", ["a", "b"])

    assert consultas == [
        {"accountId": "acc-1", "createdAtFrom": "2026-06-10T00:00:00.000Z"},
        {"accountId": "acc-1", "ids": "a,b"},
    ]


def test_resposta_sem_next_nao_pode_provar_ausencia():
    with _client(lambda _: httpx.Response(200, json={"results": []})) as c:
        with pytest.raises(PluggyError, match="paginação incompleta"):
            c.transacoes_ids("acc-1", ["a"])


def test_cursor_nao_pode_sair_da_api():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"results": [], "next": "https://outro.test/v2/transactions"}
        )

    with _client(handler) as c:
        with pytest.raises(PluggyError, match="cursor fora da API"):
            c.transacoes("acc-1")
