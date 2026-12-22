# Atendimento e agendamento pelo WhatsApp com IA (n8n)

Fluxos n8n prontos para uma clínica (ou qualquer negócio com horário marcado) atender pelo WhatsApp: a IA tira dúvidas consultando uma planilha e agenda, remarca e cancela no Google Agenda. Lembretes automáticos saem 24 h e 2 h antes.

Foi pensado para ser **replicável**: para um novo cliente você edita só o nó **Configuração** e troca as credenciais. Nada de programação no dia a dia.

![Fluxo de atendimento no n8n](docs/fluxo-atendimento.png)

## O que vem no repositório

| Arquivo | O que faz |
|---|---|
| `workflows/1-atendimento-whatsapp-ia.json` | Recebe mensagens da API oficial do WhatsApp, responde com IA, consulta a planilha e mexe na agenda |
| `workflows/2-lembretes-de-consulta.json` | A cada 15 min envia lembretes de 24 h e 2 h com modelo aprovado pela Meta |
| `workflows/3-demonstracao-sem-credenciais.json` | Roda uma conversa completa sem nenhuma chave, para avaliar o fluxo em 1 minuto |
| `build.py` | Gera os três JSON a partir de código (facilita revisar mudanças) |

## Como o atendimento funciona

```
WhatsApp (Cloud API) ──► Webhook ──► Configuração ──► Extrair mensagem (valida assinatura)
                                                         │
                                         Ignorar mensagens repetidas
                                                         │
                                 É texto? ──não──► "Por enquanto só leio texto"
                                     │ sim
                         Está com atendente humano? ──sim──► silêncio
                                     │ não
                          Agente de atendimento (Claude)
                          ├─ Consultar informações   (Google Sheets: preços, convênios, regras)
                          ├─ Ver horários livres     (Google Agenda)
                          ├─ Agendar / Buscar / Remarcar / Cancelar consulta (Google Agenda)
                          └─ Transferir para atendente (marca na planilha e pausa a IA)
                                     │
                          Enviar resposta no WhatsApp (com novas tentativas)
```

Cuidados que costumam faltar em fluxos feitos às pressas:

- **Assinatura da Meta validada** (`X-Hub-Signature-256`): requisições falsas são recusadas.
- **Mensagens repetidas ignoradas**: a Meta reenvia webhooks; sem isso o cliente recebe a mesma resposta duas vezes.
- **IA que não inventa**: preços, convênios e regras vêm só da planilha. Fora dela, a IA transfere para a equipe.
- **IA que se identifica**: o prompt proíbe fingir ser uma pessoa.
- **Humano no controle**: ao transferir, a IA fica em silêncio para aquele cliente até a equipe liberar na planilha.
- **Regra das 24 h do WhatsApp**: lembretes usam modelo aprovado, que é o único jeito de escrever fora dessa janela.
- **Lembrete sem duplicar**: cada consulta cai em exatamente uma janela de 15 min.
- **Tudo no nome do cliente**: conta da Meta, planilha, agenda e n8n ficam com quem contrata.

## Testar em 1 minuto (sem credenciais)

1. Importe `workflows/3-demonstracao-sem-credenciais.json` no n8n (menu **⋯ › Import from File**). Testado no n8n 1.123.
2. Clique em **Execute workflow**.

![Resultado da demonstração no n8n](docs/demo-resultado.png)

A conversa de exemplo mostra: dúvida de convênio e preço respondida pela planilha, uma mensagem duplicada ignorada, agendamento num horário livre, remarcação e transferência para atendente. Na demonstração a planilha e a agenda ficam em memória e um agente simulado substitui a IA; no fluxo real esse papel é do Claude com as ferramentas do Google.

## Colocar em produção

1. **Planilha Google** com duas abas:
   - `Informações`: colunas livres, por exemplo `assunto | resposta` (serviços, preços, convênios, endereço, regras).
   - `Atendimento humano`: colunas `telefone | nome | status | motivo | desde`. Para devolver o cliente à IA, apague a linha ou troque o `status`.
2. **Google Agenda** da clínica (pode ser a `primary` da conta).
3. **WhatsApp Cloud API** (Meta for Developers) com o número da clínica:
   - Webhook: `https://SEU-N8N/webhook/whatsapp`, campo `messages`, com o mesmo token de verificação configurado na Meta.
   - Modelo `lembrete_consulta` aprovado, com 3 variáveis: nome, data e hora.
4. No n8n:
   - Importe os fluxos 1 e 2 e edite o nó **Configuração** (nome, `whatsapp_phone_number_id`, `planilha_id`, `agenda_id`, duração e horário).
   - Credenciais: Google Sheets e Google Calendar (OAuth2), Anthropic, e um **Header Auth** com `Authorization: Bearer <token da Meta>`.
   - Variáveis de ambiente: `APP_SECRET=<app secret da Meta>` e `NODE_FUNCTION_ALLOW_BUILTIN=crypto` (para validar a assinatura).
   - Ative os dois fluxos.

Custos de uso (mensagens da Meta, IA e servidor do n8n) ficam com o cliente.

## Replicar para outra clínica

Duplique os fluxos, troque o nó **Configuração** e as credenciais, e crie a planilha a partir de uma cópia da anterior. Leva minutos.

---

Feito por Rafael Costa Silva · Rotina Zero
