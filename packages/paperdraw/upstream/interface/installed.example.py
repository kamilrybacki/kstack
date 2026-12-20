"""The models of this machine. Copy to installed.py and adapt; INSTALL.md says how. No credentials here."""
import claude_code
import codex

claude_code.MODEL = "opus"
codex.MODEL = "gpt-6.3-astra"

FAMILIES = {"claude": claude_code, "gpt": codex}          # one or two; artists are divided between them, the first one comes first
