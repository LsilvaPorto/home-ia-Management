# Preparar publicação do Ar de Casa

## Netlify

`netlify-site/` é um pacote estático de apresentação. Arraste essa pasta para
[Netlify Drop](https://app.netlify.com/drop). Ela não oferece login, persistência
nem controle de aparelhos.

O app real precisa de uma API FastAPI e de um processo contínuo para agendamentos.
Netlify não mantém esse servidor Python. Publique o backend em um serviço com
armazenamento persistente e configure domínios no mesmo domínio registrável, por
exemplo `app.seudominio.com` e `api.seudominio.com`, para a sessão por cookie.
Configure a API FastAPI para servir os arquivos em `src/arc/static/` ou use
redirects de `/api/*` para a API.

## Supabase

1. Use um projeto Supabase dedicado ao Ar de Casa; não altere tabelas do Lets Training.
2. Revise e aplique `supabase/migrations/0001_homeiamanagement.sql` no SQL Editor.
3. Configure Google OAuth no Supabase Auth e cadastre a URL pública do app como callback permitido.
4. A migration restringe linhas por `auth.uid()`. A API FastAPI deve usar credencial de
   servidor guardada em variável secreta. Nunca inclua a service role key no Netlify ou Git.
5. Grave tokens hOn apenas cifrados em `arc_hon_connections`. Defina
   `ARC_CREDENCIAL_CHAVE` como segredo persistente do backend.
6. Implemente persistência de contas, sessões, tokens, preferências e agendamentos no
   Postgres antes de habilitar o cadastro público.

O código atual ainda usa `AuthStore` e arquivos JSON locais. A migration prepara as
tabelas e RLS, mas não conecta esses arquivos ao Supabase. O login Google do app também
é diferente da autorização Google da conta hOn. O callback hOn atual ainda exige uma
etapa manual por usar um esquema nativo não registrado para sites.

## Segredos do backend

- `ARC_CADASTRO_ABERTO=1` somente após ativar auth e banco persistentes.
- `ARC_CREDENCIAL_CHAVE`: chave Fernet persistente, secreta e fora do Git.
- `ARC_COOKIE_SECURE=1` em produção HTTPS.
- `ARC_DATA_DIR`: diretório persistente enquanto o backend usar arquivos durante a migração.
