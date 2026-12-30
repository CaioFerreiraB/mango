import { Check, Coins, CreditCard, Link2, Repeat, Users, X } from "lucide-react"
import { useState } from "react"
import { Link } from "react-router"
import { toast } from "sonner"

import { DivisaoDetalheDialog } from "@/components/divisoes/divisao-detalhe-dialog"
import { EscolhaReajuste } from "@/components/divisoes/escolha-reajuste"
import { NovaDivisaoWizard } from "@/components/divisoes/nova-divisao-wizard"
import { AssinaturaSelect } from "@/components/transacoes/assinatura-select"
import { DespesaFixaSelect } from "@/components/transacoes/despesa-fixa-select"
import { CampoCategoria } from "@/components/transacoes/campo-categoria"
import { StatusBadge } from "@/components/transacoes/status-badge"
import { Valor } from "@/components/common/valor"
import { Button } from "@/components/ui/button"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import {
  Drawer,
  DrawerContent,
  DrawerDescription,
  DrawerFooter,
  DrawerHeader,
  DrawerTitle,
} from "@/components/ui/drawer"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { useIsMobile } from "@/hooks/use-mobile"
import { useAssinaturas } from "@/lib/api/assinaturas"
import { useContas } from "@/lib/api/contas"
import { useMe } from "@/lib/api/auth"
import {
  useDefinirVinculo,
  useDivisoes,
  type DivisaoDespesa,
} from "@/lib/api/divisoes"
import { usePerfil } from "@/lib/api/perfil"
import {
  descricaoBanco,
  descricaoExibida,
  useAtualizarTransacao,
  useProventosSugeridos,
  valorEfetivoCentavos,
  type Transacao,
} from "@/lib/api/transacoes"
import { sugerir } from "@/lib/assinatura-sugestao"
import {
  formatBRL,
  formatDate,
  formatDateTime,
  formatMoeda,
} from "@/lib/format"
import { outrosDaDivisao } from "@/lib/divisao-partes"
import { estadoRevisao } from "@/lib/revisao"

/** Sem isto o último campo do bottom sheet fica sob a barra de gestos. */
const SAFE_AREA_BOTTOM = "env(safe-area-inset-bottom)"

/** Painel de detalhe + edição estreita de uma transação (§4.5). Drawer flutuante à direita no
 *  desktop, bottom sheet no mobile. */
export function TransacaoDetalhe({
  transacao,
  onOpenChange,
  ocultarLinkFatura = false,
}: {
  transacao: Transacao | null
  onOpenChange: (aberto: boolean) => void
  /** Esconde o botão "Ir para a fatura" (ex.: já estamos na página da fatura). */
  ocultarLinkFatura?: boolean
}) {
  const atualizar = useAtualizarTransacao()
  const contas = useContas()
  const perfil = usePerfil() // corte da revisão (§4.3)
  // `direction` é comportamento do vaul (eixo da animação e do arraste), não dá para resolver por
  // CSS. Ao contrário da bottom nav, aqui o hook pode ser usado: o drawer nasce fechado, então o
  // `false` do primeiro paint não pisca nada.
  const isMobile = useIsMobile()
  const t = transacao
  // Só com transação: com o drawer fechado não há data para comparar (e `estadoRevisao` não tem
  // o que fazer com string vazia).
  const revisao = t
    ? estadoRevisao(t.revisada, t.date, perfil.data?.revisao_desde)
    : "pendente"
  const conta = contas.data?.find((c) => c.id === t?.conta_id)
  const contaNome = conta
    ? (conta.marketing_name ?? conta.nome ?? conta.pluggy_account_id)
    : null
  return (
    <Drawer
      direction={isMobile ? "bottom" : "right"}
      open={t !== null}
      onOpenChange={onOpenChange}
    >
      <DrawerContent
        className="gap-0 overflow-hidden data-[vaul-drawer-direction=bottom]:max-h-[85svh] data-[vaul-drawer-direction=right]:inset-y-2 data-[vaul-drawer-direction=right]:right-2 data-[vaul-drawer-direction=right]:rounded-[1.75rem] data-[vaul-drawer-direction=right]:sm:max-w-md"
        style={{ paddingBottom: isMobile ? SAFE_AREA_BOTTOM : undefined }}
      >
        {t ? (
          // A rolagem é deste wrapper, nunca do DrawerContent: o vaul põe nele um ::after de
          // `height: 200%` logo abaixo do painel (cobre o fundo enquanto se arrasta) e, com o
          // eixo vertical rolável, esse pseudo-elemento vira 2× de vazio rolável no bottom sheet.
          <div className="flex min-h-0 flex-1 flex-col overflow-x-hidden overflow-y-auto">
            {/* O respiro generoso do valor é do painel lateral; no bottom sheet ele empurraria os
                campos para fora da dobra. */}
            <DrawerHeader className="items-center gap-1.5 pt-6 pb-8 text-center group-data-[vaul-drawer-direction=right]/drawer-content:pt-20 group-data-[vaul-drawer-direction=right]/drawer-content:pb-12 md:text-center">
              <span className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                {t.type === "CREDIT" ? "Entrada" : "Saída"}
              </span>
              <DrawerTitle className="text-3xl font-semibold tracking-tight">
                <Valor
                  centavos={valorEfetivoCentavos(t)}
                  sinal
                  neutro
                  className="font-bold"
                />
              </DrawerTitle>
              <DrawerDescription className="sr-only">
                {`${descricaoExibida(t) ?? "Transação"} · ${formatDateTime(t.date)}`}
              </DrawerDescription>
              <StatusBadge
                estado={revisao}
                ignoradaUsuario={t.ignorada_usuario}
                ausenteNaPluggy={t.ausente_na_pluggy}
              />
            </DrawerHeader>

            <div className="space-y-5 px-4 pb-6">
              {/* Detalhes — tabela sem bordas, rótulo à esquerda / valor à direita. */}
              <dl className="text-sm">
                {t.currency_code !== "BRL" ? (
                  <Linha rotulo="Valor original">
                    {formatMoeda(t.amount_centavos, t.currency_code)}
                  </Linha>
                ) : null}
                {/* Com descrição própria, o texto do banco deixa de ser o título — vale mostrá-lo. */}
                {t.descricao_usuario && descricaoBanco(t) ? (
                  <Linha rotulo="Descrição do banco">{descricaoBanco(t)}</Linha>
                ) : null}
                <Linha rotulo="Data">{formatDateTime(t.date)}</Linha>
                {contaNome ? <Linha rotulo="Conta">{contaNome}</Linha> : null}
                {t.merchant_nome ? (
                  <Linha rotulo="Estabelecimento">{t.merchant_nome}</Linha>
                ) : null}
                {t.installment_number && t.total_installments ? (
                  <Linha rotulo="Parcela">
                    {t.installment_number}/{t.total_installments}
                  </Linha>
                ) : null}
                {t.status === "PENDING" ? (
                  <Linha rotulo="Situação">Em processamento</Linha>
                ) : null}
              </dl>

              <CampoCategoria key={`cat-${t.id}`} transacao={t} />

              <TextosUsuario key={`texto-${t.id}`} transacao={t} />

              {t.ausente_na_pluggy ? (
                <Alert>
                  <AlertTitle>Ausente na Pluggy</AlertTitle>
                  <AlertDescription>
                    Este lançamento pendente não foi mais devolvido pelo banco.
                    Ele não entra nos totais; se reaparecer, será restaurado
                    automaticamente.
                  </AlertDescription>
                </Alert>
              ) : null}

              <div className="space-y-3 rounded-lg border p-3">
                <div className="space-y-1">
                  <label className="flex items-center justify-between gap-2 text-sm">
                    Ignorar transação
                    <Switch
                      checked={t.ignorada_usuario}
                      disabled={atualizar.isPending}
                      onCheckedChange={(c) =>
                        atualizar.mutate(
                          { id: t.id, patch: { ignorada_usuario: c } },
                          {
                            onSuccess: () => onOpenChange(false),
                            onError: (err) => toast.error(err.message),
                          }
                        )
                      }
                    />
                  </label>
                  <p className="text-xs text-muted-foreground">
                    Exclui dos totais e da lista padrão. Você pode restaurar em
                    Excluídas.
                  </p>
                </div>
                <div className="space-y-1">
                  <label className="flex items-center justify-between gap-2 text-sm">
                    Transação revisada
                    <Switch
                      checked={t.revisada}
                      onCheckedChange={(c) =>
                        atualizar.mutate({ id: t.id, patch: { revisada: c } })
                      }
                    />
                  </label>
                  {revisao === "ignorado" ? (
                    <p className="text-xs text-muted-foreground">
                      Anterior à data de início da revisão, então não entra na
                      fila — mas você ainda pode marcá-la como revisada.
                    </p>
                  ) : null}
                </div>
                <label className="flex items-center justify-between gap-2 text-sm">
                  É transferência interna
                  <Switch
                    checked={t.eh_transferencia}
                    onCheckedChange={(c) =>
                      atualizar.mutate({
                        id: t.id,
                        patch: { eh_transferencia: c },
                      })
                    }
                  />
                </label>
                <AssinaturaCampo key={t.id} transacao={t} />
                {t.type === "DEBIT" || t.despesa_fixa_id != null ? (
                  <DespesaFixaCampo key={`df-${t.id}`} transacao={t} />
                ) : null}
                <DivisaoCampo key={`div-${t.id}`} transacao={t} />
                {t.type === "CREDIT" ? (
                  <ProventoCampo key={`prov-${t.id}`} transacao={t} />
                ) : null}
              </div>

              {t.contraparte_id ? (
                <p className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Link2 className="size-4" aria-hidden />
                  Pareada como transferência entre suas contas.
                </p>
              ) : null}
            </div>

            {t.bill_id && !ocultarLinkFatura ? (
              <DrawerFooter>
                <Button asChild variant="outline">
                  <Link to={`/faturas/${t.bill_id}`}>
                    <CreditCard className="size-4" aria-hidden />
                    Ir para a fatura
                  </Link>
                </Button>
              </DrawerFooter>
            ) : null}
          </div>
        ) : null}
      </DrawerContent>
    </Drawer>
  )
}

/** Descrição própria + observações do usuário (§4.5). A do banco é reescrita a cada sync, então
 *  estes textos são campos à parte. Rascunho local com commit em blur (e Enter, na descrição): o
 *  resto do drawer salva na hora, um botão "Salvar" só para estes dois destoaria. `key` por
 *  transação reseta o rascunho ao trocar de linha. */
function TextosUsuario({ transacao }: { transacao: Transacao }) {
  const atualizar = useAtualizarTransacao()
  const [descricao, setDescricao] = useState(transacao.descricao_usuario ?? "")
  const [observacoes, setObservacoes] = useState(transacao.observacoes ?? "")

  /** Só faz PATCH se o texto realmente mudou — senão abrir e fechar o drawer já salvaria. */
  const salvar = (
    campo: "descricao_usuario" | "observacoes",
    valor: string
  ) => {
    const limpo = valor.trim()
    if (limpo === (transacao[campo] ?? "")) return
    atualizar.mutate(
      { id: transacao.id, patch: { [campo]: limpo || null } },
      { onError: (err) => toast.error(err.message) }
    )
  }

  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <Label htmlFor="descricao-usuario">Minha descrição</Label>
        <Input
          id="descricao-usuario"
          value={descricao}
          maxLength={255}
          placeholder="O que foi essa transação?"
          onChange={(e) => setDescricao(e.target.value)}
          onBlur={() => salvar("descricao_usuario", descricao)}
          onKeyDown={(e) => {
            if (e.key === "Enter") e.currentTarget.blur()
          }}
        />
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="observacoes">Observações</Label>
        <Textarea
          id="observacoes"
          value={observacoes}
          maxLength={2000}
          placeholder="Opcional"
          onChange={(e) => setObservacoes(e.target.value)}
          onBlur={() => salvar("observacoes", observacoes)}
        />
      </div>
    </div>
  )
}

/** Switch "é assinatura?" + combobox (§4.7). Ligar revela o seletor; escolher vincula (o backend
 *  aprende o nome como alias); desligar limpa o vínculo. `key={t.id}` reseta o estado por transação. */
function AssinaturaCampo({ transacao }: { transacao: Transacao }) {
  const atualizar = useAtualizarTransacao()
  const assinaturas = useAssinaturas()
  const [mostrar, setMostrar] = useState(transacao.assinatura_id != null)
  const vinculada = transacao.assinatura_id != null

  // Sugestão por semelhança de nome (§4.7): só para saída ainda sem vínculo e não rejeitada.
  const sugestao =
    !vinculada &&
    !transacao.nao_e_assinatura &&
    transacao.type === "DEBIT" &&
    !transacao.eh_transferencia
      ? sugerir(
          transacao.merchant_nome ?? transacao.description,
          assinaturas.data ?? []
        )
      : null

  return (
    <div className="space-y-2">
      <label className="flex items-center justify-between gap-2 text-sm">
        É uma assinatura
        <Switch
          checked={vinculada || mostrar}
          onCheckedChange={(c) => {
            setMostrar(c)
            if (!c && vinculada)
              atualizar.mutate({
                id: transacao.id,
                patch: { assinatura_id: null },
              })
          }}
        />
      </label>
      {sugestao && !mostrar ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-muted/50 p-2 text-xs">
          <span className="flex items-center gap-1 text-muted-foreground">
            <Repeat className="size-3.5 shrink-0" aria-hidden />
            Parece a assinatura{" "}
            <span className="font-medium text-foreground">{sugestao.nome}</span>
          </span>
          <div className="flex gap-1">
            <Button
              size="xs"
              variant="secondary"
              disabled={atualizar.isPending}
              onClick={() =>
                atualizar.mutate(
                  { id: transacao.id, patch: { assinatura_id: sugestao.id } },
                  {
                    onSuccess: () =>
                      toast.success(`Vinculada a ${sugestao.nome}.`),
                    onError: (err) => toast.error(err.message),
                  }
                )
              }
            >
              <Check className="size-3.5" /> Confirmar
            </Button>
            <Button
              size="xs"
              variant="ghost"
              disabled={atualizar.isPending}
              onClick={() =>
                atualizar.mutate(
                  { id: transacao.id, patch: { nao_e_assinatura: true } },
                  {
                    onSuccess: () => toast.success("Ok, não é assinatura."),
                    onError: (err) => toast.error(err.message),
                  }
                )
              }
            >
              <X className="size-3.5" /> Rejeitar
            </Button>
          </div>
        </div>
      ) : null}
      {vinculada || mostrar ? (
        <AssinaturaSelect
          value={transacao.assinatura_id ?? null}
          onChange={(v) =>
            atualizar.mutate({ id: transacao.id, patch: { assinatura_id: v } })
          }
        />
      ) : null}
    </div>
  )
}

/** Switch "é uma despesa fixa?" + combobox. Escolher vincula e marca como pago o vencimento em
 *  aberto mais antigo da despesa; desligar desvincula e reabre esse vencimento. */
function DespesaFixaCampo({ transacao }: { transacao: Transacao }) {
  const atualizar = useAtualizarTransacao()
  const [mostrar, setMostrar] = useState(transacao.despesa_fixa_id != null)
  const vinculada = transacao.despesa_fixa_id != null
  const salvar = (despesa_fixa_id: number | null, msg: string) =>
    atualizar.mutate(
      { id: transacao.id, patch: { despesa_fixa_id } },
      {
        onSuccess: () => toast.success(msg),
        onError: (err) => toast.error(err.message),
      }
    )

  return (
    <div className="space-y-2">
      <label className="flex items-center justify-between gap-2 text-sm">
        É uma despesa fixa
        <Switch
          checked={vinculada || mostrar}
          disabled={atualizar.isPending}
          onCheckedChange={(c) => {
            setMostrar(c)
            if (!c && vinculada)
              salvar(
                null,
                "Desvinculada; o vencimento voltou a ficar em aberto."
              )
          }}
        />
      </label>
      {vinculada || mostrar ? (
        <>
          <DespesaFixaSelect
            value={transacao.despesa_fixa_id ?? null}
            disabled={atualizar.isPending}
            onChange={(v) =>
              salvar(v, "Vinculada: vencimento marcado como pago.")
            }
          />
          {!vinculada ? (
            <p className="text-xs text-muted-foreground">
              Paga o vencimento em aberto mais antigo da despesa.
            </p>
          ) : null}
        </>
      ) : null}
    </div>
  )
}

/** Compra dividida (RF01): vinculada mostra o que conta no orçamento (transação − parte dos
 *  outros); sem vínculo, cria uma divisão a partir desta saída ou usa uma divisão já paga por ele
 *  sem transação — se o valor for outro, escolhe manter ou reajustar. Só saídas que não são
 *  transferência. */
function DivisaoCampo({ transacao }: { transacao: Transacao }) {
  const vinculo = useDefinirVinculo()
  const me = useMe()
  const elegivel = transacao.type === "DEBIT" && !transacao.eh_transferencia
  const existentes = useDivisoes(
    "sem_transacao",
    elegivel && !transacao.divisao
  )
  const [verId, setVerId] = useState<number | null>(null)
  const [diferente, setDiferente] = useState<DivisaoDespesa | null>(null)
  const [reajustar, setReajustar] = useState(false)
  const divisao = transacao.divisao
  const valorTx = Math.abs(valorEfetivoCentavos(transacao))
  const vincular = (id: number, reajusta: boolean) =>
    vinculo.mutate(
      {
        id,
        vinculo: {
          transacao_id: transacao.id,
          sem_transacao: false,
          reajustar: reajusta,
        },
      },
      {
        onSuccess: () => {
          toast.success(
            reajusta ? "Divisão vinculada e reajustada." : "Divisão vinculada."
          )
          setDiferente(null)
        },
        onError: (err) => toast.error(err.message),
      }
    )

  if (divisao) {
    return (
      <div className="space-y-2">
        <div className="flex items-start justify-between gap-2 text-sm">
          <span className="flex items-start gap-1.5">
            <Users
              className="mt-0.5 size-4 shrink-0 text-muted-foreground"
              aria-hidden
            />
            <span>
              Compra dividida
              <span className="block text-xs text-muted-foreground">
                {valorTx === divisao.valor_total_centavos ? (
                  <>
                    Sua parte {formatBRL(divisao.minha_parte_centavos)} de{" "}
                    {formatBRL(divisao.valor_total_centavos)} — é o que conta no
                    orçamento.
                  </>
                ) : (
                  <>
                    Divisão de {formatBRL(divisao.valor_total_centavos)} numa
                    transação de {formatBRL(valorTx)}. No orçamento:{" "}
                    {formatBRL(valorTx)} − {formatBRL(divisao.outros_centavos)}{" "}
                    da parte dos outros ={" "}
                    <span className="font-medium text-foreground">
                      {formatBRL(divisao.minha_parte_centavos)}
                    </span>
                    .
                  </>
                )}
              </span>
            </span>
          </span>
        </div>
        <div className="flex gap-1">
          <Button
            size="xs"
            variant="secondary"
            onClick={() => setVerId(divisao.id)}
          >
            Ver divisão
          </Button>
          <Button
            size="xs"
            variant="ghost"
            disabled={vinculo.isPending}
            onClick={() =>
              vinculo.mutate(
                { id: divisao.id, vinculo: { sem_transacao: false } },
                {
                  onSuccess: () =>
                    toast.success(
                      "Desvinculada. A divisão ficou pendente de transação."
                    ),
                  onError: (err) => toast.error(err.message),
                }
              )
            }
          >
            Desvincular
          </Button>
        </div>
        {verId !== null ? (
          <DivisaoDetalheDialog id={verId} onClose={() => setVerId(null)} />
        ) : null}
      </div>
    )
  }
  if (!elegivel) return null
  const opcoes = existentes.data ?? []
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2 text-sm">
        Compra dividida
        <NovaDivisaoWizard
          transacao={transacao}
          trigger={
            <Button size="xs" variant="secondary">
              <Users className="size-3.5" aria-hidden /> Dividir
            </Button>
          }
        />
      </div>
      {diferente ? (
        <div className="space-y-2">
          <EscolhaReajuste
            totalDivisao={diferente.valor_total_centavos}
            valorTransacao={valorTx}
            outros={outrosDaDivisao(diferente)}
            podeReajustar={me.data?.id === diferente.criado_por_usuario_id}
            reajustar={reajustar}
            onChange={setReajustar}
          />
          <div className="flex gap-1">
            <Button
              size="xs"
              disabled={vinculo.isPending}
              onClick={() => vincular(diferente.id, reajustar)}
            >
              Vincular
            </Button>
            <Button
              size="xs"
              variant="ghost"
              onClick={() => setDiferente(null)}
            >
              Voltar
            </Button>
          </div>
        </div>
      ) : opcoes.length > 0 ? (
        <Select
          value=""
          disabled={vinculo.isPending}
          onValueChange={(v) => {
            const d = opcoes.find((o) => o.id === Number(v))
            if (!d) return
            if (d.valor_total_centavos === valorTx) vincular(d.id, false)
            else {
              setReajustar(false)
              setDiferente(d)
            }
          }}
        >
          <SelectTrigger
            size="sm"
            className="w-full"
            aria-label="Usar divisão existente"
          >
            <SelectValue placeholder="Ou usar uma divisão sem transação" />
          </SelectTrigger>
          <SelectContent>
            {opcoes.map((d) => (
              <SelectItem key={d.id} value={String(d.id)}>
                {d.descricao || "Sem descrição"} ·{" "}
                {formatBRL(d.valor_total_centavos)} · {formatDate(d.data)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : null}
    </div>
  )
}

/** Vínculo com um provento de investimento (§4.9): só p/ entradas (CREDIT). Sugere por valor+data
 *  (como a assinatura) e permite desvincular. `key={prov-t.id}` reseta o estado por transação. */
function ProventoCampo({ transacao }: { transacao: Transacao }) {
  const atualizar = useAtualizarTransacao()
  const vinculado = transacao.investimento_transacao_id != null
  const sugestoes = useProventosSugeridos(transacao.id, !vinculado)
  const candidato = sugestoes.data?.[0]

  if (vinculado) {
    return (
      <div className="flex items-center justify-between gap-2 text-sm">
        <span className="flex items-center gap-1.5 text-muted-foreground">
          <Coins className="size-4 shrink-0" aria-hidden />
          Provento de investimento
        </span>
        <Button
          size="xs"
          variant="ghost"
          disabled={atualizar.isPending}
          onClick={() =>
            atualizar.mutate(
              { id: transacao.id, patch: { investimento_transacao_id: null } },
              {
                onSuccess: () => toast.success("Vínculo removido."),
                onError: (err) => toast.error(err.message),
              }
            )
          }
        >
          Desvincular
        </Button>
      </div>
    )
  }
  if (!candidato) return null
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md bg-muted/50 p-2 text-xs">
      <span className="flex items-center gap-1 text-muted-foreground">
        <Coins className="size-3.5 shrink-0" aria-hidden />
        Parece um provento de investimento
      </span>
      <Button
        size="xs"
        variant="secondary"
        disabled={atualizar.isPending}
        onClick={() =>
          atualizar.mutate(
            {
              id: transacao.id,
              patch: { investimento_transacao_id: candidato.id },
            },
            {
              onSuccess: () => toast.success("Provento vinculado."),
              onError: (err) => toast.error(err.message),
            }
          )
        }
      >
        <Check className="size-3.5" /> Vincular
      </Button>
    </div>
  )
}

function Linha({
  rotulo,
  children,
}: {
  rotulo: string
  children: React.ReactNode
}) {
  return (
    <div className="flex items-start justify-between gap-4 py-2 first:pt-0">
      <dt className="shrink-0 text-muted-foreground">{rotulo}</dt>
      <dd className="min-w-0 text-right font-medium break-words">{children}</dd>
    </div>
  )
}
