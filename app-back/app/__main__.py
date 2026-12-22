"""Sobe o servidor: py -m app

Variáveis opcionais: HOST (padrão 127.0.0.1), PORT (padrão 8000) e, atrás de um proxy
reverso, PROXY_CONFIAVEL=<IP do proxy> para ler o IP real do visitante com segurança.
"""
import os

import uvicorn


def main() -> None:
    proxy = os.environ.get("PROXY_CONFIAVEL", "").strip()
    uvicorn.run(
        "app.main:app_padrao",
        factory=True,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        server_header=False,          # não anuncia "uvicorn" nas respostas
        proxy_headers=bool(proxy),
        forwarded_allow_ips=proxy or None,
        access_log=False,             # o app grava o próprio registro de acessos, sem dados pessoais
    )


if __name__ == "__main__":
    main()
