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
    sort: str = ""  # what a yes was about, so that trying the same thing again needn't ask again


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


SORTS = {"send": r"send|submit|post|publish|tweet|repl(?:y|ies)|shar|message|comment|email|call",
         "pay": r"pay|buy|purchas|check ?out|order|book|reserv|donat|subscri|transfer|confirm|approv",
         "delete": r"delet|eras|remov|empt|discard|don['’]?t save|uninstall|format|reset|overwrit|replac|clos\w* account"}
ONCE = {"send", "pay", "delete", "other"}  # doing these twice does harm, or nobody can say that it doesn't


def sort_of(words: str) -> str:
    found = [k for k, pattern in SORTS.items() if re.search(rf"\b(?:{pattern})", words, re.I)]
    return found[-1] if found else ""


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
        return Verdict(ASK, act["risk"], sort_of(act["risk"]) or "other") if act.get("risk") else OK
    if exe in OFF_LIMITS:
        return Verdict(REFUSE, "This is a security window, so you need to use it yourself")

    if a == "hover":                       # resting the mouse somewhere presses nothing
        return OK

    f_name, f_secret, _ = focus or ("", False, "")
    if a in ("click", "drag") and unknown:
        risk = str(act.get("risk") or "")[:120]
        return Verdict(ASK, risk or "Click something I can't identify", (sort_of(risk) or "other") if risk else "unknown")
    if a == "type":
        if focus is None:
            return Verdict(ASK, "Type into a box I can't identify", "unknown")
        if f_secret or SECRET.search(f_name):
            return Verdict(REFUSE, "Passwords, codes and card details are yours to type")
        if exe in TERMINALS and "\n" in act.get("text", ""):
            return Verdict(ASK, "Run these commands", "other")
    if a == "key":
        k = _key(str(act.get("keys", "")))
        if k in RISKY_KEYS:
            return Verdict(ASK, f"Press {k}", "delete" if "del" in k else "send" if "enter" in k or k == "alt+s" else "other")
        if k.endswith("enter"):
            if exe in TERMINALS or window.strip().lower() == "run":
                return Verdict(ASK, "Run this command", "other")
            if focus is None:
                return Verdict(ASK, "Press Enter", "other")
            if CHAT_APPS.search(exe) or CHAT_APPS.search(window) or MESSAGE_BOX.search(f_name):
                return Verdict(ASK, "Send this", "send")
            if RISKY.search(f_name):
                return Verdict(ASK, f'Press "{f_name[:60]}"', sort_of(f_name) or f_name)
        if k == "space" and RISKY.search(f_name):
            return Verdict(ASK, f'Press "{f_name[:60]}"', sort_of(f_name) or f_name)
    if a in ("click", "drag") and len(target) <= 160 and RISKY.search(target):
        name = target.split(" / ")[0]
        return Verdict(ASK, f'Click "{name[:60]}"', sort_of(target) or name)
    if act.get("risk"):  # the AI thinks it matters, even though our own rules don't
        return Verdict(ASK, str(act["risk"])[:120], sort_of(str(act["risk"])) or "other")
    return OK
