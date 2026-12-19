# Publicar o Ar de Casa

## Arquitetura hospedada

- Netlify publica o frontend estático em `src/arc/static/`.
- Supabase fornece Auth, Postgres, Edge Function `arc-api` e Cron.
- O serviço Render `ar-de-casa-api` permanece disponível durante a migração e pode ser
  desligado somente depois da verificação do novo backend.
- O app usa cookies HttpOnly no mesmo domínio Netlify. A Edge Function valida a sessão
  com Supabase Auth e usa `service_role` apenas no servidor para as tabelas `arc_*`.

## Projeto Supabase

O projeto de produção é `AI Home Management`, referência
`qzngzhfcffgvgjwrdlad`. Não use o projeto do Lets Training.

Aplique `supabase/migrations/0005_supabase_edge_backend.sql` no SQL Editor. Essa migration
concede leitura da configuração do cron ao backend e cria um lease por usuário para evitar
que dois ticks concorrentes executem o mesmo conjunto de eventos.

Publique `supabase/functions/arc-api` usando o Supabase CLI:

```sh
supabase login
supabase link --project-ref qzngzhfcffgvgjwrdlad
supabase functions deploy arc-api --no-verify-jwt
```

A verificação JWT da plataforma fica desativada porque a sessão do app chega por cookie
HttpOnly. A própria função valida os cookies com Supabase Auth. O endpoint interno do cron
valida `x-arc-scheduler-secret`.

Configure os secrets da função no Supabase, sem os colocar no Git:

- `ARC_CREDENCIAL_CHAVE` deve ser exatamente a chave Fernet persistente que já cifra as
  credenciais hOn armazenadas em `arc_hon_connections`.
- `ARC_SCHEDULER_SECRET` deve ser o mesmo segredo do Supabase Vault em
  `arc_scheduler_secret` e do serviço atual.
- `ARC_PUBLIC_URL` deve ser `https://home-ia-management.netlify.app`.
- `ARC_SCHEDULE_TIMEZONE` deve ser `Europe/Lisbon`.
- `ARC_CADASTRO_ABERTO` deve permanecer `1` enquanto o cadastro público estiver liberado.
- `SUPABASE_GOOGLE_ENABLED` só deve ser `1` se o provedor Google estiver configurado no Auth.

`SUPABASE_URL`, `SUPABASE_ANON_KEY` e `SUPABASE_SERVICE_ROLE_KEY` são secrets de runtime
padrão do Supabase. A chave administrativa nunca deve ir para Netlify, para o navegador ou
para o Git.

## Cron hospedado

O cron continua no Supabase e roda a cada minuto. Depois de confirmar que a função está
publicada e que `/api/saude` responde, atualize no Vault `arc_scheduler_url` para:

```text
https://qzngzhfcffgvgjwrdlad.supabase.co/functions/v1/arc-api/api/internal/agendamentos/tick
```

Mantenha `arc_scheduler_secret` igual a `ARC_SCHEDULER_SECRET`. O dispatcher SQL consulta
as contas com eventos pendentes e chama a função. Desligamentos perdidos podem ser
recuperados por até 24 horas desde `recovery_enabled_after`; comandos de ligar mantêm a
janela de dez minutos. A função usa trava por conta para evitar execução concorrente.

## Netlify

Configure `ARC_SUPABASE_URL=https://qzngzhfcffgvgjwrdlad.supabase.co` nas variáveis de
ambiente do site e publique o branch conectado. `scripts/netlify-build.mjs` gera o proxy
`/api/*` para a Edge Function e produz o diretório `dist/`.

O temporizador grava um desligamento único na tabela `arc_schedules` e é processado pelo
mesmo cron, em tela separada das rotinas. O app não envia comandos ao aparelho durante
validação ou deploy.

## Corte de tráfego e retirada do Render

1. Publicar a função, configurar os secrets e confirmar `/api/saude`.
2. Atualizar `arc_scheduler_url` no Vault para a função Supabase.
3. Configurar `ARC_SUPABASE_URL` no Netlify e publicar o frontend.
4. Confirmar cadastro/login, conexão hOn, leitura dos aparelhos, preferências e schedules.
   Não testar controle físico sem autorização explícita na conversa.
5. Só então suspender o serviço Render. Não apague o serviço nem altere os dados do Supabase
   antes de confirmar a migração.

O plano gratuito do Supabase tem cotas e pode impor limites da plataforma. A Edge Function
reduz a dependência do Render e elimina o atraso de spin-down do serviço Python. A execução
ainda depende da disponibilidade e dos limites do projeto Supabase.

## Escopo local

Os Atalhos/Siri e a integração Bluetooth da lavadora continuam vinculados à configuração
local no Mac. O frontend hospedado usa a API Supabase. O OAuth da conta hOn é separado do
login do app e continua no fluxo manual existente.
