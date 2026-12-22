<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="marca/logo-girocred-horizontal-negativo.svg">
    <img src="marca/logo-girocred-horizontal.svg" alt="GiroCred" width="320">
  </picture>
</p>

<p align="center">Site de cotação de empréstimo pessoal e CRM para a equipe.</p>

## O que o projeto faz

**Site público**
- Página inicial com formulário de cotação
- Páginas de privacidade, termos, acessibilidade e SCR
- Área "Meus dados", para pedidos do titular (LGPD)

**CRM**
- Quadro de pedidos por etapa, com notas e histórico
- Contatos com ordem de prioridade
- Indicadores, gráficos e exportação em CSV
- Links de parceiros
- Equipe com convites e papéis de administrador e analista

## Ferramentas utilizadas

| Camada | Ferramenta | Para quê |
|---|---|---|
| Linguagem | Python 3.12+ | Back-end e comandos de administração |
| API | FastAPI e Starlette | Rotas do site e do CRM |
| Servidor | Uvicorn | Execução local |
| Validação | Pydantic | Conferência dos dados no servidor |
| Banco | SQLAlchemy, SQLite e PostgreSQL (Psycopg) | SQLite no desenvolvimento, PostgreSQL em produção |
| Senhas | Argon2 (argon2-cffi) | Hash de senhas |
| Criptografia | cryptography | Cifra de dados pessoais no banco |
| Segundo fator | PyOTP e Segno | Código temporário e QR code |
| Front-end | HTML, CSS e JavaScript puro | Site e painel, sem framework |
| Tipografia | Inter Tight e Instrument Serif (licença OFL) | Identidade visual |
| Hospedagem | Vercel | Publicação |
| Dependências | uv | Versões fixas, iguais no desenvolvimento e na produção |
| Testes | pytest e HTTPX | Testes automatizados |
| Segurança | ZAP, Bandit, pip-audit, Gitleaks e detect-secrets | Aplicação em execução, código, dependências e segredos (veja [Segurança](#segurança)) |

## Estrutura

```
app-back/
  app/         regras de negócio e API
  admin_ui/    painel do CRM
  tests/       testes automatizados
app-front/
  public/      site público
marca/         logotipo
```

## Como rodar localmente (Windows)

```powershell
cd app-back
py -m venv .venv
.venv\Scripts\activate
py -m pip install -r requirements-dev.txt
py -m app.cli iniciar
py -m app.cli criar-admin --usuario seu.usuario --papel admin
py -m app
```

O site abre em `http://127.0.0.1:8000`. O comando `iniciar` gera um `.env` local com chaves próprias, que não deve ser versionado.

Testes: `py -m pytest`

As dependências têm versões fixas em `requirements.txt`, as mesmas usadas na produção. Para atualizar, siga o cabeçalho de `app-back/requirements.in`.

## Segurança

Antes da publicação, o sistema passou por uma revisão de segurança em dezembro de 2026, feita em ambiente local e só com dados fictícios. Não é uma auditoria independente.

| Etapa | Ferramenta | Resultado |
|---|---|---|
| Revisão do código: regras de negócio, autenticação, permissões e LGPD | Leitura manual e testes dirigidos | 4 falhas de lógica (2 de severidade média e 2 baixa), corrigidas antes da publicação. Cada correção tem um teste automatizado |
| Teste dinâmico do site e do CRM, com sessão autenticada | ZAP (Zed Attack Proxy): navegação pelo proxy, análise passiva e varredura ativa com a política padrão | 3.323 requisições e nenhum alerta de risco alto. Os demais alertas foram conferidos um a um: falsos positivos ou tráfego de terceiros do próprio navegador |
| Análise estática do código Python | Bandit | Nenhum achado de severidade média ou alta |
| Dependências com falha conhecida | pip-audit | Nenhuma nas 34 versões fixadas |
| Segredos no código e no histórico do Git | Gitleaks e detect-secrets | Nenhum segredo real. Os alertas eram exemplos de configuração e valores de teste |
| Testes automatizados | pytest | 205 aprovados e 1 pulado em SQLite; 206 aprovados em PostgreSQL 16 |

Resultados de 22/12/2026. Uma dependência sem falha conhecida hoje pode ter uma amanhã, por isso o pip-audit deve rodar de novo antes de cada publicação.

### Como o CRM é protegido

- O painel fica num endereço aleatório definido no servidor. Sem sessão válida, qualquer rota do CRM responde 404.
- Login com senha em Argon2id e segundo fator (TOTP), com limite de tentativas e bloqueio de conta.
- Sessão guardada no servidor, em cookie HttpOnly, Secure e SameSite=Strict, que expira por inatividade.
- Toda ação que altera dados exige token CSRF e confere o cabeçalho Origin.
- Dados pessoais cifrados no banco (Fernet), com busca por índice HMAC. O que é visto ou alterado no CRM fica registrado na auditoria.
- Cabeçalhos de segurança (CSP restrita e HSTS em produção) e documentação automática da API desligada.

## Direitos

Projeto desenvolvido para a GiroCred. O nome e a marca pertencem à empresa. Código disponível apenas para consulta, sem licença de uso ou redistribuição.
