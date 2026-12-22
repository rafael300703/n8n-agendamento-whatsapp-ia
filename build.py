"""Gera os fluxos n8n (JSON importável) do projeto.

Rodar: python3 build.py  -> escreve workflows/*.json
Manter os fluxos como código facilita revisar diferenças no Git.
"""
import json
import uuid
from pathlib import Path

OUT = Path(__file__).parent / "workflows"
OUT.mkdir(exist_ok=True)


def node(name, type_, version, pos, params, **extra):
    n = {
        "parameters": params,
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{type_}:{name}")),
        "name": name,
        "type": type_,
        "typeVersion": version,
        "position": list(pos),
    }
    n.update(extra)
    return n


def sticky(name, pos, content, w=420, h=240, color=None):
    p = {"content": content, "width": w, "height": h}
    if color:
        p["color"] = color
    return node(name, "n8n-nodes-base.stickyNote", 1, pos, p)


def main_conn(*pairs):
    """pairs: (origem, destino) ou (origem, destino, índice_saida)."""
    conns = {}
    for p in pairs:
        src, dst = p[0], p[1]
        out = p[2] if len(p) > 2 else 0
        lst = conns.setdefault(src, {}).setdefault("main", [])
        while len(lst) <= out:
            lst.append([])
        lst[out].append({"node": dst, "type": "main", "index": 0})
    return conns


def ai_conn(conns, src, dst, kind):
    conns.setdefault(src, {}).setdefault(kind, [[]])[0].append({"node": dst, "type": kind, "index": 0})


def workflow(name, nodes, connections):
    return {
        "name": name,
        "nodes": nodes,
        "connections": connections,
        "settings": {"executionOrder": "v1", "timezone": "America/Sao_Paulo"},
        "pinData": {},
        "meta": {"templateCredsSetupCompleted": False},
        "tags": [],
    }


CONFIG_FIELDS = [
    ("nome_negocio", "Clínica Sorriso (exemplo)"),
    ("whatsapp_phone_number_id", "SEU_PHONE_NUMBER_ID"),
    ("planilha_id", "ID_DA_PLANILHA_GOOGLE"),
    ("agenda_id", "primary"),
    ("duracao_consulta_min", 30),
    ("horario_atendimento", "seg a sex, 8h às 18h"),
]


def config_node(pos):
    return node(
        "Configuração", "n8n-nodes-base.set", 3.4, pos,
        {
            "assignments": {
                "assignments": [
                    {"id": str(uuid.uuid4()), "name": k, "value": v,
                     "type": "number" if isinstance(v, int) else "string"}
                    for k, v in CONFIG_FIELDS
                ]
            },
            "includeOtherFields": True,
            "options": {},
        },
        notes="Único lugar a editar ao replicar para outro cliente.",
        notesInFlow=True,
    )


SYSTEM_PROMPT = """Você é o assistente virtual de {{ $('Configuração').item.json.nome_negocio }} no WhatsApp.
Data e hora atuais: {{ $now.setZone('America/Sao_Paulo').toFormat("cccc, dd/LL/yyyy HH:mm") }} (horário de Brasília).
Horário de atendimento: {{ $('Configuração').item.json.horario_atendimento }}. Cada consulta dura {{ $('Configuração').item.json.duracao_consulta_min }} minutos.

Regras:
- Você é um assistente virtual: se perguntarem, diga isso. Nunca finja ser uma pessoa.
- Preços, convênios, endereço e regras: responda SOMENTE com o que vier da ferramenta "Consultar informações". Se não estiver lá, diga que vai confirmar com a equipe e use "Transferir para atendente".
- Para agendar: confirme nome, serviço, data e horário; verifique a disponibilidade antes; só crie o evento depois que o cliente confirmar.
- No título do evento use "Consulta - <nome>"; na descrição inclua "Telefone: {{ $('Extrair mensagem').item.json.telefone }}".
- Remarcar ou cancelar: localize o evento pelo telefone na descrição antes de alterar.
- Reclamações, emergências, pagamentos ou pedido de falar com alguém: use "Transferir para atendente".
- Respostas curtas, cordiais, em português do Brasil, sem markdown."""


# ---------------------------------------------------------------- atendimento
def atendimento():
    n = []
    X = 0
    n.append(sticky("Sobre", (-80, -420), (
        "## Atendimento e agendamento pelo WhatsApp com IA\n"
        "Recebe mensagens da **API oficial do WhatsApp (Cloud API)**, responde dúvidas com base na planilha da clínica "
        "e agenda, remarca ou cancela no **Google Agenda**.\n\n"
        "**Para replicar:** edite só o nó *Configuração* e troque as credenciais (Google, Anthropic, WhatsApp)."
    ), w=560, h=200, color=5))

    n.append(node("Verificação da Meta (GET)", "n8n-nodes-base.webhook", 2.1, (X, -160),
                  {"path": "whatsapp", "responseMode": "responseNode", "options": {}},
                  webhookId=str(uuid.uuid5(uuid.NAMESPACE_URL, "wa-get"))))
    n.append(node("Devolver hub.challenge", "n8n-nodes-base.respondToWebhook", 1.4, (X + 240, -160),
                  {"respondWith": "text", "responseBody": "={{ $json.query['hub.challenge'] }}", "options": {}}))

    n.append(node("Mensagem do WhatsApp (POST)", "n8n-nodes-base.webhook", 2.1, (X, 120),
                  {"httpMethod": "POST", "path": "whatsapp", "options": {"rawBody": True}},
                  webhookId=str(uuid.uuid5(uuid.NAMESPACE_URL, "wa-post"))))
    n.append(config_node((X + 220, 120)))
    n.append(node("Extrair mensagem", "n8n-nodes-base.code", 2, (X + 440, 120), {
        "jsCode": """// Valida a assinatura da Meta (X-Hub-Signature-256) e extrai só mensagens de texto.
// Requer NODE_FUNCTION_ALLOW_BUILTIN=crypto e a variável APP_SECRET no ambiente do n8n.
const crypto = require('crypto');
const item = $input.first();
const secret = $env.APP_SECRET;
if (secret) {
  const raw = await this.helpers.getBinaryDataBuffer(0, 'data');
  const esperado = 'sha256=' + crypto.createHmac('sha256', secret).update(raw).digest('hex');
  const recebido = item.json.headers['x-hub-signature-256'] || '';
  const ok = recebido.length === esperado.length &&
    crypto.timingSafeEqual(Buffer.from(recebido), Buffer.from(esperado));
  if (!ok) throw new Error('Assinatura inválida: requisição ignorada');
}

const saida = [];
for (const entry of item.json.body?.entry ?? []) {
  for (const change of entry.changes ?? []) {
    const v = change.value ?? {};
    for (const m of v.messages ?? []) {           // status de entrega não tem "messages"
      saida.push({ json: {
        message_id: m.id,
        telefone: m.from,
        nome: v.contacts?.[0]?.profile?.name ?? '',
        tipo: m.type,
        texto: m.type === 'text' ? m.text.body.trim() : '',
      }});
    }
  }
}
return saida;"""}))
    n.append(node("Ignorar mensagens repetidas", "n8n-nodes-base.removeDuplicates", 2, (X + 660, 120), {
        "operation": "removeItemsSeenInPreviousExecutions",
        "logic": "removeItemsWithAlreadySeenKeyValues",
        "dedupeValue": "={{ $json.message_id }}",
        "options": {"historySize": 10000},
    }, notes="A Meta reenvia webhooks: sem isso a mesma mensagem seria respondida duas vezes.", notesInFlow=True))
    n.append(node("É texto?", "n8n-nodes-base.if", 2.2, (X + 880, 120), {
        "conditions": {
            "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
            "conditions": [{"id": str(uuid.uuid4()), "leftValue": "={{ $json.tipo }}", "rightValue": "text",
                            "operator": {"type": "string", "operation": "equals"}}],
            "combinator": "and",
        },
        "options": {},
    }))
    n.append(node("Responder: só texto", "n8n-nodes-base.set", 3.4, (X + 1100, 600), {
        "assignments": {"assignments": [{"id": str(uuid.uuid4()), "name": "output", "type": "string",
                                         "value": "Por enquanto eu só consigo ler mensagens de texto. Pode escrever sua dúvida?"}]},
        "includeOtherFields": True, "options": {}}))
    n.append(node("Está com atendente?", "n8n-nodes-base.googleSheets", 4.7, (X + 1100, 0), {
        "operation": "read",
        "documentId": {"__rl": True, "mode": "id", "value": "={{ $('Configuração').item.json.planilha_id }}"},
        "sheetName": {"__rl": True, "mode": "name", "value": "Atendimento humano"},
        "filtersUI": {"values": [{"lookupColumn": "telefone", "lookupValue": "={{ $('Extrair mensagem').item.json.telefone }}"}]},
        "options": {},
    }, alwaysOutputData=True, credentials={"googleSheetsOAuth2Api": {"id": "", "name": "Google Sheets"}}))
    n.append(node("Bot pausado?", "n8n-nodes-base.if", 2.2, (X + 1320, 0), {
        "conditions": {
            "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
            "conditions": [{"id": str(uuid.uuid4()), "leftValue": "={{ $json.status }}", "rightValue": "em atendimento",
                            "operator": {"type": "string", "operation": "equals"}}],
            "combinator": "and",
        },
        "options": {},
    }, notes="Enquanto um humano atende, a IA fica em silêncio.", notesInFlow=True))
    n.append(node("Silêncio (humano atendendo)", "n8n-nodes-base.noOp", 1, (X + 1900, -160), {}))

    n.append(node("Agente de atendimento", "@n8n/n8n-nodes-langchain.agent", 2.2, (X + 1900, 60), {
        "promptType": "define",
        "text": "={{ $('Extrair mensagem').item.json.texto }}",
        "options": {"systemMessage": "=" + SYSTEM_PROMPT, "maxIterations": 6},
    }))
    n.append(node("Claude", "@n8n/n8n-nodes-langchain.lmChatAnthropic", 1.3, (X + 1320, 340), {
        "model": {"__rl": True, "mode": "id", "value": "claude-haiku-5-5"},
        "options": {"temperature": 0.2, "maxTokensToSample": 500},
    }, credentials={"anthropicApi": {"id": "", "name": "Anthropic"}}))
    n.append(node("Memória por cliente", "@n8n/n8n-nodes-langchain.memoryBufferWindow", 1.3, (X + 1500, 340), {
        "sessionIdType": "customKey",
        "sessionKey": "={{ $('Extrair mensagem').item.json.telefone }}",
        "contextWindowLength": 12,
    }))
    gs = {"googleSheetsOAuth2Api": {"id": "", "name": "Google Sheets"}}
    gc = {"googleCalendarOAuth2Api": {"id": "", "name": "Google Calendar"}}
    cal = {"__rl": True, "mode": "id", "value": "={{ $('Configuração').item.json.agenda_id }}"}
    n.append(node("Consultar informações", "n8n-nodes-base.googleSheetsTool", 4.7, (X + 1680, 340), {
        "descriptionType": "manual",
        "toolDescription": "Lê a planilha da clínica: serviços, preços, convênios aceitos, endereço e regras. Use antes de responder qualquer dúvida sobre isso.",
        "documentId": {"__rl": True, "mode": "id", "value": "={{ $('Configuração').item.json.planilha_id }}"},
        "sheetName": {"__rl": True, "mode": "name", "value": "Informações"},
        "options": {},
    }, credentials=gs))
    n.append(node("Ver horários livres", "n8n-nodes-base.googleCalendarTool", 1.3, (X + 1860, 340), {
        "descriptionType": "manual",
        "toolDescription": "Mostra os horários OCUPADOS da agenda entre duas datas (ISO 8601, fuso -03:00). Livre = dentro do horário de atendimento e fora desses intervalos.",
        "resource": "calendar",
        "calendar": cal,
        "timeMin": "={{ $fromAI('inicio_busca', 'Início do período, ISO 8601 com -03:00', 'string') }}",
        "timeMax": "={{ $fromAI('fim_busca', 'Fim do período, ISO 8601 com -03:00', 'string') }}",
        "options": {"outputFormat": "bookedSlots", "timezone": {"__rl": True, "mode": "list", "value": "America/Sao_Paulo"}},
    }, credentials=gc))
    n.append(node("Agendar consulta", "n8n-nodes-base.googleCalendarTool", 1.3, (X + 2040, 340), {
        "descriptionType": "manual",
        "toolDescription": "Cria a consulta na agenda. Use só depois de verificar o horário e de o cliente confirmar.",
        "calendar": cal,
        "start": "={{ $fromAI('inicio', 'Início da consulta, ISO 8601 com -03:00', 'string') }}",
        "end": "={{ $fromAI('fim', 'Fim da consulta, ISO 8601 com -03:00', 'string') }}",
        "useDefaultReminders": False,
        "additionalFields": {
            "summary": "={{ $fromAI('titulo', 'Consulta - nome do cliente', 'string') }}",
            "description": "={{ $fromAI('descricao', 'Serviço e Telefone: <número do cliente>', 'string') }}",
        },
    }, credentials=gc))
    n.append(node("Buscar consultas do cliente", "n8n-nodes-base.googleCalendarTool", 1.3, (X + 2220, 340), {
        "descriptionType": "manual",
        "toolDescription": "Lista as próximas consultas que têm o telefone do cliente na descrição. Use antes de remarcar ou cancelar.",
        "operation": "getAll",
        "calendar": cal,
        "limit": 10,
        "timeMin": "={{ $now.toISO() }}",
        "timeMax": "={{ $now.plus({ days: 60 }).toISO() }}",
        "options": {"query": "={{ $('Extrair mensagem').item.json.telefone }}", "singleEvents": True, "orderBy": "startTime"},
    }, credentials=gc))
    n.append(node("Remarcar consulta", "n8n-nodes-base.googleCalendarTool", 1.3, (X + 2400, 340), {
        "descriptionType": "manual",
        "toolDescription": "Muda o horário de uma consulta existente (precisa do ID do evento).",
        "operation": "update",
        "calendar": cal,
        "eventId": "={{ $fromAI('evento_id', 'ID do evento a remarcar', 'string') }}",
        "useDefaultReminders": False,
        "updateFields": {
            "start": "={{ $fromAI('novo_inicio', 'Novo início, ISO 8601 com -03:00', 'string') }}",
            "end": "={{ $fromAI('novo_fim', 'Novo fim, ISO 8601 com -03:00', 'string') }}",
        },
    }, credentials=gc))
    n.append(node("Cancelar consulta", "n8n-nodes-base.googleCalendarTool", 1.3, (X + 2580, 340), {
        "descriptionType": "manual",
        "toolDescription": "Cancela uma consulta existente (precisa do ID do evento). Confirme com o cliente antes.",
        "operation": "delete",
        "calendar": cal,
        "eventId": "={{ $fromAI('evento_id', 'ID do evento a cancelar', 'string') }}",
        "options": {},
    }, credentials=gc))
    n.append(node("Transferir para atendente", "n8n-nodes-base.googleSheetsTool", 4.7, (X + 2760, 340), {
        "descriptionType": "manual",
        "toolDescription": "Passa a conversa para a equipe humana e pausa o assistente para este cliente. Informe o motivo.",
        "operation": "appendOrUpdate",
        "documentId": {"__rl": True, "mode": "id", "value": "={{ $('Configuração').item.json.planilha_id }}"},
        "sheetName": {"__rl": True, "mode": "name", "value": "Atendimento humano"},
        "columns": {
            "mappingMode": "defineBelow",
            "value": {
                "telefone": "={{ $('Extrair mensagem').item.json.telefone }}",
                "nome": "={{ $('Extrair mensagem').item.json.nome }}",
                "status": "em atendimento",
                "motivo": "={{ $fromAI('motivo', 'Motivo da transferência', 'string') }}",
                "desde": "={{ $now.toISO() }}",
            },
            "matchingColumns": ["telefone"],
            "schema": [{"id": c, "displayName": c, "required": False, "defaultMatch": False, "display": True,
                        "type": "string", "canBeUsedToMatch": True} for c in ["telefone", "nome", "status", "motivo", "desde"]],
        },
        "options": {},
    }, credentials=gs))

    n.append(node("Enviar resposta no WhatsApp", "n8n-nodes-base.httpRequest", 4.3, (X + 2400, 80), {
        "method": "POST",
        "url": "=https://graph.facebook.com/v21.0/{{ $('Configuração').item.json.whatsapp_phone_number_id }}/messages",
        "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "sendBody": True,
        "specifyBody": "json",
        "jsonBody": "={{ JSON.stringify({ messaging_product: 'whatsapp', to: $('Extrair mensagem').item.json.telefone, type: 'text', text: { body: $json.output } }) }}",
        "options": {"retry": {}},
    }, retryOnFail=True, maxTries=3, waitBetweenTries=2000,
        credentials={"httpHeaderAuth": {"id": "", "name": "WhatsApp Cloud API (Bearer)"}}))

    c = main_conn(
        ("Verificação da Meta (GET)", "Devolver hub.challenge"),
        ("Mensagem do WhatsApp (POST)", "Configuração"),
        ("Configuração", "Extrair mensagem"),
        ("Extrair mensagem", "Ignorar mensagens repetidas"),
        ("Ignorar mensagens repetidas", "É texto?"),
        ("É texto?", "Está com atendente?", 0),
        ("É texto?", "Responder: só texto", 1),
        ("Está com atendente?", "Bot pausado?"),
        ("Bot pausado?", "Silêncio (humano atendendo)", 0),
        ("Bot pausado?", "Agente de atendimento", 1),
        ("Agente de atendimento", "Enviar resposta no WhatsApp"),
        ("Responder: só texto", "Enviar resposta no WhatsApp"),
    )
    ai_conn(c, "Claude", "Agente de atendimento", "ai_languageModel")
    ai_conn(c, "Memória por cliente", "Agente de atendimento", "ai_memory")
    for t in ["Consultar informações", "Ver horários livres", "Agendar consulta", "Buscar consultas do cliente",
              "Remarcar consulta", "Cancelar consulta", "Transferir para atendente"]:
        ai_conn(c, t, "Agente de atendimento", "ai_tool")
    return workflow("Clínica | Atendimento e agendamento via WhatsApp (IA)", n, c)


# ---------------------------------------------------------------- lembretes
def lembretes():
    n = [
        sticky("Sobre", (-60, -300), (
            "## Lembretes automáticos\n"
            "A cada 15 minutos procura consultas que começam daqui a **24 h** e a **2 h** e envia um lembrete "
            "pelo WhatsApp com um **modelo aprovado pela Meta** (obrigatório fora da janela de 24 h).\n\n"
            "Cada consulta cai em uma única janela de 15 min, então ninguém recebe o mesmo lembrete duas vezes."
        ), w=520, h=220, color=5),
        node("A cada 15 minutos", "n8n-nodes-base.scheduleTrigger", 1.2, (0, 0),
             {"rule": {"interval": [{"field": "minutes", "minutesInterval": 15}]}}),
        config_node((220, 0)),
        node("Janelas de 24 h e 2 h", "n8n-nodes-base.code", 2, (440, 0), {"jsCode": """// Duas janelas de 15 min: consultas que começam daqui a 24 h e daqui a 2 h.
const agora = DateTime.now().setZone('America/Sao_Paulo').startOf('minute');
return [
  { antecedencia: '24 horas', horas: 24 },
  { antecedencia: '2 horas', horas: 2 },
].map(j => ({ json: {
  antecedencia: j.antecedencia,
  inicio: agora.plus({ hours: j.horas }).toISO(),
  fim: agora.plus({ hours: j.horas, minutes: 15 }).toISO(),
}}));"""}),
        node("Consultas na janela", "n8n-nodes-base.googleCalendar", 1.3, (660, 0), {
            "operation": "getAll",
            "calendar": {"__rl": True, "mode": "id", "value": "={{ $('Configuração').item.json.agenda_id }}"},
            "returnAll": True,
            "timeMin": "={{ $json.inicio }}",
            "timeMax": "={{ $json.fim }}",
            "options": {"singleEvents": True, "orderBy": "startTime"},
        }, credentials={"googleCalendarOAuth2Api": {"id": "", "name": "Google Calendar"}}),
        node("Montar lembrete", "n8n-nodes-base.code", 2, (880, 0), {"jsCode": """// Pega o telefone da descrição ("Telefone: 55...") e ignora eventos que começam fora da janela.
const saida = [];
for (const item of $input.all()) {
  const ev = item.json;
  const tel = (ev.description || '').match(/Telefone:\\s*(\\d{10,13})/)?.[1];
  if (!tel || !ev.start?.dateTime) continue;
  const inicio = DateTime.fromISO(ev.start.dateTime).setZone('America/Sao_Paulo');
  saida.push({ json: {
    telefone: tel,
    nome: (ev.summary || '').replace(/^Consulta\\s*-\\s*/i, ''),
    data: inicio.toFormat('dd/LL'),
    hora: inicio.toFormat('HH:mm'),
  }});
}
return saida;"""}),
        node("Enviar modelo de lembrete", "n8n-nodes-base.httpRequest", 4.3, (1100, 0), {
            "method": "POST",
            "url": "=https://graph.facebook.com/v21.0/{{ $('Configuração').item.json.whatsapp_phone_number_id }}/messages",
            "authentication": "genericCredentialType",
            "genericAuthType": "httpHeaderAuth",
            "sendBody": True,
            "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify({ messaging_product: 'whatsapp', to: $json.telefone, type: 'template', template: { name: 'lembrete_consulta', language: { code: 'pt_BR' }, components: [{ type: 'body', parameters: [ { type: 'text', text: $json.nome }, { type: 'text', text: $json.data }, { type: 'text', text: $json.hora } ] }] } }) }}",
            "options": {},
        }, retryOnFail=True, maxTries=3, waitBetweenTries=5000,
            credentials={"httpHeaderAuth": {"id": "", "name": "WhatsApp Cloud API (Bearer)"}}),
    ]
    c = main_conn(
        ("A cada 15 minutos", "Configuração"),
        ("Configuração", "Janelas de 24 h e 2 h"),
        ("Janelas de 24 h e 2 h", "Consultas na janela"),
        ("Consultas na janela", "Montar lembrete"),
        ("Montar lembrete", "Enviar modelo de lembrete"),
    )
    return workflow("Clínica | Lembretes de consulta (24 h e 2 h)", n, c)


# ---------------------------------------------------------------- demo
DEMO_CONVERSA = r"""// Conversa de exemplo, como chegaria do WhatsApp (já extraída e sem duplicatas).
const tel = '5535999990001';
const msgs = [
  'Oi! Vocês atendem pelo convênio Odontoprev?',
  'Quanto custa uma limpeza particular?',
  'Quero agendar uma limpeza na quinta à tarde',
  'Pode ser às 15h, meu nome é Ana Souza',
  'Na verdade preciso remarcar para sexta às 10h',
  'Quero falar com uma pessoa sobre um pagamento',
];
// A mesma mensagem chegando duas vezes (a Meta reenvia webhooks):
const itens = msgs.map((texto, i) => ({ message_id: `wamid.demo${i + 1}`, telefone: tel, nome: 'Ana', texto }));
itens.splice(3, 0, { ...itens[2] });
return itens.map(json => ({ json }));"""

DEMO_AGENTE = r"""// Agente SIMULADO para a demonstração: mesmas ferramentas e regras do fluxo real,
// mas com uma planilha e uma agenda em memória e regras simples no lugar do Claude.
// No fluxo de produção este passo é o nó "Agente de atendimento" (IA + Google Sheets + Google Agenda).
const planilha = {
  convenios: ['Odontoprev', 'Amil Dental', 'SulAmérica Odonto'],
  precos: { limpeza: 'R$ 180,00', avaliacao: 'R$ 120,00', clareamento: 'R$ 900,00' },
};
const tz = 'America/Sao_Paulo';
const base = DateTime.fromISO('2027-01-04T08:00', { zone: tz }); // segunda-feira
const agenda = [ // horários já ocupados
  { id: 'ev_001', titulo: 'Consulta - Pedro', inicio: base.plus({ days: 3, hours: 6 }) }, // quinta 14h
];
const proxDia = (nome) => base.plus({ days: { segunda: 0, terça: 1, quarta: 2, quinta: 3, sexta: 4 }[nome] });
const livres = (dia, de, ate) => {
  const out = [];
  for (let h = de; h < ate; h++) {
    const t = dia.set({ hour: h });
    if (!agenda.some(e => +e.inicio === +t)) out.push(t);
  }
  return out;
};
const vistos = new Set();
let pendente = null;           // dia escolhido aguardando horário
const saida = [];

for (const { json: m } of $input.all()) {
  if (vistos.has(m.message_id)) {
    saida.push({ json: { mensagem: m.texto, resposta: '(duplicada: ignorada, sem resposta)', ferramentas: 'Ignorar mensagens repetidas' } });
    continue;
  }
  vistos.add(m.message_id);
  const t = m.texto.toLowerCase();
  let resposta, ferramentas;

  if (t.includes('pessoa') || t.includes('pagamento')) {
    ferramentas = 'Transferir para atendente';
    resposta = 'Claro! Já avisei nossa equipe e uma pessoa vai continuar a conversa com você por aqui. 🙂';
  } else if (t.includes('convênio') || t.includes('convenio')) {
    ferramentas = 'Consultar informações';
    const c = planilha.convenios.find(c => t.includes(c.toLowerCase()));
    resposta = c ? `Sim, atendemos ${c}! Quer agendar uma avaliação?` : `Atendemos: ${planilha.convenios.join(', ')}.`;
  } else if (t.includes('quanto') || t.includes('preço') || t.includes('custa')) {
    ferramentas = 'Consultar informações';
    const s = Object.keys(planilha.precos).find(s => t.includes(s));
    resposta = s ? `A ${s} particular custa ${planilha.precos[s]}. Quer agendar?` : 'Qual serviço você quer saber o valor?';
  } else if (t.includes('remarcar')) {
    ferramentas = 'Buscar consultas do cliente → Ver horários livres → Remarcar consulta';
    const ev = agenda.find(e => e.telefone === m.telefone);
    const novo = proxDia(t.match(/segunda|terça|quarta|quinta|sexta/)[0]).set({ hour: +t.match(/(\d{1,2})h/)[1] });
    ev.inicio = novo;
    resposta = `Pronto, remarquei para ${novo.setLocale('pt-BR').toFormat("cccc, dd/LL 'às' HH:mm")}. Até lá!`;
  } else if (t.includes('agendar')) {
    ferramentas = 'Ver horários livres';
    pendente = proxDia(t.match(/segunda|terça|quarta|quinta|sexta/)[0]);
    const tarde = livres(pendente, 13, 18).map(h => h.toFormat('HH:mm'));
    resposta = `Na ${pendente.setLocale('pt-BR').toFormat('cccc, dd/LL')} à tarde tenho: ${tarde.join(', ')}. Qual prefere? E me diga seu nome completo.`;
  } else if (pendente && /\d{1,2}h/.test(t)) {
    ferramentas = 'Ver horários livres → Agendar consulta';
    const hora = +t.match(/(\d{1,2})h/)[1];
    const nome = m.texto.match(/nome é ([^,.!]+)/i)?.[1]?.trim() ?? m.nome;
    const inicio = pendente.set({ hour: hora });
    agenda.push({ id: 'ev_002', titulo: `Consulta - ${nome}`, inicio, telefone: m.telefone });
    resposta = `Agendado! ${nome}, sua limpeza ficou para ${inicio.setLocale('pt-BR').toFormat("cccc, dd/LL 'às' HH:mm")}. Vou te lembrar 24 h e 2 h antes.`;
    pendente = null;
  } else {
    ferramentas = '—';
    resposta = 'Posso te ajudar com valores, convênios ou agendamento. O que você precisa?';
  }
  saida.push({ json: { mensagem: m.texto, resposta, ferramentas } });
}
saida.push({ json: { mensagem: '(estado final da agenda)', resposta: agenda.map(e => `${e.titulo}: ${e.inicio.toFormat('dd/LL HH:mm')}`).join(' | '), ferramentas: 'Google Agenda (simulado)' } });
return saida;"""


def demo():
    n = [
        sticky("Sobre", (-60, -320), (
            "## Demonstração sem credenciais\n"
            "Clique em **Executar fluxo**. Uma conversa de exemplo passa pelas mesmas etapas do fluxo real: "
            "mensagem duplicada ignorada, dúvida de convênio e preço respondida pela planilha, agendamento, "
            "remarcação e transferência para atendente.\n\n"
            "A planilha e a agenda ficam em memória e um agente simulado substitui a IA: assim qualquer pessoa testa sem chaves."
        ), w=560, h=240, color=5),
        node("Executar demonstração", "n8n-nodes-base.manualTrigger", 1, (0, 0), {}),
        node("Conversa de exemplo", "n8n-nodes-base.code", 2, (240, 0), {"jsCode": DEMO_CONVERSA}),
        node("Agente (simulado) + planilha + agenda", "n8n-nodes-base.code", 2, (480, 0), {"jsCode": DEMO_AGENTE}),
    ]
    c = main_conn(
        ("Executar demonstração", "Conversa de exemplo"),
        ("Conversa de exemplo", "Agente (simulado) + planilha + agenda"),
    )
    return workflow("Clínica | Demonstração (sem credenciais)", n, c)


if __name__ == "__main__":
    for fname, wf in [("1-atendimento-whatsapp-ia.json", atendimento()),
                      ("2-lembretes-de-consulta.json", lembretes()),
                      ("3-demonstracao-sem-credenciais.json", demo())]:
        (OUT / fname).write_text(json.dumps(wf, ensure_ascii=False, indent=2), encoding="utf-8")
        print("ok", fname, len(wf["nodes"]), "nós")
