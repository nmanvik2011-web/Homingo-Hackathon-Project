"""Rule-based checks for Arduino bugs that compile fine but misbehave.

Deliberately small and conservative: a rule stays silent when it can't be sure."""
import re

PWM_PINS = {
    "arduino:avr:uno": {3, 5, 6, 9, 10, 11},
    "arduino:avr:nano": {3, 5, 6, 9, 10, 11},
    "arduino:avr:mega": set(range(2, 14)) | {44, 45, 46},
    "arduino:avr:leonardo": {3, 5, 6, 9, 10, 11, 13},
}

_NOISE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)


def strip_noise(src: str) -> str:
    """Blank out comments and string contents but keep line numbers intact."""
    def blank(m):
        s = m.group(0)
        return re.sub(r"[^\n]", " ", s) if s[0] == "/" else s[0] + s[-1]
    return _NOISE.sub(blank, src)


def _finding(rule, code, pos, message):
    return {"rule": rule, "line": code.count("\n", 0, pos) + 1, "message": message}


def _constants(code):
    consts = {"LED_BUILTIN": "13"}
    patterns = (
        r"\b(?:const\s+)?(?:unsigned\s+)?(?:int|byte|uint8_t|short|long)\s+(\w+)\s*=\s*(A\d+|\d+)\s*;",
        r"^\s*#define\s+(\w+)\s+(A\d+|\d+)\b",
    )
    for pattern in patterns:
        for m in re.finditer(pattern, code, re.M):
            consts[m.group(1)] = m.group(2)
    return consts


def _pin(token, consts):
    token = consts.get(token.strip(), token.strip())
    if re.fullmatch(r"\d+", token):
        return int(token)
    m = re.fullmatch(r"A(\d+)", token)
    return 14 + int(m.group(1)) if m else None


def lint(src: str, fqbn: str = "arduino:avr:uno", extra: str = "") -> list:
    """Check src. `extra` is other project source (headers, .cpp files), used only as context."""
    code = strip_noise(src)
    context = code + "\n" + strip_noise(extra)
    consts = _constants(context)
    found = []

    use = re.search(r"\bSerial\s*\.\s*(?:print|println|write|available|read|readString|parseInt|parseFloat)\s*\(", code)
    if use and not re.search(r"\bSerial\s*\.\s*begin\s*\(", context):
        found.append(_finding("serial-not-begun", code, use.start(),
                              "Serial is used but Serial.begin() is never called"))

    if not re.search(r"\bDDR[A-Z]\b", context):  # direct port control: can't reason about pins
        configured, computed = set(), False
        for m in re.finditer(r"\bpinMode\s*\(\s*([^,()]+?)\s*,", context):
            p = _pin(m.group(1), consts)
            if p is None:
                computed = True
            else:
                configured.add(p)
        if not computed:
            reported = set()
            for m in re.finditer(r"\bdigitalWrite\s*\(\s*([^,()]+?)\s*,", code):
                p = _pin(m.group(1), consts)
                if p is not None and p not in configured and p not in reported:
                    reported.add(p)
                    found.append(_finding("pin-not-output", code, m.start(),
                                 f"pin {m.group(1).strip()} is written with digitalWrite() but never set up with pinMode()"))

    for m in re.finditer(r"\b(?:if|while)\s*\(\s*[A-Za-z_]\w*\s*=(?!=)\s*(?:[A-Za-z_]\w*|\d+)\s*\)", code):
        found.append(_finding("assign-in-condition", code, m.start(),
                              "assignment (=) inside a condition; did you mean == ?"))

    for name in sorted(set(re.findall(r"\b(\w+)\s*=\s*(?:millis|micros)\s*\(\s*\)\s*;", code))):
        d = re.search(rf"\b(?:(?:unsigned\s+)?(?:int|short)|uint16_t|byte)\s+{re.escape(name)}\b", code)
        if d:
            found.append(_finding("millis-in-small-int", code, d.start(),
                                  f"'{name}' holds millis()/micros() but is a 16-bit type; use unsigned long"))

    pwm = PWM_PINS.get(":".join(fqbn.split(":")[:3]))  # ignore options like ":cpu=atmega328"
    if pwm:
        for m in re.finditer(r"\banalogWrite\s*\(\s*([^,()]+?)\s*,", code):
            p = _pin(m.group(1), consts)
            if p is not None and p not in pwm:
                found.append(_finding("pwm-on-non-pwm-pin", code, m.start(),
                             f"pin {m.group(1).strip()} has no PWM on this board (PWM pins: {sorted(pwm)}); "
                             "analogWrite() will only switch it fully on or off"))

    decl = re.compile(r"\b(?:unsigned\s+)?(?:int|byte|float|char|long|short|bool|boolean|uint8_t|uint16_t|uint32_t)"
                      r"\s+(\w+)\s*\[\s*(\d+)\s*\]")
    sizes, spans = {}, []
    for m in decl.finditer(code):
        sizes[m.group(1)] = int(m.group(2))
        spans.append((m.start(), m.end()))
    for m in re.finditer(r"\b(\w+)\s*\[\s*(\d+)\s*\]", code):
        name, idx = m.group(1), int(m.group(2))
        if name in sizes and idx >= sizes[name] and not any(a <= m.start() < b for a, b in spans):
            found.append(_finding("array-out-of-bounds", code, m.start(),
                         f"{name}[{idx}] is outside the array (size {sizes[name]}, valid indexes 0-{sizes[name] - 1})"))

    for m in re.finditer(r"\bif\s*\((?:[^()]|\([^()]*\))*\)\s*;", code):
        found.append(_finding("empty-if-body", code, m.start(),
                              "this if (...) is followed directly by ';', so its body is empty"))

    if fqbn.startswith("arduino:avr"):  # int is only 16 bits on AVR boards
        for m in re.finditer(r"\bdelay\s*\(\s*(\d+(?:\s*\*\s*\d+)+)\s*\)", code):
            factors = [int(x) for x in re.findall(r"\d+", m.group(1))]
            product = 1
            for f in factors:
                product *= f
            if product > 32767:
                fixed = " * ".join([f"{factors[0]}UL"] + [str(x) for x in factors[1:]])
                found.append(_finding("delay-int-overflow", code, m.start(),
                             f"delay({m.group(1).strip()}) overflows a 16-bit int on this board; use {fixed}"))

    for m in re.finditer(r"\b(?:byte|uint8_t|char)\s+(\w+)\s*=\s*analogRead\s*\([^()]*\)\s*;", code):
        found.append(_finding("analogread-in-byte", code, m.start(),
                              f"analogRead() returns 0-1023 but '{m.group(1)}' is 8-bit and would wrap; use int"))

    text_vars = set(re.findall(r"\bchar\s+(\w+)\s*\[", code)) | set(re.findall(r"\bchar\s*\*\s*(\w+)", code))
    for name in sorted(text_vars):
        for m in re.finditer(rf"\b{re.escape(name)}\s*(?:==|!=)\s*\"", code):
            found.append(_finding("string-compare-by-pointer", code, m.start(),
                         f"'{name}' is a char array/pointer, so == compares addresses, not text; use strcmp()"))

    return sorted(found, key=lambda f: f["line"])
