# AGENTS.md — api-microdata

API + ETL que substituem o `oraculum`. Extrai do ERP **Microdata** (`DBMicrodata_DGB`, SQL Server
on-prem, **somente leitura**), monta warehouse no **Postgres local** e publica agregados no **Neon**,
onde o `dgbcomex` (Next.js) lê.

```
ERP DBMicrodata_DGB ──ETL──▶ Postgres local (raw/core/marts/etl) ──publicar-neon──▶ Neon (marts.*)
                                    ▲                                                    ▲
                                    └──────────── API FastAPI ────────────────────────────┘
```

## Antes de começar

| Se você quer… | Leia |
|---------------|------|
| Rodar a API | [`docs/arquitetura/46-runbook-operacao-e-cutover.md`](docs/arquitetura/46-runbook-operacao-e-cutover.md) |
| Saber o que cada rota devolve | [`docs/arquitetura/44-contratos-api-oraculum.md`](docs/arquitetura/44-contratos-api-oraculum.md) |
| Entender a arquitetura | [`docs/arquitetura/43-arquitetura-alvo-api.md`](docs/arquitetura/43-arquitetura-alvo-api.md) |
| Modelo de dados do ERP | [`docs/estudo/README.md`](docs/estudo/README.md) (42 estudos por assunto) |
| Clientes + último faturamento (CRM) | [`docs/crm-clientes-importacao.md`](docs/crm-clientes-importacao.md) |
| Importação/COMEX, fiscal, faturamento | estudos 29 (faturamento/NF), 38 (COMEX/DI), 18/35 (fiscal/SPED) |

> `docs/estudo/` é a fonte da verdade sobre o ERP: nomes de tabela, colunas, PKs, domínios de status
> e armadilhas, tudo levantado do banco real. **Consulte o estudo do módulo antes de escrever SQL.**

## Regras de acesso ao ERP (não negociáveis)

1. **Somente leitura.** Todo acesso passa por `app/src/db/erp.py` (`query`, `scalar`,
   `ultimo_resultado`), que roda `assert_read_only()`: só `SELECT`/`WITH` e procedures whitelistadas
   em `PROCEDURES_SOMENTE_LEITURA` são aceitos. Nunca abra conexão paralela com `pyodbc` por fora.
2. **Nada de DDL/DML no ERP.** `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE` nesses bancos
   exigem autorização explícita e backup prévio — ver `AGENTS.md` do repositório `dgbcomex`.
3. **Não conecte o Next.js direto no SQL Server.** O `dgbcomex` consome o ERP **só** via esta API.
4. **Schema é `dbo`.** Todas as tabelas do ERP estão em `dbo` (não existe `raw.*` no SQL Server —
   `raw`/`core` são schemas do Postgres do warehouse).
5. Segredos ficam em `app/.env` (`DB_SERVER`, `DB_DATABASE`, `DB_USERNAME`, `DB_PASSWORD`,
   `JWT_SECRET`, `NEON_*`). Nunca commitar `.env`.

## Valide o SQL em Python antes de expor na API

Não existe motivo para o ciclo "commit → reiniciar serviço → testar no app". As credenciais do ERP
já estão no `.env` do `app/` e o `erp.query()` funciona localmente:

```powershell
cd M:\dev\api-microdata\app
```

```python
# _tmp_check.py  (script descartável — apague depois)
from src.db import erp

SQL = "select top 5 c.Codigo_Cliente, c.CGC_Cliente from dbo.Clientes_Principal c"
for linha in erp.query(SQL, ()):
    print(linha)
```

```powershell
python _tmp_check.py
```

E para testar o endpoint inteiro sem HTTP/reinício:

```python
from src.api.routers.clientes import listar_clientes
resposta = listar_clientes(busca=None, pagina=1, por_pagina=0, usuario=None)
print(resposta["paginacao"], len(resposta["itens"]))
```

Requisitos: `pyodbc` + ODBC Driver 18 for SQL Server (a máquina de dev já tem).

## Convenções ao criar/alterar rotas

- Router em `app/src/api/routers/<assunto>.py`, registrado em `src/api/main.py`.
- Auth: dependência de escopo (`exigir_escopo(ESCOPO_FATURAMENTO)`, `ESCOPO_FINANCEIRO`, …).
  A auth é **falha fechada**: sem usuário no Neon tudo responde `401`.
- Resposta em snake_case, com `paginacao` quando a lista pode crescer. `por_pagina = 0` deve
  devolver **tudo** — é assim que o importador do `dgbcomex` deduplica a carteira.
- Erros de uma consulta secundária (enriquecimento) **não** podem derrubar a listagem principal:
  isole em `try/except` e devolva o motivo num campo próprio (ex.: `erro_faturamento`).
- `pyodbc` devolve `Decimal` e `datetime`; converta valores monetários com `float()` antes de
  devolver JSON.
- Documente cada rota nova em `docs/arquitetura/44-contratos-api-oraculum.md` e, se criar uma
  consulta com regra de negócio relevante, crie um doc próprio em `docs/` (modelo:
  `docs/crm-clientes-importacao.md`) com tabelas, colunas, junções, filtros e armadilhas.

## Armadilhas conhecidas do ERP (já pagas com bug)

- `Fat_Pedido.Cliente` guarda **CNPJ** (= `Clientes_Principal.CGC_Cliente`). Neste ERP
  `Codigo_Cliente` e `CGC_Cliente` são idênticos (0 divergências em 1.394 clientes), mas o vínculo
  fiscal documentado é `CGC_Cliente`.
- `Fat_Itens_Pedido` **não tem** `Nr_Nota`: junte por `(Empresa, Pedido)`.
- 64% das linhas de `Fat_Itens_Pedido` têm `Cod_Produto` vazio (composição `100% POLIESTER` e cor
  `VJA`). Filtrar `Cod_Produto <> ''` é obrigatório para listar produtos.
- `Fat_Pedido` tem PK `(Empresa, Pedido)` com `Pedido char(6)` **próprio do faturamento**; a carteira
  (`Car_Pedido`) usa `char(8)`. A ponte é `Fat_Pedido.Nosso_Pedido` — nunca assuma igualdade.
- `TOP N` com `ORDER BY Cliente` trunca a lista em ordem alfabética e "desaparece" com clientes do
  fim da carteira. Para "último por cliente" use `ROW_NUMBER() OVER (PARTITION BY ...)`.
- `FOR XML PATH` / `STRING_AGG` / `OUTER APPLY` já deram erro neste ERP em consultas de agregação:
  prefira devolver uma linha por item e agregar em Python (volumes são pequenos).
- `Fat_Pedido`: `Flag_Emitido='1'` (NF emitida) e `Ent_Sai='S'` (saída) são os filtros de venda.
  `Ent_Sai='E'` é devolução.

## Rodando e reiniciando

```powershell
cd M:\dev\api-microdata
cmd /c rodar-api.bat     # sobe (porta 58245) ou avisa que já está no ar
cmd /c parar-api.bat     # derruba
cmd /c reiniciar-api.bat # reinicia — necessário após alterar código do router
```

A porta **58244** é do `oraculum` legado: não tocar.

## Commits

Mensagem no estilo `tipo(escopo): descrição` em português (`fix(clientes): ...`,
`feat(wms): ...`, `docs(...)`). Commitar e dar push em `main` ao concluir a entrega, com a suíte
verde (`python -m pytest` quando houver testes do módulo tocado).
