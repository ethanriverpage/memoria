#!/usr/bin/env python3
"""
Messages Archive CLI

Command-line interface for the multi-platform message archive system.
All operations are performed via HTTP calls to the backend API.
"""

import html
import re
import sys
from urllib.parse import quote

import click
import requests
from rich.console import Console
from rich.markup import escape
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table
from rich.text import Text

console = Console()

DEFAULT_API_URL = "http://localhost:8000"


def get_api_url(ctx):
    """Get API URL from context or default."""
    return ctx.obj.get("api_url", DEFAULT_API_URL) if ctx.obj else DEFAULT_API_URL


def api_request(method, endpoint, api_url, timeout=300, **kwargs):
    """Make an API request. Prints a message and exits if it fails."""
    url = f"{api_url.rstrip('/')}{endpoint}"
    try:
        response = requests.request(method, url, timeout=timeout, **kwargs)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.HTTPError as e:
        message = _error_message(e)
    except requests.exceptions.Timeout:
        message = f"The API server took longer than {timeout} seconds"
    except requests.exceptions.ConnectionError:
        console.print(f"\n[red]Error: Cannot connect to API server at {escape(api_url)}[/red]")
        console.print("[yellow]Make sure the server is running:[/yellow]")
        console.print("  memoria serve\n")
        sys.exit(1)
    except requests.exceptions.RequestException as e:
        message = str(e)
    console.print(f"\n[red]API Error: {escape(message)}[/red]\n")
    sys.exit(1)


def _error_message(error):
    """Get the readable part of an API error."""
    try:
        body = error.response.json()
        detail = body.get("detail", body)
    except (ValueError, AttributeError):
        return str(error)
    if isinstance(detail, list):  # Validation errors
        return "; ".join(f"{item['loc'][-1]}: {item['msg']}" for item in detail)
    if isinstance(detail, dict):
        return detail.get("error", {}).get("message", str(detail))
    return str(detail)


def format_highlight(highlight, limit=150):
    """Turn a search result's HTML into text with the matches in bold."""
    text = Text()
    # Every second part is a match
    for i, part in enumerate(re.split(r"</?mark>", highlight)):
        text.append(html.unescape(part), style="bold yellow" if i % 2 else "")
    if len(text) > limit:
        text = text[:limit].append("...")
    return text


@click.group()
@click.option(
    "--api-url",
    type=str,
    default=DEFAULT_API_URL,
    envvar="MESSAGES_API_URL",
    help=f"API server URL (default: {DEFAULT_API_URL})",
)
@click.pass_context
def cli(ctx, api_url):
    """Messages Archive System - Query and manage your message archive.

    This CLI communicates with the backend API server. Make sure the server
    is running before using these commands:

        memoria serve
    """
    ctx.ensure_object(dict)
    ctx.obj["api_url"] = api_url


# Health & Stats Commands


@cli.command()
@click.pass_context
def health(ctx):
    """Check API server health."""
    api_url = get_api_url(ctx)

    data = api_request("GET", "/health", api_url, timeout=5)

    console.print("\n[bold blue]API Health Check[/bold blue]\n")

    status_color = "green" if data.get("status") == "healthy" else "yellow"
    console.print(
        f"[{status_color}]Status: {data.get('status', 'unknown')}[/{status_color}]"
    )
    console.print(f"[dim]Timestamp: {data.get('timestamp', 'unknown')}[/dim]")

    if data.get("components"):
        console.print("\nComponents:")
        for name, status in data["components"].items():
            color = "green" if status == "operational" else "red"
            console.print(f"  [{color}]{name}: {status}[/{color}]")

    console.print()


@cli.command()
@click.pass_context
def stats(ctx):
    """Show database statistics."""
    api_url = get_api_url(ctx)

    response = api_request("GET", "/api/stats", api_url)

    console.print("\n[bold blue]Database Statistics[/bold blue]\n")

    table = Table(show_header=False)
    table.add_column("Key", style="cyan")
    table.add_column("Value")

    table.add_row("Total Messages", f"{response.get('total_messages', 0):,}")
    table.add_row("Total Contacts", f"{response.get('total_contacts', 0):,}")
    table.add_row("Total Conversations", f"{response.get('total_conversations', 0):,}")

    console.print(table)

    # Platform breakdown
    by_platform = response.get("by_platform", {})
    if by_platform:
        console.print("\n[bold]By Platform:[/bold]")
        platform_table = Table()
        platform_table.add_column("Platform", style="cyan")
        platform_table.add_column("Messages", justify="right")
        platform_table.add_column("Contacts", justify="right")
        platform_table.add_column("Conversations", justify="right")

        for platform, stats in by_platform.items():
            platform_table.add_row(
                platform,
                f"{stats.get('messages', 0):,}",
                f"{stats.get('contacts', 0):,}",
                f"{stats.get('conversations', 0):,}",
            )

        console.print(platform_table)

    # Timeline
    timeline = response.get("timeline", {})
    if timeline.get("first_message"):
        console.print(f"\n[dim]First message: {timeline['first_message'][:10]}[/dim]")
    if timeline.get("last_message"):
        console.print(f"[dim]Last message: {timeline['last_message'][:10]}[/dim]")

    console.print()


# Import Commands


@cli.group(name="import")
def import_group():
    """Manage data imports."""
    pass


@import_group.command("start")
@click.option("--dry-run", is_flag=True, help="Scan without importing")
@click.option("--full-reimport", is_flag=True, help="Clear and reimport all data")
@click.pass_context
def import_start(ctx, dry_run, full_reimport):
    """Start import operation."""
    api_url = get_api_url(ctx)

    console.print("\n[bold blue]Import Operation[/bold blue]\n")

    if dry_run:
        console.print("[yellow]Running dry run (no changes will be made)...[/yellow]\n")
    elif full_reimport:
        console.print(
            "[yellow]Running full reimport (existing data will be cleared)...[/yellow]\n"
        )

    response = api_request(
        "POST",
        "/api/import/start",
        api_url,
        json={"dry_run": dry_run, "full_reimport": full_reimport},
    )

    if dry_run:
        console.print("[green]Dry run complete![/green]\n")

        exports = response.get("exports_found", [])
        if exports:
            console.print("[bold]Exports found:[/bold]")
            for export in exports:
                console.print(
                    f"  - {export['platform']}: ~{export['estimated_messages']:,} messages"
                )
            console.print(
                f"\n[bold]Total estimated messages:[/bold] {response.get('estimated_total_messages', 0):,}"
            )
        else:
            console.print("[yellow]No exports found in the import directory[/yellow]")

        warnings = response.get("warnings", [])
        if warnings:
            console.print("\n[yellow]Warnings:[/yellow]")
            for warning in warnings:
                console.print(f"  - {escape(warning['message'])}")
    else:
        import_id = response.get("import_id")
        console.print(f"[green]Import started![/green] ID: {import_id}")
        console.print("\n[dim]Use 'cli import status' to check progress[/dim]\n")


@import_group.command("status")
@click.pass_context
def import_status(ctx):
    """Check import status."""
    api_url = get_api_url(ctx)

    response = api_request("GET", "/api/import/status", api_url)

    console.print("\n[bold blue]Import Status[/bold blue]\n")

    status = response.get("status", "unknown")
    status_color = {
        "running": "yellow",
        "completed": "green",
        "failed": "red",
        "cancelled": "yellow",
        "idle": "dim",
    }.get(status, "white")

    console.print(f"Status: [{status_color}]{status}[/{status_color}]")

    if response.get("phase"):
        console.print(f"Phase: {response['phase']}")

    if response.get("progress"):
        p = response["progress"]
        console.print(f"Progress: {p['current']}/{p['total']} ({p['percent']}%)")

    if response.get("import_id"):
        console.print(f"[dim]Import ID: {response['import_id']}[/dim]")

    if response.get("error"):
        console.print(f"[red]Error: {escape(response['error'])}[/red]")

    exports = response.get("exports_processing", [])
    if exports:
        console.print("\n[bold]Exports processing:[/bold]")
        for export in exports:
            status_str = f" ({export['status']})" if export.get("status") else ""
            console.print(f"  - {export['platform']}{status_str}")

    console.print()


@import_group.command("history")
@click.pass_context
def import_history(ctx):
    """Show import history."""
    api_url = get_api_url(ctx)

    response = api_request("GET", "/api/import/history", api_url)

    items = response.get("items", [])

    if not items:
        console.print("\n[yellow]No import history found[/yellow]\n")
        return

    console.print(f"\n[bold blue]Import History ({len(items)} imports)[/bold blue]\n")

    table = Table()
    table.add_column("ID", style="dim")
    table.add_column("Status")
    table.add_column("Started")
    table.add_column("Messages", justify="right")
    table.add_column("Contacts", justify="right")

    for item in items:
        status_color = (
            "green"
            if item["status"] == "completed"
            else "yellow" if item["status"] == "running" else "red"
        )
        table.add_row(
            item["import_id"][:8] + "...",
            f"[{status_color}]{item['status']}[/{status_color}]",
            item["started_at"][:16] if item.get("started_at") else "",
            f"{item.get('messages_imported', 0):,}",
            f"{item.get('contacts_created', 0):,}",
        )

    console.print(table)
    console.print()


@import_group.command("cancel")
@click.pass_context
def import_cancel(ctx):
    """Cancel running import."""
    api_url = get_api_url(ctx)

    response = api_request("POST", "/api/import/cancel", api_url)

    console.print("\n[yellow]Import cancelled[/yellow]")
    console.print(
        f"Messages imported before cancel: {response.get('messages_imported', 0):,}\n"
    )


@import_group.command("weaver")
@click.pass_context
def import_weaver(ctx):
    """Update contacts from Weaver (connect it in the web UI's settings first)."""
    response = api_request("POST", "/api/weaver/sync", get_api_url(ctx))

    table = Table(show_header=False)
    table.add_column("Metric", style="cyan")
    table.add_column("Count", justify="right")
    table.add_row("Contacts created", f"{response['contacts_created']:,}")
    table.add_row("Contacts matched", f"{response['contacts_updated']:,}")
    table.add_row("Identities added", f"{response['identities_added']:,}")
    table.add_row("Photos imported", f"{response['photos_imported']:,}")
    table.add_row("Contacts merged", f"{response['contacts_merged']:,}")
    table.add_row("Possible duplicates", f"{response['matches_suggested']:,}")
    if response["errors"]:
        table.add_row("[red]Errors[/red]", f"[red]{response['errors']:,}[/red]")
    console.print(table)


@import_group.command("contacts")
@click.pass_context
def import_contacts(ctx):
    """Import contacts from vCard file (./import/contacts.vcf)."""
    api_url = get_api_url(ctx)

    console.print("\n[bold blue]vCard Import[/bold blue]\n")

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Importing contacts...", total=None)
        response = api_request("POST", "/api/import/vcard", api_url)
        progress.update(task, completed=True)

    console.print("[green]vCard import complete![/green]\n")

    table = Table(show_header=False)
    table.add_column("Metric", style="cyan")
    table.add_column("Count", justify="right")

    table.add_row("Contacts created", f"{response.get('contacts_created', 0):,}")
    table.add_row("Contacts updated", f"{response.get('contacts_updated', 0):,}")
    table.add_row("Identities added", f"{response.get('identities_added', 0):,}")
    table.add_row("Photos imported", f"{response.get('photos_imported', 0):,}")

    if response.get("errors", 0) > 0:
        table.add_row("[red]Errors[/red]", f"[red]{response.get('errors', 0):,}[/red]")

    console.print(table)
    console.print()


# Search Command


@cli.command()
@click.argument("query")
@click.option("--platform", "-p", type=str, help="Filter by platform")
@click.option("--contact", "-c", type=str, help="Filter by contact ID")
@click.option("--after", type=str, help="Messages from this date on (YYYY-MM-DD)")
@click.option("--before", type=str, help="Messages up to and including this date (YYYY-MM-DD)")
@click.option("--limit", "-n", type=click.IntRange(1, 100), default=20, help="Number of results")
@click.pass_context
def search(ctx, query, platform, contact, after, before, limit):
    """Search messages across all platforms."""
    api_url = get_api_url(ctx)

    console.print(f"\n[bold blue]Searching for:[/bold blue] {escape(query)}\n")

    params = {"q": query, "limit": limit}
    if platform:
        params["platform"] = platform
    if contact:
        params["contact_id"] = contact
    if after:
        params["after"] = after
    if before:
        params["before"] = before

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Searching...", total=None)
        response = api_request("GET", "/api/search", api_url, params=params)
        progress.update(task, completed=True)

    items = response.get("items", [])

    if not items:
        console.print("[yellow]No results found[/yellow]\n")
        return

    console.print(
        f"[green]Found {response.get('total', len(items))} results:[/green]\n"
    )

    for i, item in enumerate(items, 1):
        contact_name = item.get("contact_name") or "Unknown"
        timestamp = item.get("timestamp", "")[:16]

        console.print(f"[cyan]{i}.[/cyan] ({item['platform']}) {escape(contact_name)}")
        console.print(f"   [dim]{timestamp}[/dim]")

        # Show highlighted content
        console.print(Text("   ").append_text(format_highlight(item["highlight"])))
        console.print()


# Conversation Commands


@cli.group()
def conversation():
    """Browse conversations."""
    pass


@conversation.command("list")
@click.option("--platform", "-p", type=str, help="Filter by platform")
@click.option(
    "--type", "conv_type", type=click.Choice(["direct", "group"]), help="Filter by type"
)
@click.option("--search", "-s", type=str, help="Search in names")
@click.option("--limit", "-n", type=click.IntRange(1, 100), default=20, help="Number of results")
@click.pass_context
def conversation_list(ctx, platform, conv_type, search, limit):
    """List conversations."""
    api_url = get_api_url(ctx)

    params = {"limit": limit}
    if platform:
        params["platform"] = platform
    if conv_type:
        params["type"] = conv_type
    if search:
        params["search"] = search

    response = api_request("GET", "/api/conversations", api_url, params=params)
    items = response.get("items", [])

    if not items:
        console.print("\n[yellow]No conversations found[/yellow]\n")
        return

    console.print(
        f"\n[bold blue]Conversations ({response.get('total', len(items))} total)[/bold blue]\n"
    )

    table = Table()
    table.add_column("Platform", style="cyan")
    table.add_column("Name/Contact")
    table.add_column("Messages", justify="right")
    table.add_column("Last Message")

    for conv in items:
        name = (
            conv.get("contact_name")
            or conv.get("group_name")
            or ", ".join(conv.get("participants", []))
            or conv.get("identity_value")
            or "(unknown)"
        )
        last_msg = ""
        if conv.get("last_message"):
            last_msg = (conv["last_message"].get("preview") or "")[:30]

        table.add_row(
            ", ".join(conv.get("platforms") or [conv["platform"]]),
            escape(name),
            str(conv.get("message_count", 0)),
            escape(last_msg),
        )

    console.print(table)
    console.print()


@conversation.command("show")
@click.argument("conversation_id")
@click.option("--limit", "-n", type=click.IntRange(1, 100), default=20, help="Number of messages")
@click.pass_context
def conversation_show(ctx, conversation_id, limit):
    """Show messages in a conversation."""
    api_url = get_api_url(ctx)

    # Get conversation details
    conversation_id = quote(conversation_id, safe="")
    conv = api_request("GET", f"/api/conversations/{conversation_id}", api_url)

    name = (
        conv.get("contact_name")
        or conv.get("group_name")
        or ", ".join(conv.get("participants", []))
        or conv.get("identity_value")
        or "(unknown)"
    )
    console.print(f"\n[bold blue]Conversation: {escape(name)}[/bold blue]")
    console.print(
        f"[dim]Platform: {conv['platform']} | Messages: {conv.get('message_count', 0)}[/dim]\n"
    )

    # Get messages
    messages = api_request(
        "GET",
        f"/api/conversations/{conversation_id}/messages",
        api_url,
        params={"limit": limit},
    )
    items = messages.get("items", [])

    if not items:
        console.print("[yellow]No messages found[/yellow]\n")
        return

    # Oldest first, as in a chat
    for msg in reversed(items):
        sender = msg.get("sender", {})
        sender_name = sender.get("display_name", "Unknown")
        is_me = sender.get("is_me", False)

        timestamp = msg.get("timestamp", "")[:16]
        content = msg.get("content") or ""

        name_color = "cyan" if is_me else "green"
        console.print(
            f"[{name_color}]{escape(sender_name)}[/{name_color}] [dim]{timestamp}[/dim]"
        )
        if content:
            console.print(f"  {escape(content)}")

        # Show attachments
        attachments = msg.get("attachments", [])
        if attachments:
            for att in attachments:
                filename = escape(att.get("filename") or "attachment")
                console.print(f"  [dim]({att['type']}) {filename}[/dim]")

        console.print()


# Contact Commands


@cli.group()
def contact():
    """Manage contacts."""
    pass


@contact.command("list")
@click.option("--platform", "-p", type=str, help="Filter by platform")
@click.option("--search", "-s", type=str, help="Search by name")
@click.option("--unresolved", is_flag=True, help="Only unresolved contacts")
@click.option("--limit", "-n", type=click.IntRange(1, 100), default=20, help="Number of results")
@click.pass_context
def contact_list(ctx, platform, search, unresolved, limit):
    """List contacts."""
    api_url = get_api_url(ctx)

    params = {"limit": limit, "has_messages": True}
    if platform:
        params["platform"] = platform
    if search:
        params["search"] = search
    if unresolved:
        params["unresolved"] = True

    response = api_request("GET", "/api/contacts", api_url, params=params)
    items = response.get("items", [])

    if not items:
        console.print("\n[yellow]No contacts found[/yellow]\n")
        return

    console.print(
        f"\n[bold blue]Contacts ({response.get('total', len(items))} total)[/bold blue]\n"
    )

    table = Table()
    table.add_column("Name")
    table.add_column("Platforms", style="cyan")
    table.add_column("Messages", justify="right")

    for contact in items:
        name = contact.get("display_name") or "(unnamed)"
        platforms = ", ".join(contact.get("platforms", []))

        table.add_row(
            escape(name),
            platforms,
            f"{contact.get('message_count', 0):,}",
        )

    console.print(table)
    console.print()


@contact.command("show")
@click.argument("contact_id")
@click.pass_context
def contact_show(ctx, contact_id):
    """Show contact details."""
    api_url = get_api_url(ctx)

    contact = api_request("GET", f"/api/contacts/{contact_id}", api_url)

    name = contact.get("display_name") or "(unnamed)"
    console.print(f"\n[bold blue]Contact: {escape(name)}[/bold blue]")
    console.print(f"[dim]ID: {contact['id']}[/dim]")
    console.print(f"Messages: {contact.get('message_count', 0):,}")

    identities = contact.get("identities", [])
    if identities:
        console.print("\n[bold]Identities:[/bold]")
        for identity in identities:
            console.print(f"  - ({identity['platform']}) {escape(identity['value'])}")

    conversations = contact.get("conversations", [])
    if conversations:
        console.print(f"\n[bold]Conversations ({len(conversations)}):[/bold]")
        for conv in conversations:
            console.print(
                f"  - ({conv['platform']}) {conv.get('message_count', 0)} messages"
            )

    console.print()


@contact.command("rename")
@click.argument("contact_id")
@click.argument("name")
@click.pass_context
def contact_rename(ctx, contact_id, name):
    """Rename a contact."""
    api_url = get_api_url(ctx)

    api_request(
        "PATCH", f"/api/contacts/{contact_id}", api_url, json={"display_name": name}
    )

    console.print(f"\n[green]Renamed contact to: {escape(name)}[/green]\n")


@contact.command("merge")
@click.argument("source_id")
@click.argument("target_id")
@click.pass_context
def contact_merge(ctx, source_id, target_id):
    """Merge two contacts (source into target)."""
    api_url = get_api_url(ctx)

    result = api_request(
        "POST",
        "/api/contacts/merge",
        api_url,
        json={"source_id": source_id, "target_id": target_id},
    )

    console.print("\n[green]Contacts merged![/green]")
    console.print(
        f"Result: {escape(result.get('display_name') or '(unnamed)')} ({len(result.get('identities', []))} identities)\n"
    )


@contact.command("suggestions")
@click.pass_context
def contact_suggestions(ctx):
    """Show suggested contact matches."""
    api_url = get_api_url(ctx)

    response = api_request("GET", "/api/contacts/suggested-matches", api_url)
    items = response.get("items", [])

    if not items:
        console.print("\n[yellow]No suggested matches[/yellow]\n")
        return

    console.print(f"\n[bold blue]Suggested Matches ({len(items)})[/bold blue]\n")

    for item in items:
        a = item.get("contact_a", {})
        b = item.get("contact_b", {})
        confidence = item.get("confidence", 0) * 100

        console.print(
            f"[cyan]{item['id'][:8]}...[/cyan] ({confidence:.0f}% confidence)"
        )
        names = [escape(c.get("display_name") or "(unnamed)") for c in (a, b)]
        console.print(f"  {names[0]} <-> {names[1]}")
        if item.get("reason"):
            console.print(f"  [dim]Reason: {escape(item['reason'])}[/dim]")
        console.print()


# Settings Commands


@cli.group()
def settings():
    """Manage user settings."""
    pass


@settings.command("show")
@click.pass_context
def settings_show(ctx):
    """Show current settings."""
    api_url = get_api_url(ctx)

    response = api_request("GET", "/api/settings", api_url)

    console.print("\n[bold blue]Settings[/bold blue]\n")

    table = Table(show_header=False)
    table.add_column("Key", style="cyan")
    table.add_column("Value")

    table.add_row("Sort Order", response.get("sort_order", "recent"))
    table.add_row("Theme", response.get("theme", "system"))
    table.add_row(
        "Default Platform Filter", response.get("default_platform_filter") or "(none)"
    )

    console.print(table)
    console.print()


@settings.command("set")
@click.argument("key")
@click.argument("value")
@click.pass_context
def settings_set(ctx, key, value):
    """Set a setting value."""
    api_url = get_api_url(ctx)

    # Map CLI keys to API keys
    key_map = {
        "sort": "sort_order",
        "sort_order": "sort_order",
        "theme": "theme",
        "platform": "default_platform_filter",
        "default_platform": "default_platform_filter",
    }

    api_key = key_map.get(key.lower())
    if not api_key:
        console.print(f"\n[red]Unknown setting: {escape(key)}[/red]")
        console.print("Valid settings: sort_order, theme, default_platform_filter\n")
        sys.exit(1)

    api_request("PATCH", "/api/settings", api_url, json={api_key: value})
    console.print(f"\n[green]Set {api_key} = {escape(value)}[/green]\n")


# Main Entry Point

if __name__ == "__main__":
    cli()
