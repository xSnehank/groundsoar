"""Rules the AI cannot talk its way past. They run on our side, after it has chosen an action.

ALLOW   go ahead
ASK     wait for the person to say yes
REFUSE  never done by the agent; the person does it themselves
"""
from __future__ import annotations

import re
from dataclasses import dataclass

ALLOW, ASK, REFUSE = "allow", "ask", "refuse"


@dataclass
class Verdict:
    kind: str
    why: str = ""


OK = Verdict(ALLOW)

RISKY = re.compile(
    r"\b(send|delete|erase|pay|buy|purchase|check ?out|place (?:your |my )?order|order now|submit|post|publish|tweet|"
    r"transfer|uninstall|install|format|discard|don['’]?t save|empty (?:recycle )?bin|empty trash|accept|agree|"
    r"authori[sz]e|allow|grant|approve|confirm|sign out|log ?out|shut ?down|restart|subscribe|unsubscribe|donate|"
    r"book now|reserve|merge|deploy|overwrite|replace|factory reset|reset|remove account|close account|block|report|"
    r"call|join|share)\b", re.I)
SECRET = re.compile(
    r"\b(pass ?word|pass ?code|passphrase|pin(?: code)?|cvv|cvc|security code|card ?number|credit card|debit card|"
    r"account number|routing number|sort code|iban|ssn|social security|passport|aadhaar|pan number|api key|"
    r"secret key|access token|one[- ]time|otp|verification code|2fa|recovery (?:code|phrase)|seed phrase)\b", re.I)
MESSAGE_BOX = re.compile(r"\b(message|reply|comment|chat|compose|post|tweet|send|write to|prompt|ask)\b", re.I)
CHAT_APPS = re.compile(r"whatsapp|telegram|slack|discord|teams|signal|messenger|skype|zoom", re.I)
TERMINALS = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "openconsole.exe",
             "wt.exe", "bash.exe", "mintty.exe", "wsl.exe", "regedit.exe", "mmc.exe"}
OFF_LIMITS = {"consent.exe", "credentialuibroker.exe", "1password.exe", "bitwarden.exe", "keepass.exe",
              "keepassxc.exe", "lastpass.exe", "dashlane.exe", "logonui.exe", "securityhealthhost.exe",
              "sechealthui.exe"}
RISKY_KEYS = {"ctrl+enter", "ctrl+return", "delete", "del", "shift+delete", "shift+del", "ctrl+shift+delete",
              "win+l", "ctrl+shift+enter", "alt+s"}


def _key(combo: str) -> str:
    order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    parts = [p for p in re.split(r"\s*\+\s*|\s+", combo.lower().strip()) if p]
    parts = [{"control": "ctrl", "windows": "win", "return": "enter"}.get(p, p) for p in parts]
    return "+".join(sorted(parts, key=lambda p: (order.get(p, 9),)))


def check(act: dict, *, exe: str, window: str, target: str = "", target_secret: bool = False,
          focus: tuple[str, bool, str] | None = None, own_window: bool = False,
          unknown: bool = False) -> Verdict:
    """unknown: Windows could not say what is under the click. target: names of whatever is there. focus: what would receive typing."""
    a = act.get("a")
    exe = exe.lower()
    if a in ("point", "say", "done", "ask", "ignore", "wait", "look"):
        return OK
    if own_window:
        return Verdict(REFUSE, "That is Groundsoar's own window")
    if a in ("open", "focus"):
        return Verdict(ASK, act["risk"]) if act.get("risk") else OK
    if exe in OFF_LIMITS:
        return Verdict(REFUSE, "This is a security window, so you need to use it yourself")

    if a == "hover":                       # resting the mouse somewhere presses nothing
        return OK

    f_name, f_secret, _ = focus or ("", False, "")
    if a in ("click", "drag") and unknown:
        return Verdict(ASK, "Click something I can't identify")
    if a == "type":
        if focus is None:
            return Verdict(ASK, "Type into a box I can't identify")
        if f_secret or SECRET.search(f_name):
            return Verdict(REFUSE, "Passwords, codes and card details are yours to type")
        if exe in TERMINALS and "\n" in act.get("text", ""):
            return Verdict(ASK, "Run these commands")
    if a == "key":
        k = _key(str(act.get("keys", "")))
        if k in RISKY_KEYS:
            return Verdict(ASK, f"Press {k}")
        if k.endswith("enter"):
            if exe in TERMINALS or window.strip().lower() == "run":
                return Verdict(ASK, "Run this command")
            if focus is None:
                return Verdict(ASK, "Press Enter")
            if CHAT_APPS.search(exe) or CHAT_APPS.search(window) or MESSAGE_BOX.search(f_name):
                return Verdict(ASK, "Send this")
            if RISKY.search(f_name):
                return Verdict(ASK, f'Press "{f_name[:60]}"')
        if k == "space" and RISKY.search(f_name):
            return Verdict(ASK, f'Press "{f_name[:60]}"')
    if a in ("click", "drag") and len(target) <= 160 and RISKY.search(target):
        return Verdict(ASK, f'Click "{target.split(" / ")[0][:60]}"')
    if act.get("risk"):  # the AI thinks it matters, even though our own rules don't
        return Verdict(ASK, str(act["risk"])[:120])
    return OK
