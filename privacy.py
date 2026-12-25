"""Best-effort masking of recognizable sensitive values in outgoing model data.

Local records and exports are unchanged. Names, places, client-specific secrets
and arbitrary obfuscations still require human review before enabling a model.
"""
import re


# Match full-width Latin letters, digits and punctuation without altering
# typography elsewhere in the input. Mapping is one character to one character.
_WIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_WIDTH.update({ord(c): ord("-") for c in "‐‑‒–—−"})
_SEP = r"[ \t\u00a0\u200b\u3000.-]{0,3}"
_PHONE = re.compile(
    rf"(?<!\d)(?:(?:\+?86|0086|\(\+?86\)){_SEP})?"
    rf"1{_SEP}[3-9](?:{_SEP}\d){{9}}(?!\d)"
)
_IDENTITY = re.compile(
    rf"(?<!\d)(?:\d{{6}}{_SEP}\d{{8}}{_SEP}\d{{3}}[\dxX]"
    rf"|\d{{6}}{_SEP}\d{{2}}(?:0[1-9]|1[012])(?:0[1-9]|[12]\d|3[01]){_SEP}\d{{3}})(?!\d)"
)
_EMAIL = re.compile(
    r"[a-z0-9.!#$%&'*+/=?^_{}~|-]{1,64}@[a-z0-9-]{1,63}"
    r"(?:\.[a-z0-9-]{1,63}){0,10}\.[a-z]{2,63}(?![a-z])", re.I | re.ASCII
)
_TOKEN = re.compile(
    r"(?<![a-zA-Z0-9])(?:sk-|gh[pousr]_|github_pat_|glpat-|xox[abprs]-|AIza)[a-zA-Z0-9_.-]{12,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|eyJ[a-zA-Z0-9_-]{5,}\.[a-zA-Z0-9_-]{5,}\.[a-zA-Z0-9_-]{5,}"
    r"|(?i:bearer|authorization[ \t]*:[ \t]*basic)[ \t]+[a-zA-Z0-9_+./~=-]{6,}"
)
_LABELED = re.compile(
    r"""(?:api[ _-]?key|(?:access[ _-]?|refresh[ _-]?)?token|client[ _-]?secret"""
    r"""|password|passwd|secret|密码|密钥|令牌)["']?\s*[:=]\s*["']?"""
    r"""(?P<value>[a-z0-9_+./~!@#$%^&*=-]{4,})""", re.I | re.ASCII
)
_RULES = ((_IDENTITY, "证件号码"), (_PHONE, "手机号"), (_EMAIL, "邮箱"),
          (_TOKEN, "凭据"), (_LABELED, "凭据"))


def mask(text, secret=""):
    """Use offsets in the original string to hide the union of overlapping matches."""
    if secret:
        text = text.replace(secret, "【凭据已隐藏】")
    view = text.translate(_WIDTH)
    spans = []
    for pattern, label in _RULES:
        for match in pattern.finditer(view):
            a, b = match.span("value" if pattern is _LABELED else 0)
            spans.append((a, b, label))
    if not spans:
        return text
    result = []
    end = 0
    for a, b, label in sorted(spans):
        if a >= end:
            result.extend((text[end:a], f"【{label}已隐藏】"))
        end = max(end, b)
    result.append(text[end:])
    return "".join(result)


def outgoing(data, secret=""):
    """Mask string values after the provider has selected an allowlist of fields."""
    if isinstance(data, str):
        return mask(data, secret)
    if isinstance(data, list):
        return [outgoing(item, secret) for item in data]
    if isinstance(data, dict):
        return {k: outgoing(v, secret) for k, v in data.items()}
    return data
