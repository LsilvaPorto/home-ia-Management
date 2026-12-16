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
Supabase. A execução automática dos agendamentos permanece suspensa no servidor atual.

## Netlify

Configure `ARC_API_ORIGIN` como a URL HTTPS pública do serviço Render e use o comando
`node scripts/netlify-build.mjs`, que já consta em `netlify.toml`. A saída é `dist/`.
Para a publicação pelo Git, as alterações locais precisam estar no branch conectado ao
Netlify.

## Escopo e limitações

O login local existente continua funcionando quando as variáveis Supabase não estão
definidas. Quando estão presentes, o webapp usa Supabase Auth e Postgres. Os Atalhos/Siri
e a integração Bluetooth da lavadora continuam dependentes da configuração local no Mac.
O OAuth da conta hOn é separado do login Google do app e sua etapa de retorno continua
manual, conforme o fluxo existente.
