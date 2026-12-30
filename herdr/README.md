# Herdr

How my agents start in the terminals of [Herdr](https://herdr.dev) (`hc`), which stay alive when nobody is connected.
Copy or link what you want.

| File | Goes to | What it does |
|---|---|---|
| `templates/*.md` | `~/.config/herdr-core/templates/` | `hc run claude` and the others: what to start, and what the agent reads first. `reviewer` is told to read only |
| `bin/agent-trust` | `~/.local/bin/` | says yes to "Do you trust this folder?" in advance. Without it an agent that nobody watches stops there |
| `systemd/` | `~/.config/systemd/user/` | the same for every folder in `~/Code`, every two minutes. Only for programs that start agents without a template |
| `config.toml` | `~/.config/herdr-core/` | a lost terminal that comes back shows its last screen |

Claude Code and Codex start without asking before each command. Take that option out of the template if you want them to.
