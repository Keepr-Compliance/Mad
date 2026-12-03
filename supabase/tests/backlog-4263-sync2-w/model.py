"""Independent model of the 180000 rule (character loops; no regular expression strings from the generator).
H, J, the ignorable set and the steps are written from plan.md section 2, not from gen.py."""
H = {0x09, 0x20, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000}
J = {0x200C, 0x200D, *range(0xFE00, 0xFE10)}
IGN = {0xAD, 0x34F, 0x61C, 0x115F, 0x1160, 0x17B4, 0x17B5, *range(0x180B, 0x1810), *range(0x200B, 0x2010), *range(0x202A, 0x202F),
       *range(0x2060, 0x2070), 0x3164, *range(0xFE00, 0xFE10), 0xFEFF, 0xFFA0, *range(0xFFF0, 0xFFF9), *range(0x1BCA0, 0x1BCA4),
       *range(0x1D173, 0x1D17B), *range(0xE0000, 0xE1000)}
CTRL = {*range(1, 9), 0x0B, 0x0C, *range(0x0E, 0x20), 0x7F}
LB = {0x0A, 0x0D}
COLLAPSE = H | LB | {0x2028, 0x2029, 0x85}


def strip(s):
    return None if s is None else ''.join(c for c in s if ord(c) not in CTRL and not (ord(c) in IGN and ord(c) not in J))


def unjoin(s):
    if s is None:
        return None
    out, i, n = [], 0, len(s)
    while i < n:
        if ord(s[i]) in J:
            k = i
            while k < n and ord(s[k]) in J:
                k += 1
            left_ok = i == 0 or ord(s[i - 1]) in H | LB
            right_ok = k == n or ord(s[k]) in H | LB
            if not (left_ok and right_ok):
                out.append(s[i:k])
            i = k
        else:
            out.append(s[i])
            i += 1
    return ''.join(out)


def runs23(u):
    """steps 2 and 3 on unjoined text: maximal H runs of 16+ after a visible character on the line, or filling a line"""
    out, i, n = [], 0, len(u)
    while i < n:
        if ord(u[i]) in H:
            k = i
            while k < n and ord(u[k]) in H:
                k += 1
            run = k - i
            after_visible = i > 0 and ord(u[i - 1]) not in H | LB
            line_start = i == 0 or ord(u[i - 1]) in LB
            line_end = k == n or ord(u[k]) in LB
            if run >= 16 and (after_visible or (line_start and line_end)):
                out.append(' ')
            else:
                out.append(u[i:k])
            i = k
        else:
            out.append(u[i])
            i += 1
    return ''.join(out)


def squeeze(s):
    return None if s is None else runs23(unjoin(s))


def shown(body, channel):
    t = strip(body)
    return squeeze(t) if channel == 'email' and t is not None else t


def flag(body, channel):
    if body is None:
        return None
    if channel != 'email':
        return False
    t = strip(body)
    return unjoin(t) != squeeze(t)


def snippet_pre(body):
    """before _mcp_clean: first 2000 characters, strip, squeeze, collapse every run of COLLAPSE to one space, trim spaces"""
    if body is None:
        return None
    t = squeeze(strip(body[:2000]))
    out, i = [], 0
    while i < len(t):
        if ord(t[i]) in COLLAPSE:
            while i < len(t) and ord(t[i]) in COLLAPSE:
                i += 1
            out.append(' ')
        else:
            out.append(t[i])
            i += 1
    return ''.join(out).strip(' ')


def parts(text, budget=60000):
    """get_message packing: 250-character runs, JSON-encoded size (ASCII letters and spaces: 1 byte each here)"""
    if not text:
        return 1
    blocks = [text[i:i + 250] for i in range(0, len(text), 250)]
    p, cur = 1, 0
    for b in blocks:
        w = len(b.encode('utf-8'))  # fixtures use characters that JSON-encode to their UTF-8 bytes
        if cur > 0 and cur + w > budget:
            p, cur = p + 1, 0
        cur += w
    return p


def longest_h(s):
    best = cur = 0
    for c in s or '':
        cur = cur + 1 if ord(c) in H else 0
        best = max(best, cur)
    return best
