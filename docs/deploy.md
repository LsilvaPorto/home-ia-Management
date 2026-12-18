# Publicar o Ar de Casa

## Arquitetura

- Netlify publica o frontend estático em `src/arc/static/`.
- Render executa a API FastAPI. O blueprint está em `render.yaml`.
- Um projeto Supabase dedicado fornece Auth e Postgres. Não use o projeto do Lets Training.
- O Netlify encaminha `/api/*` e as rotas dos Atalhos para o backend. A configuração
  é gerada por `scripts/netlify-build.mjs` usando `ARC_API_ORIGIN`.

## Supabase

1. Crie um projeto Supabase separado para o Ar de Casa, de preferência na mesma conta.
2. No SQL Editor desse projeto, aplique `supabase/migrations/0001_homeiamanagement.sql`.
3. Configure Google como provedor em Authentication e inclua a URL pública do app na lista
   de redirecionamentos permitidos, terminando em `/api/oauth/google/callback`.
4. Copie a project URL, anon key e service role key para as variáveis secretas do backend.
   A service role key nunca deve ir para o Netlify, para o navegador ou para o Git.

## API no Render

Crie o serviço a partir do blueprint `render.yaml` e configure as variáveis marcadas como
secretas. `ARC_PUBLIC_URL` é a URL HTTPS do Netlify. `ARC_CREDENCIAL_CHAVE` deve ser uma
chave Fernet persistente, diferente da senha do Supabase. O cadastro começa fechado.
Depois de testar login, OAuth e conexão hOn, pode-se abrir o cadastro com
`ARC_CADASTRO_ABERTO=1`.

O plano gratuito do Render adormece após 15 minutos sem tráfego e o primeiro acesso pode
demorar aproximadamente um minuto. O filesystem local do serviço não é persistente. O
modo hospedado grava contas, credenciais hOn cifradas, preferências e agendamentos no
Supabase.

## Agendamentos hospedados

O Supabase Cron verifica os horários uma vez por minuto. A função SQL consulta os
eventos pendentes e usa `pg_net` para chamar
`/api/internal/agendamentos/tick` no Render. O backend executa os comandos pela conta hOn
do usuário, aplica a janela de tolerância de dez minutos e registra o resultado. Falhas
do hOn ou de rede são tentadas novamente a cada minuto até o último tick disponível na
janela. Desligamentos não processados podem ser recuperados por até 24 horas. A migration
`0004_recover_missed_shutdowns.sql` grava o início dessa recuperação, então ela não dispara
desligamentos anteriores à sua aplicação. O horário do serviço deve usar
`ARC_SCHEDULE_TIMEZONE=Europe/Lisbon`.

Configure `ARC_SCHEDULER_SECRET` como um segredo aleatório no Render e guarde o mesmo
valor no Supabase Vault com o nome `arc_scheduler_secret`. Guarde a URL HTTPS do endpoint
Render no Vault como `arc_scheduler_url`. Nunca inclua esses valores no Git. A migration
`0003_hosted_schedule_cron.sql` cria os jobs e a função dispatcher.

Como o Render gratuito pode dormir, o primeiro disparo pode atrasar cerca de um minuto.
O Cron só chama o serviço quando há evento próximo, então não consome as horas gratuitas
mantendo o serviço ativo continuamente. A execução depende de o projeto Supabase e o
serviço Render estarem disponíveis.

## Netlify

Configure `ARC_API_ORIGIN` como a URL HTTPS pública do serviço Render e use o comando
`node scripts/netlify-build.mjs`, que já consta em `netlify.toml`. A saída é `dist/`.
O build inclui `/criar-conta` e oculta o iframe de marca do Netlify no app.
O temporizador grava um desligamento único na mesma fila de schedules do Supabase Cron,
e aparece numa tela própria, separado das rotinas.
Para a publicação pelo Git, as alterações locais precisam estar no branch conectado ao
Netlify.

## Escopo e limitações

O login local existente continua funcionando quando as variáveis Supabase não estão
definidas. Quando estão presentes, o webapp usa Supabase Auth e Postgres. Os Atalhos/Siri
e a integração Bluetooth da lavadora continuam dependentes da configuração local no Mac.
O OAuth da conta hOn é separado do login Google do app e sua etapa de retorno continua
manual, conforme o fluxo existente.
