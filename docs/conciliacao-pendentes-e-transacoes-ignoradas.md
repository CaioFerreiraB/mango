# Spec: lançamentos pendentes e transações ignoradas

Status: aprovado e implementado. Validação local em SQLite, build/lint do frontend e fluxo
Playwright com cinco transações simuladas concluídos. A suíte HTTP com `TestClient` roda neste
ambiente; a validação PostgreSQL fica a cargo do CI.

## Problema e evidência

Uma receita bancária futura pode chegar como `PENDING` e depois como `POSTED`. Hoje o mango
identifica a transação pelo `id` da Pluggy e faz upsert; também soma `PENDING` de contas `BANK`
nos valores realizados. O sync incremental usa `dateFrom` e não trata remoções. Assim, quando a
Pluggy substitui um ID por outro, a cópia antiga pode permanecer e as duas receitas podem contar.
O banco local deste checkout não contém transações: o caso concreto ainda não foi verificado.

A [Pluggy descreve `PENDING` e `POSTED`](https://docs.pluggy.ai/en/reference/transaction/transactions-retrieve)
e informa que tenta conservar o mesmo ID na liquidação. Se não consegue conciliar, pode remover
o ID anterior e criar outro; os webhooks `transactions/deleted`, `updated` e `created` informam
essas mudanças ([guia de sincronização](https://docs.pluggy.ai/en/docs/products/transactions)).
`providerId` só existe em conexões Open Finance; `providerCode` depende do conector. Nenhum dos
dois é uma chave universal de vínculo. A [listagem v2](https://docs.pluggy.ai/en/reference/transaction/transactions-list-by-cursor)
aceita `accountId` + até 500 `ids` e, em requisição separada, `createdAtFrom`. Este último encontra
transações criadas recentemente mesmo que sua `date` seja antiga.

## Decisões de produto

1. `PENDING` de conta `BANK` é previsão/em processamento, não receita ou despesa realizada.
   Continua visível com seu status onde a tela permite ver a data. `PENDING` de cartão `CREDIT`
   conserva a regra atual de compras por competência.
2. O mango não fará vínculo automático por valor, texto ou proximidade de datas. Duas receitas
   legítimas podem ter esses mesmos campos. Mesmo `providerId` só servirá para diagnóstico nesta
   entrega. Quando o ID é igual, o upsert atual já faz o vínculo seguro.
3. Uma transação importada pode ser ignorada pelo usuário, inclusive uma `POSTED`. Ignorar é
   reversível, sobrevive ao re-sync e exclui a linha de receitas, despesas, orçamentos, análises,
   fila de revisão e listagens padrão. O valor real da conta fornecido pelo banco não muda.
4. Um `PENDING` bancário sem vínculos locais que desapareceu da Pluggy pode ser marcado como
   **ausente na origem**.
   A linha e seus ajustes locais são preservados para auditoria; ela sai das listagens padrão e
   cálculos. Se o mesmo ID reaparecer, essa marca automática é limpa. A escolha manual de ignorar
   permanece independente. Ausência em uma consulta parcial por data nunca é prova de remoção.
5. Se a Pluggy ainda devolver os dois IDs, ambos ficam registrados e o `POSTED` será a única
   receita realizada. O usuário poderá ignorar o `PENDING` se quiser limpar também a listagem.

## Contrato e fluxo implementados

- Migração: adicionar `ignorada_usuario` e `ausente_na_pluggy`, booleanos com padrão falso.
  O upsert protege a primeira; somente o sync altera a segunda. Não há exclusão física.
- API: `PATCH /api/transacoes/{id}` aceita `ignorada_usuario: boolean` com posse validada;
  `GET /api/transacoes` ganha `exibicao=ativas|excluidas|todas` (padrão `ativas`).
  `GET /api/transacoes/{id}` continua acessível para restaurar a escolha. A resposta informa
  os dois motivos separadamente. Ignorar uma linha usada em divisão, despesa fixa, provento ou
  pareamento de transferência requer antes desvinculá-la; o PATCH retorna conflito claro.
- Sync por conta: manter a busca por `dateFrom`, acrescentar `createdAtFrom` desde o último sync
  com pequena sobreposição e deduplicar por ID antes do upsert. Reconsultar os IDs locais
  `PENDING` de conta `BANK` por `accountId` + `ids`, em lotes de até 500 e **sem `dateFrom`**.
  Atualizar status/dados dos IDs devolvidos; marcar como ausentes apenas os não devolvidos após
  resposta completa e bem-sucedida. Erro, paginação incompleta ou conta não atualizada não
  altera a marca. Reaparecimento limpa a marca. Linhas com divisão, despesa fixa, provento ou
  pareamento de transferência não são ocultadas automaticamente: permanecem visíveis para que o
  usuário confira a origem e desfaça o vínculo antes de ignorá-las.
- Consultas: um predicado compartilhado de visibilidade evita divergência entre lista, MCP,
  revisão, dashboard, análises, orçamento, detecção de assinaturas e sugestões de vínculo.
  Um predicado de realizado adicional exclui `BANK/PENDING` dos valores financeiros.
  A reconstrução de saldo diário usa apenas lançamentos bancários `POSTED` presentes na origem;
  ignorar manualmente uma movimentação real não altera a série de saldo bancário.
- UI: ação **Ignorar transação** e **Restaurar transação** no detalhe, com explicação do efeito;
  filtro **Excluídas** na lista e indicação distinta para ausência na Pluggy. Atualizar as
  consultas em cache e os tipos gerados a partir do OpenAPI. A mesma ação deve estar disponível
  na ferramenta MCP de atualização de transações.

## Critérios de aceite

1. Mesmo ID `PENDING` → `POSTED`: uma linha, status atualizado, ajustes locais preservados.
2. ID pendente sem vínculos removido e novo ID lançado: após sync completo, antiga marcada
   ausente; somente o novo crédito conta como receita. O mesmo sync repetido não muda o resultado.
3. Dois IDs ainda presentes na Pluggy: nenhuma união automática; só a receita `POSTED` conta.
4. Dois salários legítimos de mesmo valor/data/descrição: ambos `POSTED` continuam contando.
5. Pendência fora de `dateFrom`, lançamento novo com data retroativa, API indisponível e retorno
   parcial: nenhum falso apagamento; novo lançamento é encontrado por `createdAtFrom`.
6. Ignorar/restaurar é reversível, isolado por usuário, persiste no re-sync e atualiza todos os
   totais sem alterar o saldo bancário. Vínculos que exigem desvinculação retornam conflito e
   não são desativados em silêncio pelo sync.
7. Conta `CREDIT/PENDING` mantém as somas de compras previstas por competência. Versões SQLite
   e PostgreSQL dos testes de sync, API e agregação passam; frontend compila e mantém navegação
   por teclado e rótulos acessíveis.

## Entrega e limite

Migração/modelo/API, sync, consultas e UI implementados; verificar os cenários acima com
fixtures locais sem rede. A rotina por consulta funciona também no desktop, onde não há endpoint
público para webhook. Webhooks para atualização de **todas** as transações e conciliação entre
reconexões de contas ficam fora desta entrega. Se uma amostra real mostrar dois lançamentos
`POSTED` ativos na própria Pluggy, esta spec exige revisão: não há chave comprovadamente segura
para mesclá-los automaticamente.
