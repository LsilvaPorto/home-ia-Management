"""Configuração e consulta de estado HomeWhiz, sem controle da lavagem."""

import asyncio
import json
import os
import tempfile
from pathlib import Path

import keyring
import typer

from arc.homewhiz import HomeWhizClient, HomeWhizError

app = typer.Typer(no_args_is_help=True, help="Configuração e catálogo da lavadora HomeWhiz (somente leitura).")
SERVICE = "arc-homewhiz"


@app.command("configurar")
def configurar(nome_bluetooth: str = typer.Argument(help="Nome completo HwZ_ encontrado na busca Bluetooth")) -> None:
    """Valida o login, baixa o catálogo e guarda a senha no Keychain."""
    typer.echo("Use a senha própria do HomeWhiz, mesmo se sua conta usa Google. Não use a senha do Google.")
    email = typer.prompt("E-mail HomeWhiz").strip()
    password = typer.prompt("Senha HomeWhiz", hide_input=True)
    try:
        with HomeWhizClient() as client:
            client.login(email, password)
            typer.echo("Login aceito. Consultando o catálogo; nenhum comando será enviado à máquina.")
            catalog = client.catalog(nome_bluetooth)
        keyring.set_password(SERVICE, email, password)
        keyring.set_password(SERVICE, "__email__", email)
        folder = Path.home() / ".config" / "arc" / "homewhiz"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, temporary = tempfile.mkstemp(dir=folder, prefix=".catalogo-")
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(catalog, stream, ensure_ascii=False, indent=2)
            os.replace(temporary, folder / "catalogo.json")
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    except (HomeWhizError, keyring.errors.KeyringError, OSError) as exc:
        message = str(exc) if isinstance(exc, HomeWhizError) else "Não foi possível salvar a configuração local ou acessar o Keychain."
        typer.secho(message, fg="red")
        raise typer.Exit(1) from None
    finally:
        password = ""
    typer.secho(f"Catálogo do modelo {catalog['modelo']} salvo em {folder / 'catalogo.json'}. Senha guardada no Keychain.", fg="green")
    typer.echo("Esta etapa ainda não habilita o controle da lavadora no webapp.")


@app.command("status")
def status(simular: bool = typer.Option(False, "--simular", help="Mostra a consulta sem conectar à lavadora.")) -> None:
    """Consulta o estado via Bluetooth, sem iniciar, pausar ou ajustar a lavagem."""
    from arc.homewhiz_ble import STATE_REQUEST, WRITE, read_state

    try:
        path = Path.home() / ".config" / "arc" / "homewhiz" / "catalogo.json"
        catalog = json.loads(path.read_text())
        if not isinstance(catalog, dict):
            raise HomeWhizError("Catálogo local inválido. Execute `arc homewhiz configurar`.")
        if simular:
            typer.echo(json.dumps({"bluetooth": catalog.get("bluetooth"), "caracteristica": WRITE, "consulta_estado": STATE_REQUEST.hex(" ")}, ensure_ascii=False, indent=2))
            return
        typer.echo("Consultando estado por Bluetooth; não inicia nem altera a lavagem.")
        result = asyncio.run(read_state(catalog))
        typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, HomeWhizError) as exc:
        message = str(exc) if isinstance(exc, HomeWhizError) else "Catálogo local indisponível ou inválido. Execute `arc homewhiz configurar`."
        typer.secho(message, fg="red")
        raise typer.Exit(1) from None
