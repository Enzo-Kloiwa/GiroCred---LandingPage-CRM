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
| Segurança | pip-audit, Bandit, Gitleaks e OWASP ZAP | Dependências, código, segredos e aplicação em execução |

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

## Direitos

Projeto desenvolvido para a GiroCred. O nome e a marca pertencem à empresa. Código disponível apenas para consulta, sem licença de uso ou redistribuição.
