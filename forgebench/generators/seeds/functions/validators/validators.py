"""Input validation for a sign-up and checkout form.

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""


def luhn_valid(number):
    """Luhn checksum for card numbers.

    Spaces and dashes are ignored. Anything else that is not a digit, or fewer
    than two digits, makes the number invalid (False).
    """
    digits = number.replace(" ", "").replace("-", "")
    if len(digits) < 2 or not digits.isdigit():
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _valid_label(label):
    if not label or len(label) > 63:
        return False
    if label[0] == "-" or label[-1] == "-":
        return False
    return all(ch.isalnum() or ch == "-" for ch in label)


def is_valid_email(address):
    """Pragmatic e-mail check.

    Exactly one ``@``; a non-empty local part of at most 64 characters without
    spaces; a domain of at least two dot-separated labels, each 1-63 letters,
    digits or inner hyphens; the last label (TLD) is at least two letters.
    """
    if address.count("@") != 1:
        return False
    local, domain = address.split("@")
    if not local or len(local) > 64 or " " in local:
        return False
    labels = domain.split(".")
    if len(labels) < 2:
        return False
    if not all(_valid_label(label) for label in labels):
        return False
    tld = labels[-1]
    return len(tld) >= 2 and tld.isalpha()


def password_problems(password, min_length=8):
    """List what is wrong with a password, in a fixed order (empty list = acceptable).

    Possible entries: ``"too short"`` (fewer than ``min_length`` characters),
    ``"no uppercase letter"``, ``"no lowercase letter"``, ``"no digit"``,
    ``"contains whitespace"``.
    """
    problems = []
    if len(password) < min_length:
        problems.append("too short")
    if not any(ch.isupper() for ch in password):
        problems.append("no uppercase letter")
    if not any(ch.islower() for ch in password):
        problems.append("no lowercase letter")
    if not any(ch.isdigit() for ch in password):
        problems.append("no digit")
    if any(ch.isspace() for ch in password):
        problems.append("contains whitespace")
    return problems
