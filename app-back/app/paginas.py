"""Páginas de erro genéricas.

A página 404 é IDÊNTICA para qualquer endereço inexistente, para /admin, para rotas do
CRM acessadas sem login e para métodos HTTP errados. Assim, quem tenta adivinhar
caminhos não consegue distinguir "não existe" de "existe, mas é protegido".
"""

PAGINA_404 = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Página não encontrada | GiroCred</title>
<link rel="stylesheet" href="/assets/css/styles.css">
</head>
<body>
<main class="container doc-main" id="conteudo">
<div class="doc">
<h1>Página não encontrada</h1>
<p>O endereço digitado não existe ou mudou de lugar.</p>
<p><a href="/">Voltar para a página inicial</a></p>
</div>
</main>
</body>
</html>
"""

PAGINA_500 = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Erro temporário | GiroCred</title>
<link rel="stylesheet" href="/assets/css/styles.css">
</head>
<body>
<main class="container doc-main" id="conteudo">
<div class="doc">
<h1>Erro temporário</h1>
<p>Não foi possível concluir agora. Tente de novo em alguns minutos.</p>
<p><a href="/">Voltar para a página inicial</a></p>
</div>
</main>
</body>
</html>
"""

PAGINA_TESTE = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Site em teste | GiroCred</title>
<link rel="stylesheet" href="/assets/css/styles.css">
</head>
<body>
<main class="container doc-main" id="conteudo">
<div class="doc">
<h1>Site em teste</h1>
<p>Esta é uma versão de teste, fechada ao público. Para ver, use o usuário e a senha que o responsável pelo projeto passou.</p>
</div>
</main>
</body>
</html>
"""
