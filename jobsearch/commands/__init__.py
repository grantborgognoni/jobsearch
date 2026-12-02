"""The CLI's commands, one module per area.

Each module defines `register(command)`, which adds its subcommands with the
`command(name, handler, help_text, json_flag=True)` helper from `cli.py`.
"""
