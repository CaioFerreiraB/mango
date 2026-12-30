import { Search, SlidersHorizontal } from "lucide-react"
import { useState } from "react"
import { useSearchParams } from "react-router"

import { EmptyState } from "@/components/common/empty-state"
import { PageHeader } from "@/components/common/page-header"
import { CategoriaSelect } from "@/components/transacoes/categoria-select"
import { TransacoesTabela } from "@/components/transacoes/transacoes-tabela"
import { SyncButton } from "@/components/sync-button"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Pagination,
  PaginationContent,
  PaginationEllipsis,
  PaginationItem,
  PaginationLink,
  PaginationNext,
  PaginationPrevious,
} from "@/components/ui/pagination"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import { useAssinaturas } from "@/lib/api/assinaturas"
import { useContas } from "@/lib/api/contas"
import { useTransacoes } from "@/lib/api/transacoes"

const TAMANHOS = [25, 50, 100, 200] // teto do backend: 200
const CHAVE_TAMANHO = "mango:transacoes-por-pagina"
const TODAS = "__todas__"
const QUALQUER = "__qualquer__"
const SEM = "__sem__"

/** Números de página a exibir (1-based), com "gap" (…) nos vãos. Sempre 1, atual±1 e a última. */
function janelaPaginas(atual: number, total: number): (number | "gap")[] {
  const alvos = new Set([1, total, atual, atual - 1, atual + 1])
  const visiveis = [...alvos]
    .filter((p) => p >= 1 && p <= total)
    .sort((a, b) => a - b)
  const saida: (number | "gap")[] = []
  let anterior = 0
  for (const p of visiveis) {
    if (p - anterior > 1) saida.push("gap")
    saida.push(p)
    anterior = p
  }
  return saida
}

/**
 * Listagem de transações: busca, filtros e paginação, todos em estado local (a URL só semeia o
 * estado inicial, para não quebrar link salvo). Dois filtros nascem LIGADOS — ocultar pagamentos
 * de fatura (§4.4) e ocultar lançamentos futuros (§4.2) —, então o badge de "Mais filtros" conta
 * desvios do padrão, e não filtros ativos.
 */
export function TransacoesPage() {
  const [params] = useSearchParams()
  const [busca, setBusca] = useState(params.get("busca") ?? "")
  const [contaId, setContaId] = useState<number | null>(
    params.get("conta_id") ? Number(params.get("conta_id")) : null
  )
  const [categoriaId, setCategoriaId] = useState<string | null>(
    params.get("categoria_id")
  )
  const [tipo, setTipo] = useState<"DEBIT" | "CREDIT" | null>(null)
  // `revisada=false` é o link antigo (§4.3, antes da data de corte) — continua entrando aqui para
  // não quebrar link salvo ou favoritado.
  const [soNaoRevisadas, setSoNaoRevisadas] = useState(
    params.get("pendente") === "true" || params.get("revisada") === "false"
  )
  const [transf, setTransf] = useState<"todas" | "ocultar" | "so">("todas")
  // Nascem LIGADOS (§4.2/§4.4): a listagem é a tela do "o que eu gastei", e o pagamento da fatura
  // (que só quita compras já listadas) e as parcelas dos meses que ainda não chegaram empurram o
  // presente para baixo. Quem precisa do quadro completo desliga no popover.
  const [ocultarPagFatura, setOcultarPagFatura] = useState(true)
  const [ocultarFuturas, setOcultarFuturas] = useState(true)
  const [exibicao, setExibicao] = useState<"ativas" | "excluidas" | "todas">(
    "ativas"
  )
  // "__todas__" · "__qualquer__" (com assinatura) · "__sem__" (sem) · id da assinatura.
  const [assinaturaFiltro, setAssinaturaFiltro] = useState(TODAS)
  // Divididas = transações vinculadas a uma divisão + parcelas de divisão sem transação sua.
  const [divisao, setDivisao] = useState<"todas" | "divididas" | "nao">("todas")
  const [page, setPage] = useState(0)
  // Lembrado neste navegador (como a visão do dashboard).
  const [porPagina, setPorPagina] = useState(() => {
    try {
      const v = Number(localStorage.getItem(CHAVE_TAMANHO))
      return TAMANHOS.includes(v) ? v : 25
    } catch {
      return 25
    }
  })
  const trocarPorPagina = (v: number) => {
    setPorPagina(v)
    setPage(0)
    try {
      localStorage.setItem(CHAVE_TAMANHO, String(v))
    } catch {
      // armazenamento bloqueado (aba privada): vale só nesta visita
    }
  }
  // A busca global navega para `/transacoes?busca=` com a tela já aberta (instância mantida): o
  // termo novo da URL substitui o campo e volta à 1ª página.
  const buscaUrl = params.get("busca") ?? ""
  const [buscaUrlVista, setBuscaUrlVista] = useState(buscaUrl)
  if (buscaUrl !== buscaUrlVista) {
    setBuscaUrlVista(buscaUrl)
    setBusca(buscaUrl)
    setPage(0)
  }

  const contas = useContas()
  const assinaturas = useAssinaturas()

  function reset<T>(setter: (v: T) => void) {
    return (v: T) => {
      setter(v)
      setPage(0)
    }
  }

  const assinaturaId = /^\d+$/.test(assinaturaFiltro)
    ? Number(assinaturaFiltro)
    : undefined
  const temAssinatura =
    assinaturaFiltro === QUALQUER
      ? true
      : assinaturaFiltro === SEM
        ? false
        : undefined

  const listagem = useTransacoes({
    busca: busca || undefined,
    conta_id: contaId ?? undefined,
    categoria_id: categoriaId ?? undefined,
    tipo: tipo ?? undefined,
    pendente_revisao: soNaoRevisadas ? true : undefined,
    eh_transferencia:
      transf === "ocultar" ? false : transf === "so" ? true : undefined,
    ocultar_pagamento_fatura: ocultarPagFatura || undefined,
    ocultar_futuras: ocultarFuturas || undefined,
    exibicao,
    assinatura_id: assinaturaId,
    tem_assinatura: temAssinatura,
    tem_divisao:
      divisao === "divididas" ? true : divisao === "nao" ? false : undefined,
    limit: porPagina,
    offset: page * porPagina,
  })

  // Conta DESVIOS do padrão, não filtros ligados: os dois "ocultar" nascem ligados, então o badge
  // aparece justamente quando você os desliga e a listagem passa a mostrar mais do que o normal.
  const filtrosAvancados =
    (tipo !== null ? 1 : 0) +
    (transf !== "todas" ? 1 : 0) +
    (assinaturaFiltro !== TODAS ? 1 : 0) +
    (divisao !== "todas" ? 1 : 0) +
    (ocultarPagFatura ? 0 : 1) +
    (ocultarFuturas ? 0 : 1) +
    (exibicao === "ativas" ? 0 : 1)

  const total = listagem.data?.total ?? 0
  const paginas = Math.max(1, Math.ceil(total / porPagina))
  const paginaAtual = page + 1

  return (
    <div className="space-y-6">
      <PageHeader
        titulo="Transações"
        descricao="Tudo o que o Open Finance importou. Revise, categorize e marque transferências."
        acoes={<SyncButton />}
      />

      <div className="space-y-2">
        <div className="flex items-center gap-3">
          <div className="relative flex-1">
            <Search
              className="absolute top-2.5 left-2.5 size-4 text-muted-foreground"
              aria-hidden
            />
            <Input
              placeholder="Buscar descrição ou estabelecimento"
              value={busca}
              onChange={(e) => reset(setBusca)(e.target.value)}
              className="h-9 w-full pl-8"
            />
          </div>
          <label className="hidden shrink-0 items-center gap-2 text-sm text-muted-foreground sm:flex">
            <Switch
              checked={soNaoRevisadas}
              onCheckedChange={(c) => reset(setSoNaoRevisadas)(c)}
            />
            Só pendentes
          </label>
          <Popover>
            <PopoverTrigger asChild>
              <Button variant="outline" size="sm" className="shrink-0">
                <SlidersHorizontal className="size-4" />
                Mais filtros
                {filtrosAvancados > 0 ? (
                  <Badge variant="secondary" className="px-1.5">
                    {filtrosAvancados}
                  </Badge>
                ) : null}
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-72 space-y-3">
              <label className="flex items-center justify-between gap-2 text-sm sm:hidden">
                Só pendentes
                <Switch
                  checked={soNaoRevisadas}
                  onCheckedChange={(c) => reset(setSoNaoRevisadas)(c)}
                />
              </label>
              <label className="flex items-center justify-between gap-2 text-sm">
                Ocultar pagamentos de fatura
                <Switch
                  checked={ocultarPagFatura}
                  onCheckedChange={reset(setOcultarPagFatura)}
                />
              </label>
              <div className="space-y-1">
                <label className="flex items-center justify-between gap-2 text-sm">
                  Ocultar lançamentos futuros
                  <Switch
                    aria-describedby="ajuda-ocultar-futuras"
                    checked={ocultarFuturas}
                    onCheckedChange={reset(setOcultarFuturas)}
                  />
                </label>
                <p
                  id="ajuda-ocultar-futuras"
                  className="text-xs text-muted-foreground"
                >
                  Parcelas e agendamentos com data depois de hoje.
                </p>
              </div>
              <div className="space-y-1.5">
                <Label>Tipo</Label>
                <Select
                  value={tipo ?? TODAS}
                  onValueChange={(v) =>
                    reset(setTipo)(
                      v === TODAS ? null : (v as "DEBIT" | "CREDIT")
                    )
                  }
                >
                  <SelectTrigger size="sm" className="w-full">
                    <SelectValue placeholder="Tipo" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={TODAS}>Entradas e saídas</SelectItem>
                    <SelectItem value="CREDIT">Só entradas</SelectItem>
                    <SelectItem value="DEBIT">Só saídas</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label>Exibição</Label>
                <Select
                  value={exibicao}
                  onValueChange={(v) => {
                    reset(setExibicao)(v as typeof exibicao)
                    if (v === "excluidas") {
                      setOcultarFuturas(false)
                      setOcultarPagFatura(false)
                      setSoNaoRevisadas(false)
                    }
                  }}
                >
                  <SelectTrigger
                    size="sm"
                    className="w-full"
                    aria-label="Exibição"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectGroup>
                      <SelectItem value="ativas">Ativas</SelectItem>
                      <SelectItem value="excluidas">Excluídas</SelectItem>
                      <SelectItem value="todas">Todas</SelectItem>
                    </SelectGroup>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label>Transferências</Label>
                <Select
                  value={transf}
                  onValueChange={(v) => reset(setTransf)(v as typeof transf)}
                >
                  <SelectTrigger size="sm" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="todas">Com transferências</SelectItem>
                    <SelectItem value="ocultar">
                      Ocultar transferências
                    </SelectItem>
                    <SelectItem value="so">Só transferências</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label>Assinatura</Label>
                <Select
                  value={assinaturaFiltro}
                  onValueChange={reset(setAssinaturaFiltro)}
                >
                  <SelectTrigger size="sm" className="w-full">
                    <SelectValue placeholder="Assinatura" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={TODAS}>Todas</SelectItem>
                    <SelectItem value={QUALQUER}>
                      Qualquer assinatura
                    </SelectItem>
                    <SelectItem value={SEM}>Sem assinatura</SelectItem>
                    {(assinaturas.data ?? []).map((a) => (
                      <SelectItem key={a.id} value={String(a.id)}>
                        {a.nome}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label>Divisão</Label>
                <Select
                  value={divisao}
                  onValueChange={(v) => reset(setDivisao)(v as typeof divisao)}
                >
                  <SelectTrigger size="sm" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="todas">Divididas ou não</SelectItem>
                    <SelectItem value="divididas">Só divididas</SelectItem>
                    <SelectItem value="nao">Sem divisão</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </PopoverContent>
          </Popover>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <Select
            value={contaId === null ? TODAS : String(contaId)}
            onValueChange={(v) =>
              reset(setContaId)(v === TODAS ? null : Number(v))
            }
          >
            <SelectTrigger size="sm" className="w-full">
              <SelectValue placeholder="Conta" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={TODAS}>Todas as contas</SelectItem>
              {(contas.data ?? []).map((c) => (
                <SelectItem key={c.id} value={String(c.id)}>
                  {c.marketing_name ?? c.nome ?? c.pluggy_account_id}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <CategoriaSelect
            className="w-full"
            incluirTodas
            value={categoriaId}
            onChange={reset(setCategoriaId)}
          />
        </div>
      </div>

      {listagem.isError ? (
        <EmptyState title="Não foi possível carregar as transações" />
      ) : listagem.isLoading ? (
        <Skeleton className="h-72 w-full" />
      ) : total === 0 ? (
        <EmptyState
          icon={Search}
          title="Nenhuma transação encontrada"
          description="Ajuste os filtros ou atualize a conexão para importar novas transações."
        >
          <SyncButton />
        </EmptyState>
      ) : (
        <>
          {/* Em cima: total, tamanho da página e as páginas; embaixo, as páginas de novo (quem
              chegou ao fim da lista não precisa voltar ao topo). */}
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <span>
                {total} transaç{total === 1 ? "ão" : "ões"}
              </span>
              <Select
                value={String(porPagina)}
                onValueChange={(v) => trocarPorPagina(Number(v))}
              >
                <SelectTrigger
                  size="sm"
                  className="w-auto"
                  aria-label="Transações por página"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {TAMANHOS.map((n) => (
                    <SelectItem key={n} value={String(n)}>
                      {n} por página
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <BarraPaginas
              paginaAtual={paginaAtual}
              paginas={paginas}
              onPagina={(p) => setPage(p - 1)}
            />
          </div>
          <TransacoesTabela
            items={listagem.data!.items}
            abrirId={Number(params.get("id")) || null}
          />
          <div className="flex justify-end">
            <BarraPaginas
              paginaAtual={paginaAtual}
              paginas={paginas}
              onPagina={(p) => {
                setPage(p - 1)
                // Trocar de página pelo rodapé volta ao começo da lista nova.
                window.scrollTo({ top: 0 })
              }}
            />
          </div>
        </>
      )}
    </div>
  )
}

/** Anterior · 1 … atual±1 … última · Próxima. Some com uma página só. */
function BarraPaginas({
  paginaAtual,
  paginas,
  onPagina,
}: {
  paginaAtual: number
  paginas: number
  onPagina: (pagina: number) => void
}) {
  if (paginas <= 1) return null
  return (
    <Pagination className="mx-0 w-auto">
      <PaginationContent>
        <PaginationItem>
          <PaginationPrevious
            href="#"
            text="Anterior"
            aria-disabled={paginaAtual <= 1}
            className={paginaAtual <= 1 ? "pointer-events-none opacity-50" : ""}
            onClick={(e) => {
              e.preventDefault()
              if (paginaAtual > 1) onPagina(paginaAtual - 1)
            }}
          />
        </PaginationItem>
        {janelaPaginas(paginaAtual, paginas).map((p, i) =>
          p === "gap" ? (
            <PaginationItem key={`gap-${i}`}>
              <PaginationEllipsis />
            </PaginationItem>
          ) : (
            <PaginationItem key={p}>
              <PaginationLink
                href="#"
                isActive={p === paginaAtual}
                onClick={(e) => {
                  e.preventDefault()
                  onPagina(p)
                }}
              >
                {p}
              </PaginationLink>
            </PaginationItem>
          )
        )}
        <PaginationItem>
          <PaginationNext
            href="#"
            text="Próxima"
            aria-disabled={paginaAtual >= paginas}
            className={
              paginaAtual >= paginas ? "pointer-events-none opacity-50" : ""
            }
            onClick={(e) => {
              e.preventDefault()
              if (paginaAtual < paginas) onPagina(paginaAtual + 1)
            }}
          />
        </PaginationItem>
      </PaginationContent>
    </Pagination>
  )
}
